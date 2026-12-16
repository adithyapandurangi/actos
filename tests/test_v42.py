"""Version 4.2: memory guard (no more freezes), path correction, quoted paths, removing unused brains.
Nothing here talks to a real Ollama: every system reading is replaced by a fake."""
import threading
from datetime import datetime
from pathlib import Path

import pytest

from engine import brain as B, config, memguard, tools
from engine.config import CFG
from engine.tools import CTX

LARGE, FAST = "qwen3.5:9b-q8_0", "qwen3:4b-instruct-2507-q4_K_M"


# ------------------------------------------------------------------ fakes
class FakeSystem:
    """A fake meminfo + Ollama: unloading a brain gives its memory back."""

    def __init__(self, free, loaded=(), sizes=None, rss=()):
        self.free = free
        self.loaded = dict(loaded)         # name -> MB it holds
        self.sizes = sizes or {}           # name -> weights MB
        self.rss = list(rss)
        self.unloaded = []
        self.vram = {}
        self.recent = set()
        self.gpu = 0

    def install(self, monkeypatch):
        monkeypatch.setattr(memguard, "available_mb", lambda path=None: self.free)
        monkeypatch.setattr(memguard, "loaded_models",
                            lambda: [{"name": n, "size_mb": mb, "vram_mb": self.vram.get(n, 0), "recent": n in self.recent}
                                     for n, mb in self.loaded.items()])
        monkeypatch.setattr(memguard, "graphics_mb", lambda: self.gpu)
        monkeypatch.setattr(memguard, "weights_mb", lambda m: self.sizes.get(m, 0))
        monkeypatch.setattr(memguard, "runner_rss_mb", lambda: list(self.rss))
        monkeypatch.setattr(memguard, "unload", self.unload)
        monkeypatch.setattr(memguard, "sleep", lambda s: None)
        monkeypatch.setitem(CFG, "mem_guard", True)
        monkeypatch.setitem(CFG, "large_need_mb", 0)
        monkeypatch.setitem(CFG, "mem_min_mb", 1500)
        monkeypatch.setitem(CFG, "mem_rss_ratio", 2.5)
        return self

    def unload(self, name):
        self.unloaded.append(name)
        self.free += self.loaded.pop(name, 0)
        return True


# ------------------------------------------------------------------ keep_alive
def test_large_brain_keep_alive_is_ten_minutes_and_configurable(monkeypatch):
    assert CFG["keep_alive_large"] == "10m"
    sent = {}
    o = B.Ollama(LARGE)
    monkeypatch.setattr(o, "_send", lambda body, stream: sent.update(body) or {"content": "ok"})
    o.chat([{"role": "user", "content": "hi"}])
    assert sent["keep_alive"] == "10m"
    monkeypatch.setitem(CFG, "keep_alive_large", "3m")
    o.chat([{"role": "user", "content": "hi"}])
    assert sent["keep_alive"] == "3m"
    f = B.Ollama(FAST)
    monkeypatch.setattr(f, "_send", lambda body, stream: sent.update(body) or {"content": "ok"})
    f.chat([{"role": "user", "content": "hi"}])
    assert sent["keep_alive"] == "30m"


def test_meminfo_is_read(tmp_path):
    f = tmp_path / "meminfo"
    f.write_text("MemTotal:       15728640 kB\nMemFree: 100 kB\nMemAvailable:    3145728 kB\n")
    assert memguard.available_mb(str(f)) == 3072
    assert memguard.available_mb(str(tmp_path / "none")) is None


# ------------------------------------------------------------------ before the large brain
def test_enough_memory_uses_the_large_brain_without_unloading(monkeypatch):
    s = FakeSystem(12000, {FAST: 3000}, {LARGE: 9000}).install(monkeypatch)
    assert memguard.ensure_room(LARGE) is True
    assert s.unloaded == []


def test_already_loaded_large_brain_needs_nothing(monkeypatch):
    s = FakeSystem(500, {LARGE: 9000}, {LARGE: 9000}).install(monkeypatch)
    assert memguard.ensure_room(LARGE) is True and s.unloaded == []


def test_idle_brains_are_unloaded_first_then_large_is_used(monkeypatch):
    s = FakeSystem(3000, {FAST: 9200, "nomic-embed-text:latest": 300}, {LARGE: 9000}).install(monkeypatch)
    monkeypatch.setitem(CFG, "embed_model", "nomic-embed-text")
    assert memguard.ensure_room(LARGE) is True
    assert s.unloaded == [FAST]            # the memory model stays


def test_nothing_is_unloaded_if_unloading_would_not_help(monkeypatch):
    s = FakeSystem(2000, {FAST: 1000}, {LARGE: 9000}).install(monkeypatch)
    assert memguard.ensure_room(LARGE) is False
    assert s.unloaded == []


def test_memory_log_line_has_the_numbers(monkeypatch):
    FakeSystem(2000, {FAST: 1000}, {LARGE: 9000}).install(monkeypatch)
    seen = []
    monkeypatch.setattr(memguard, "log", lambda k, m: seen.append(m))
    memguard.ensure_room(LARGE)
    assert any("free 2000 MB" in m and "needs 11374 MB" in m and "could free 1000 MB" in m for m in seen)


def test_graphics_memory_share_is_not_needed_in_ram(monkeypatch):
    s = FakeSystem(9000, {}, {LARGE: 9000}).install(monkeypatch)
    assert memguard.ensure_room(LARGE) is False
    s.gpu = 4096                      # the 4 GB card of this laptop holds part of the brain
    assert memguard.need_mb(LARGE) == 11374 - 3596
    assert memguard.ensure_room(LARGE) is True


def test_vram_part_of_an_idle_brain_does_not_count_as_freed_ram(monkeypatch):
    s = FakeSystem(2000, {FAST: 3000}, {LARGE: 9000}).install(monkeypatch)
    s.vram[FAST] = 2500
    assert memguard.ensure_room(LARGE) is False and s.unloaded == []


def test_busy_matches_names_with_and_without_latest():
    with memguard.busy("nomic-embed-text"):
        assert memguard.is_busy("nomic-embed-text:latest")
    assert not memguard.is_busy("nomic-embed-text")


def test_busy_brain_is_never_unloaded(monkeypatch):
    s = FakeSystem(2000, {FAST: 3000}, {LARGE: 9000}).install(monkeypatch)
    with memguard.busy(FAST):
        assert memguard.ensure_room(LARGE) is False
    assert s.unloaded == []
    assert not memguard.is_busy(FAST)


def test_guard_off_and_unreadable_meminfo_never_block(monkeypatch):
    s = FakeSystem(100, {}, {LARGE: 9000}).install(monkeypatch)
    monkeypatch.setitem(CFG, "mem_guard", False)
    assert memguard.ensure_room(LARGE) is True
    monkeypatch.setitem(CFG, "mem_guard", True)
    s.free = None
    assert memguard.ensure_room(LARGE) is True


def test_need_can_be_set_by_env_value(monkeypatch):
    FakeSystem(5000, {}, {LARGE: 9000}).install(monkeypatch)
    assert memguard.need_mb(LARGE) == int(9000 * 1.15) + 1024
    monkeypatch.setitem(CFG, "large_need_mb", 4000)
    assert memguard.need_mb(LARGE) == 4000
    assert memguard.ensure_room(LARGE) is True


class Msg:
    def __init__(self):
        self.said = []


def make_brain(monkeypatch):
    brain = B.LocalBrain.__new__(B.LocalBrain)
    brain.fast_llm = brain.llm = B.Ollama(FAST)
    brain.large_llm = B.Ollama(LARGE)
    brain.lock = threading.RLock()
    return brain


def test_task_goes_to_fast_brain_and_says_so_once(monkeypatch):
    FakeSystem(1800, {}, {LARGE: 9000}).install(monkeypatch)
    said = []
    monkeypatch.setattr(CTX, "notify", said.append)
    brain = make_brain(monkeypatch)
    assert brain.large_has_room(True) is False
    assert brain.large_has_room(True) is False
    assert len(said) == 1 and "—" not in said[0] and "–" not in said[0]
    assert "fast brain" in said[0]
    assert brain.large_has_room(False) is False      # a quick task never asks about memory


def test_large_brain_chosen_when_room_and_warning_resets(monkeypatch):
    s = FakeSystem(1800, {}, {LARGE: 9000}).install(monkeypatch)
    said = []
    monkeypatch.setattr(CTX, "notify", said.append)
    brain = make_brain(monkeypatch)
    assert brain.large_has_room(True) is False
    s.free = 14000
    assert brain.large_has_room(True) is True
    s.free = 1800
    assert brain.large_has_room(True) is False
    assert len(said) == 2


def test_guard_error_never_stops_a_task(monkeypatch):
    brain = make_brain(monkeypatch)
    monkeypatch.setattr(memguard, "ensure_room", lambda m: 1 / 0)
    assert brain.large_has_room(True) is True


def test_run_routed_uses_fast_brain_when_memory_is_short(monkeypatch):
    FakeSystem(1800, {}, {LARGE: 9000}).install(monkeypatch)
    monkeypatch.setattr(CTX, "notify", lambda t: None)
    brain = make_brain(monkeypatch)
    used = []
    monkeypatch.setattr(brain, "_run_routed", lambda text, route, stop=None: used.append(brain.llm.model) or "ok")
    monkeypatch.setattr(B, "wants_large", lambda text, mode: True)
    brain.last_ok = True
    assert brain.run_routed("think hard about this", {"mode": "plan"}) == "ok"
    assert used == [FAST]


# ------------------------------------------------------------------ the watchdog
def dog(monkeypatch, hour=14, notices=None):
    t = {"now": 1000.0}
    out = notices if notices is not None else []
    w = memguard.MemoryWatchdog(notify=out.append, clock=lambda: t["now"],
                                now=lambda: datetime(2026, 12, 8, hour, 0))
    w.t = t
    return w, out


def test_watchdog_unloads_idle_brains_when_memory_is_low(monkeypatch):
    s = FakeSystem(1000, {FAST: 3000, LARGE: 9000}, {FAST: 2500, LARGE: 9000}).install(monkeypatch)
    w, notices = dog(monkeypatch)
    acts = w.tick()
    assert sorted(a[0] for a in acts) == sorted([FAST, LARGE]) and set(s.unloaded) == {FAST, LARGE}
    assert len(notices) == 1 and "—" not in notices[0]


def test_watchdog_leaves_everything_when_memory_is_fine(monkeypatch):
    s = FakeSystem(8000, {FAST: 3000}, {FAST: 2500}, rss=[2800]).install(monkeypatch)
    w, notices = dog(monkeypatch)
    assert w.tick() == [] and s.unloaded == [] and notices == []


def test_watchdog_skips_the_brain_that_is_answering(monkeypatch):
    s = FakeSystem(1000, {FAST: 3000}, {FAST: 2500}).install(monkeypatch)
    w, _ = dog(monkeypatch)
    with memguard.busy(FAST):
        assert w.tick() == []
    assert s.unloaded == []


def test_watchdog_reloads_a_bloated_runner(monkeypatch):
    # the real case: 9.2 GB resident for a 2.5 GB model, with memory not yet critical
    s = FakeSystem(5000, {FAST: 3000}, {FAST: 2500}, rss=[9200]).install(monkeypatch)
    w, notices = dog(monkeypatch)
    acts = w.tick()
    assert [a[0] for a in acts] == [FAST] and s.unloaded == [FAST]
    assert len(notices) == 1


def test_mismatched_runner_counts_unload_nothing_unless_one_brain():
    two = [{"name": "a", "size_mb": 2500}, {"name": "b", "size_mb": 9000}]
    assert memguard.bloated(two, [30000], 2.5) == []
    assert memguard.bloated([two[0]], [900, 9200], 2.5) == ["a"]


def test_watchdog_skips_a_recently_used_brain_and_keeps_the_embed_model(monkeypatch):
    s = FakeSystem(1000, {FAST: 3000, "nomic-embed-text:latest": 300, LARGE: 9000}, {}).install(monkeypatch)
    monkeypatch.setitem(CFG, "embed_model", "nomic-embed-text")
    s.recent = {FAST}
    w, _ = dog(monkeypatch)
    w.tick()
    assert s.unloaded == [LARGE]


def test_failed_unload_is_logged(monkeypatch):
    seen = []
    monkeypatch.setattr(memguard, "log", lambda k, m: seen.append(m))
    monkeypatch.setattr(memguard.requests, "post", lambda *a, **k: 1 / 0)
    assert memguard.unload(FAST) is False and any("Could not unload" in m for m in seen)


def test_expires_at_with_nanoseconds_is_read():
    from datetime import timedelta, timezone
    soon = (datetime.now(timezone.utc) + timedelta(minutes=9)).strftime("%Y-%m-%dT%H:%M:%S.123456789+00:00")
    assert 500 < memguard._seconds_left(soon) < 560
    assert memguard._seconds_left("nonsense") is None


def test_watchdog_runs_in_a_thread_one_at_a_time(monkeypatch):
    FakeSystem(8000, {FAST: 3000}, {}).install(monkeypatch)
    w, _ = dog(monkeypatch)
    gate, started = threading.Event(), threading.Event()
    monkeypatch.setattr(w, "tick", lambda force=False: (started.set(), gate.wait(2)))
    assert w.tick_async() is True and started.wait(2)
    w.last_check = None
    assert w.tick_async() is False        # one still running
    gate.set()
    for _ in range(100):
        if not w._running:
            break
        threading.Event().wait(0.02)
    assert not w._running


def test_fallback_notice_is_silent_at_night(monkeypatch):
    FakeSystem(1800, {}, {LARGE: 9000}).install(monkeypatch)
    said = []
    monkeypatch.setattr(CTX, "notify", said.append)
    monkeypatch.setattr(B, "quiet_night", lambda now: True)
    assert make_brain(monkeypatch).large_has_room(True) is False
    assert said == []


def test_fast_brain_that_gave_up_is_not_retried_without_room(monkeypatch):
    FakeSystem(1800, {}, {LARGE: 9000}).install(monkeypatch)
    monkeypatch.setattr(CTX, "notify", lambda t: None)
    brain = make_brain(monkeypatch)
    calls = []
    monkeypatch.setattr(brain, "_run_routed", lambda text, route, stop=None: calls.append(brain.llm.model) or "")
    monkeypatch.setattr(B, "wants_large", lambda text, mode: False)
    brain.last_ok, brain.last_records = False, []
    assert brain.run_routed("do it", {"mode": "act"}) == "" and calls == [FAST]


def test_brain_holds_busy_for_the_whole_task(monkeypatch):
    FakeSystem(20000, {}, {LARGE: 9000}).install(monkeypatch)
    brain = make_brain(monkeypatch)
    seen = []
    monkeypatch.setattr(brain, "_run_routed", lambda text, route, stop=None: seen.append(memguard.is_busy(FAST)) or "ok")
    monkeypatch.setattr(B, "wants_large", lambda text, mode: False)
    brain.last_ok, brain.last_records = True, []
    brain.run_routed("hi", {"mode": "act"})
    assert seen == [True] and not memguard.is_busy(FAST)


def test_bloat_ratio_is_configurable_and_pairs_by_size():
    models = [{"name": "a", "size_mb": 2500}, {"name": "b", "size_mb": 9000}]
    assert memguard.bloated(models, [9200, 9500], 2.5) == ["a"]
    assert memguard.bloated(models, [3000, 9500], 2.5) == []
    assert memguard.bloated(models, [], 2.5) == [] and memguard.bloated([], [100], 2.5) == []


def test_watchdog_checks_only_every_interval(monkeypatch):
    s = FakeSystem(1000, {FAST: 3000}, {FAST: 2500}).install(monkeypatch)
    monkeypatch.setitem(CFG, "mem_check_seconds", 60)
    w, _ = dog(monkeypatch)
    assert w.tick()
    s.free, s.loaded = 1000, {FAST: 3000}
    w.t["now"] += 30
    assert w.tick() == []
    w.t["now"] += 31
    assert w.tick()


def test_notice_at_most_once_an_hour(monkeypatch):
    s = FakeSystem(1000, {FAST: 3000}, {FAST: 2500}).install(monkeypatch)
    w, notices = dog(monkeypatch)
    w.tick()
    for _ in range(3):
        w.t["now"] += 120
        s.free, s.loaded = 1000, {FAST: 3000}
        w.tick()
    assert len(notices) == 1 and len(s.unloaded) == 4     # still acted each time
    w.t["now"] += 3600
    s.free, s.loaded = 1000, {FAST: 3000}
    w.tick()
    assert len(notices) == 2


def test_no_notice_at_night_but_still_acts(monkeypatch):
    s = FakeSystem(1000, {FAST: 3000}, {FAST: 2500}).install(monkeypatch)
    w, notices = dog(monkeypatch, hour=23)
    assert w.tick() and s.unloaded == [FAST] and notices == []
    assert w.last_notice is None


def test_watchdog_logs_each_action(monkeypatch):
    FakeSystem(1000, {FAST: 3000}, {FAST: 2500}).install(monkeypatch)
    seen = []
    monkeypatch.setattr(memguard, "log", lambda kind, msg: seen.append((kind, msg)))
    dog(monkeypatch)[0].tick()
    assert any(k == "MEMORY" and "Unloaded idle brain" in m for k, m in seen)
    assert any(k == "MEMORY" and "Only 1000 MB" in m for k, m in seen)


def test_unload_posts_keep_alive_zero(monkeypatch):
    calls = []

    class R:
        ok = True
    monkeypatch.setattr(memguard.requests, "post", lambda url, json=None, timeout=0: calls.append((url, json)) or R())
    assert memguard.unload(FAST)
    assert calls[0][0].endswith("/api/generate") and calls[0][1] == {"model": FAST, "keep_alive": 0}


def test_loaded_models_reads_api_ps(monkeypatch):
    class R:
        def json(self):
            return {"models": [{"name": FAST, "size": 3 * 1024 * 1024 * 1024}]}
    monkeypatch.setattr(memguard.requests, "get", lambda url, timeout=0: R())
    assert memguard.loaded_models() == [{"name": FAST, "size_mb": 3072, "vram_mb": 0, "recent": False}]
    monkeypatch.setattr(memguard.requests, "get", lambda *a, **k: 1 / 0)
    assert memguard.loaded_models() == []


def test_core_runs_the_watchdog_in_its_loop():
    from actos.core import ActOS
    assert hasattr(ActOS, "offer_unused_brains")
    import inspect
    src = inspect.getsource(ActOS.start)
    assert "self.memory.tick_async()" in src and "self.offer_unused_brains()" in src


# ------------------------------------------------------------------ path correction (never for anything that writes)
@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    for d in ("Downloads", "Documents/sub", "Projects/app", "src", "dst"):
        (h / d).mkdir(parents=True)
    (h / "Downloads" / "my file.zip").write_text("z")
    (h / "Downloads" / "x.zip").write_text("z")
    (h / "Documents" / "Report.txt").write_text("r")
    (h / "Documents" / "notes.txt").write_text("n")
    (h / "Documents" / "My Report.pdf").write_text("p")
    (h / "notes.txt").write_text("home notes")
    (h / "README.md").write_text("r")
    (h / "src" / "a").write_text("a")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: h))
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setitem(CFG, "workspace", h / "Documents")
    return h


def test_known_mistake_documents_downloads_is_fixed_for_reading(home):
    assert tools.resolve_path("~/Documents/Downloads/x.zip", must_exist=True) == home / "Downloads" / "x.zip"
    assert tools.resolve_path_info("~/Documents/Downloads/x.zip", must_exist=True)[1] is True


def test_nothing_is_fixed_without_must_exist(home):
    assert tools.resolve_path("~/Documents/Downloads/x.zip") == home / "Documents" / "Downloads" / "x.zip"
    assert tools.resolve_path("~/Documents/Notes.txt") == home / "Documents" / "Notes.txt"


def test_reviewer_cases_for_resolve_path(home):
    # no more dropping folders in front: these used to land on a different, real file
    assert tools.resolve_path("~/Projects/new/README.md", must_exist=True) == home / "Projects" / "new" / "README.md"
    assert tools.resolve_path("~/Documents/Archive/notes.txt", must_exist=True) == home / "Documents" / "Archive" / "notes.txt"
    assert tools.resolve_path("todo.txt", must_exist=True) == home / "Documents" / "todo.txt"
    # wrong case under home: fixed when unique, for reading
    assert tools.resolve_path("~/documents/report.TXT", must_exist=True) == home / "Documents" / "Report.txt"
    # but not for writing
    assert tools.resolve_path("~/Documents/Notes.txt") == home / "Documents" / "Notes.txt"


def test_ambiguous_case_match_is_not_guessed(home):
    (home / "Documents" / "NOTES.txt").write_text("x")
    assert tools.resolve_path("~/Documents/Notes.txt", must_exist=True) == home / "Documents" / "Notes.txt"


def test_placeholder_home_maps_to_real_home(home):
    assert tools.resolve_path("/home/username/Downloads/x.zip") == home / "Downloads" / "x.zip"
    assert tools.resolve_path("/home/user/Documents") == home / "Documents"


def test_write_move_destination_and_append_never_use_a_corrected_path(home, monkeypatch):
    seen = []
    real = tools.resolve_path
    monkeypatch.setattr(tools, "resolve_path", lambda p, must_exist=False: seen.append((p, must_exist)) or real(p, must_exist))
    CTX.journal = type("J", (), {"before_write": lambda s, p: None, "moved": lambda s, a, b: None})()
    CTX.file_written = None
    tools.t_write_file("~/Documents/Downloads/new.txt", "hi")
    tools.t_append_file("~/Documents/Downloads/new2.txt", "hi")
    tools.t_move_file("~/Documents/Downloads/x.zip", "~/Documents/Downloads/moved.zip")
    assert [m for p, m in seen if "new" in p] == [False, False]
    assert (False in [m for p, m in seen if "moved" in p]) and (True in [m for p, m in seen if p.endswith("x.zip")])


def test_delete_and_move_ask_with_the_corrected_path(home, monkeypatch):
    asked = []
    monkeypatch.setattr(CTX, "ask_user", lambda q: asked.append(q) or False)
    r = tools.guard("delete_file", {"path": "~/Documents/Downloads/x.zip"})
    assert r and "not approved" in r and str(home / "Downloads" / "x.zip") in asked[0]
    assert tools.guard("delete_file", {"path": "~/Documents/Report.txt"}) is None      # exact: no extra question
    assert len(asked) == 1
    monkeypatch.setattr(CTX, "ask_user", lambda q: True)
    assert tools.guard("move_file", {"source": "~/documents/report.txt", "destination": "x"}) is None


# ------------------------------------------------------------------ quote_paths: only quoting, never redirecting a write
UNCHANGED = [
    "rm ~/Documents/Downloads/x.zip", "rm -rf ~/Projects/old/notes.txt", "rm ~/Projects/app/README.md",
    "cp ~/Documents/notes.txt ~/Backup/notes.txt", "cp ~/src/a ~/Documents/Notes.txt",
    "wget -O ~/Downloads/X.zip http://e/x.zip", "rsync -a ~/src/ ~/dst/", "ls ~/Documents/",
    "ssh server rm -rf /home/sam/Projects/app", "find ~/Documents -name x | xargs rm",
    "cat <<EOF\n~/Documents/My Report.pdf is here\n/home/user/x\nEOF", "sudo rm ~/Documents/Downloads/x.zip",
    "ls ~/Documents/sub/../notes.txt", "VAR=~/Documents/x ls", "tar -czf ~/Backups/Documents.tar.gz ~/Documents",
    "mv ~/Documents/notes.txt ~/Documents/sub/notes.txt", "git clone https://x/y ~/Projects/App",
    "ls ~/Documents/My  Report.pdf", "rm ~/Documents/notes.txt.bak", "python3 -c 'print(1)' ~/Documents/Notes.TXT",
    "ls ~/#x", "cp -r ~/src/. ~/Projects", "rm -rf ~/Documents/old ~/Downloads", "ls -l ~/src/ | head",
    "echo 'hi ~/x y'", "curl https://x.org/a/b -o /tmp/q", "ls ~/Downloads *.zip", "rm -rf /",
    'grep "a b" ~/Documents/Report.txt', "mkdir ~/Documents/Downloads/new", "echo hi > ~/Documents/Downloads/o.txt",
    "ls --color=auto", "echo $HOME/x", "rm --title=\"a ~/x b\" ~/Documents/Downloads/x.zip",
    "scp a.txt me@host:/home/user/x", "docker run -v /home/user/x:/x img", "echo /home/user/x > /tmp/o",
    "rm /home/username/x.zip", "ls ~/Documents/a;rm ~/Documents/My Report.pdf.bak",
]


@pytest.mark.parametrize("command", UNCHANGED)
def test_commands_that_write_or_are_not_plain_paths_stay_exactly_as_typed(home, command):
    assert tools.quote_paths(command) == command


def test_exact_existing_path_with_spaces_gets_quotes(home):
    assert tools.quote_paths("ls ~/Documents/My Report.pdf ~/Downloads") == f"ls '{home}/Documents/My Report.pdf' ~/Downloads"
    assert tools.quote_paths("ls ~/Documents/My Report.pdf 2>/dev/null") == f"ls '{home}/Documents/My Report.pdf' 2>/dev/null"
    assert tools.quote_paths("echo done && ls ~/Documents/My Report.pdf>/tmp/o") == \
        f"echo done && ls '{home}/Documents/My Report.pdf'>/tmp/o"
    assert tools.quote_paths("echo hi\t~/Documents/My Report.pdf") == f"echo hi\t'{home}/Documents/My Report.pdf'"
    assert tools.quote_paths("unzip ~/Downloads/my file.zip -d /tmp") == f"unzip '{home}/Downloads/my file.zip' -d /tmp"


def test_a_piece_that_starts_with_slash_tilde_or_dash_is_never_joined(home):
    assert tools.quote_paths("ls ~/Documents/My ~/Downloads") == "ls ~/Documents/My ~/Downloads"
    assert tools.quote_paths("ls ~/Documents/My -l") == "ls ~/Documents/My -l"


def test_trailing_slash_is_kept(home):
    (home / "Documents" / "A B").mkdir()
    assert tools.quote_paths("ls ~/Documents/A B/") == f"ls '{home}/Documents/A B'/"
    assert tools.quote_paths("ls ~/Documents/") == "ls ~/Documents/"


def test_read_only_commands_get_the_known_fixes(home):
    assert tools.quote_paths("ls ~/Documents/Downloads/x.zip") == f"ls {home}/Downloads/x.zip"
    assert tools.quote_paths("cat ~/documents/report.TXT") == f"cat {home}/Documents/Report.txt"
    assert tools.quote_paths("ls /home/username/Documents") == f"ls {home}/Documents"


def test_cd_into_a_file_goes_to_its_folder(home):
    assert tools.quote_paths("cd ~/Documents/notes.txt") == f"cd {home}/Documents"


def test_prepare_command_still_only_prepares(home):
    cmd, _ = tools.prepare_command("ls ~/Downloads/my file.zip")
    assert cmd == "ls ~/Downloads/my file.zip"


def test_rewritten_command_is_what_is_confirmed_and_ledgered(home, monkeypatch):
    from engine import ledger
    asked, written = [], []
    monkeypatch.setattr(CTX, "confirm", lambda q: asked.append(("confirm", q)) or True)
    monkeypatch.setattr(CTX, "ask_user", lambda q: asked.append(("ask_user", q)) or True)
    monkeypatch.setattr(ledger.LEDGER, "write", lambda kind, **kw: written.append((kind, kw)))
    monkeypatch.setattr(tools, "prepare_command", lambda c: ("true", {}))
    tools.t_run_command("cp ~/Documents/My Report.pdf /tmp/zz")
    # changed: asked again with the command that really runs, not through the remembering question
    assert asked and asked[0][0] == "ask_user" and f"'{home}/Documents/My Report.pdf'" in asked[0][1]
    assert any(k == "command_rewritten" and "My Report.pdf'" in kw["actual"] and kw["original"].endswith("/tmp/zz")
               for k, kw in written)
    asked.clear()
    tools.t_run_command("cp ~/Documents/notes.txt /tmp/zz")      # nothing changed: the normal question
    assert asked[0][0] == "confirm"


def test_run_command_really_runs_with_a_spaced_path(home):
    out = tools.t_run_command("cat ~/Downloads/my file.zip")
    assert "z" in out


# ------------------------------------------------------------------ remove unused brains
class FakeStore:
    def __init__(self):
        self.s = {}

    def get_state(self, k):
        return self.s.get(k, "")

    def set_state(self, k, v):
        self.s[k] = v


class FakeApp:
    def __init__(self):
        self.store = FakeStore()


@pytest.fixture
def brains(tmp_path, monkeypatch):
    from actos import settings
    shared = tmp_path / "local-brains.json"
    shared.write_text('{"fast": "%s", "large": "%s", "embed": "nomic-embed-text"}' % (FAST, LARGE))
    monkeypatch.setattr(settings, "SHARED_FILE", shared)
    monkeypatch.setattr(settings, "FILE", tmp_path / "settings.json")
    monkeypatch.setitem(CFG, "local_model", FAST)
    monkeypatch.setitem(CFG, "large_model", LARGE)
    monkeypatch.setitem(CFG, "embed_model", "nomic-embed-text")
    monkeypatch.setattr(memguard, "loaded_models", lambda: [])
    installed = [{"name": FAST, "size": 2.5e9}, {"name": LARGE, "size": 9.5e9},
                 {"name": "nomic-embed-text:latest", "size": 0.3e9}, {"name": "gpt-oss:20b", "size": 13e9},
                 {"name": "llama3.1:8b", "size": 4.9e9}]
    deleted = []

    class R:
        ok = True

        def __init__(self, data=None):
            self.data = data

        def json(self):
            return self.data
    monkeypatch.setattr("requests.get", lambda url, timeout=0: R({"models": installed}))
    monkeypatch.setattr("requests.delete", lambda url, json=None, timeout=0: deleted.append(json["model"]) or R())
    return settings, deleted, installed


def test_unused_brains_are_the_ones_not_fast_large_or_embed(brains):
    settings, _, _ = brains
    assert [u["name"] for u in settings.unused_brains()] == ["gpt-oss:20b", "llama3.1:8b"]


def test_configured_by_settings_file_or_base_name_is_kept(brains, tmp_path):
    settings, _, _ = brains
    (tmp_path / "settings.json").write_text('{"large_model": "gpt-oss:20b", "local_model": "llama3.1"}')
    assert settings.unused_brains() == []


def test_vision_model_pending_download_loaded_and_defaults_are_protected(brains, monkeypatch):
    settings, _, installed = brains
    installed += [{"name": "qwen3.5:4b", "size": 3e9}, {"name": "pending:1b", "size": 1e9},
                  {"name": "loaded:2b", "size": 1e9}, {"name": settings.INKLING, "size": 12e9}]
    app = FakeApp()
    app.store.set_state("big_brain_pending", "pending:1b")
    monkeypatch.setattr(memguard, "loaded_models", lambda: [{"name": "loaded:2b"}])
    assert [u["name"] for u in settings.unused_brains(app)] == ["gpt-oss:20b", "llama3.1:8b"]


def test_declined_models_are_not_offered_again_but_new_ones_are(brains):
    settings, _, installed = brains
    app = FakeApp()
    settings.decline_brains(app, ["gpt-oss:20b", "llama3.1:8b"])
    assert settings.unused_brains(app) == []
    installed.append({"name": "new:3b", "size": 2e9})
    assert [u["name"] for u in settings.unused_brains(app)] == ["new:3b"]


def test_remove_skips_anything_configured_since_and_reports_real_sizes(brains, monkeypatch):
    settings, deleted, _ = brains
    monkeypatch.setitem(CFG, "large_model", "llama3.1:8b")      # chosen after the question was asked
    removed = settings.remove_brains(["gpt-oss:20b", "llama3.1:8b"])
    assert deleted == ["gpt-oss:20b"] and removed == [{"name": "gpt-oss:20b", "gb": 13.0}]


def test_offer_text_is_plain(brains):
    settings, _, _ = brains
    text = settings.brain_offer_text(settings.unused_brains())
    assert "gpt-oss:20b (13.0 GB)" in text and "17.9 GB" in text and "—" not in text


@pytest.fixture
def core_app(tmp_path):
    from actos.calendar_ics import Calendar
    from actos.core import ActOS
    from actos.mail import Mail
    from actos.sources import DocumentWatcher
    from actos.store import Store

    class Brain:
        lock = threading.RLock()
        llm = object()
    store = Store(tmp_path / "t.db")
    return ActOS(store, Calendar(""), Mail(), DocumentWatcher(store, ""), Brain())


def quiet_core(a):
    a.brain_offer_at = datetime(2026, 12, 8, 0, 0)
    a.last_interaction = datetime(2026, 12, 8, 9, 0)
    a.busy, a.confirm_text, a.pending = False, None, None
    return a


def test_offer_waits_for_a_quiet_moment(core_app, monkeypatch):
    from actos import settings
    a = quiet_core(core_app)
    ran = threading.Event()
    monkeypatch.setattr(settings, "unused_brains", lambda app=None: ran.set() or [])
    noon = datetime(2026, 12, 8, 12, 0)
    a.brain_offer_at = datetime(2026, 12, 8, 13, 0)
    assert a.offer_unused_brains(noon) is False                                 # too early
    a.brain_offer_at = datetime(2026, 12, 8, 0, 0)
    for attr, val in (("busy", True), ("confirm_text", "sure?"), ("pending", {"task_id": 1})):
        setattr(a, attr, val)
        assert a.offer_unused_brains(noon) is False, attr
        setattr(a, attr, False if attr == "busy" else None)
    a.last_interaction = datetime(2026, 12, 8, 11, 58)
    assert a.offer_unused_brains(noon) is False                                 # you were just active
    a.last_interaction = datetime(2026, 12, 8, 9, 0)
    assert a.offer_unused_brains(datetime(2026, 12, 8, 23, 0)) is False         # quiet night
    hold, release = threading.Event(), threading.Event()

    def work():                                                                 # the brain is working in a thread
        with a.brain.lock:
            hold.set()
            release.wait(3)
    th = threading.Thread(target=work)
    th.start()
    assert hold.wait(2)
    try:
        assert a.offer_unused_brains(noon) is False
    finally:
        release.set()
        th.join()
    assert a.offer_unused_brains(noon) is True and ran.wait(2)
    assert a.offer_unused_brains(datetime(2026, 12, 8, 12, 30)) is False        # once an hour


def test_question_goes_through_the_normal_card_and_yes_removes(core_app, monkeypatch):
    from actos import settings
    a = quiet_core(core_app)
    unused = [{"name": "gpt-oss:20b", "gb": 13.0}]
    monkeypatch.setattr(settings, "unused_brains", lambda app=None: unused)
    delivered = []
    monkeypatch.setattr(a, "deliver", delivered.append)
    a._brain_offer()
    assert delivered and delivered[0]["type"] == "ask" and "gpt-oss:20b" in delivered[0]["text"]
    task = a.store.get(delivered[0]["task_id"])
    assert task["kind"] == "brains" and a.pending
    gone = []
    monkeypatch.setattr(settings, "remove_brains", lambda names, app=None: gone.extend(names) or [{"name": names[0], "gb": 13.0}])
    reply = a.do_task(task, lambda r: r)
    assert gone == ["gpt-oss:20b"] and "Removed 1 unused brain" in reply and "13.0 GB" in reply and "—" not in reply
    assert a.store.get(task["id"])["status"] == "done"


def test_no_remembers_the_decision_per_model(core_app, monkeypatch):
    from actos import settings
    a = quiet_core(core_app)
    monkeypatch.setattr(settings, "unused_brains", lambda app=None: [{"name": "gpt-oss:20b", "gb": 13.0}])
    monkeypatch.setattr(a, "deliver", lambda m: None)
    a._brain_offer()
    task = a.store.get(a.pending["task_id"])
    a.decline_unused_brains(task)
    assert a.store.get_state("brain_declined:gpt-oss:20b") == "1"


def test_offer_errors_are_logged_not_raised(core_app, monkeypatch):
    from actos import settings
    seen = []
    monkeypatch.setattr("actos.core.log", lambda k, m: seen.append((k, m)))
    monkeypatch.setattr(settings, "unused_brains", lambda app=None: 1 / 0)
    a = quiet_core(core_app)
    a.brain_offer_running = True
    a._brain_offer()
    assert any(k == "ERROR" and "unused brains" in m for k, m in seen) and a.brain_offer_running is False
