"""3.6: instant buttons and microphone, the microphone after a restart, context in conversations,
Inkling 2 Mini as the local brain, and hands-free computer control."""
import threading
import time
from types import SimpleNamespace

import pytest

from engine import brain as B, config
from engine.tools import CTX

INK = "hf.co/unsloth/Inkling-2-Mini-GGUF:UD-IQ3_XXS"
FAST = "qwen3:4b-instruct-2507-q4_K_M"


def wait_for(cond, seconds=5):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


# ------------------------------------------------------------------ Inkling 2 Mini as the local brain
class Local:
    def __init__(self, model):
        self.fast_llm = self.llm = B.Ollama(model)
        self.large_llm = None


@pytest.fixture
def brains(tmp_path, monkeypatch):
    """An ActOS with one big brain (qwen3.5:9b), as most 3.3 to 3.5 installs have it."""
    from actos import settings
    from actos.store import Store
    monkeypatch.setitem(config.CFG, "local_model", "qwen3.5:9b")
    monkeypatch.setitem(config.CFG, "large_model", "")
    monkeypatch.setattr(settings, "save", lambda **kw: None)
    app = SimpleNamespace(store=Store(tmp_path / "t.db"), messages=[], brain=Local("qwen3.5:9b"),
                          llm=SimpleNamespace(model="qwen3.5:9b", num_ctx=8192), network=SimpleNamespace(state="online"))
    app.add_message = lambda who, text: app.messages.append(text)
    have = ["qwen3.5:9b", "nomic-embed-text:latest"]
    monkeypatch.setattr(settings, "installed_models", lambda: list(have))
    downloads = {}
    monkeypatch.setattr(settings, "fetch", lambda model, then: downloads.__setitem__(model, then))
    cleaned = []
    monkeypatch.setattr(settings, "clean_models", lambda a, keep=None: cleaned.append(
        (config.CFG["local_model"], config.CFG["large_model"])) or ([], 0.0))
    monkeypatch.setattr(config, "ram_mb", lambda: 15800)
    return SimpleNamespace(app=app, have=have, downloads=downloads, cleaned=cleaned, settings=settings)


def slots(app):
    return config.CFG["local_model"], config.CFG["large_model"], getattr(app.brain.large_llm, "model", None)


def test_inkling_stays_the_large_brain_when_it_arrives_before_the_fast_brain(brains):
    s, app = brains.settings, brains.app
    s.two_brains(app)                                    # 9B does everything until the fast brain is there
    assert slots(app) == ("qwen3.5:9b", "qwen3.5:9b", None)
    s._switch(app, INK)                                  # Inkling finishes downloading first
    assert slots(app) == ("qwen3.5:9b", INK, INK)
    brains.downloads[FAST](True, "")                     # then the fast brain
    assert slots(app) == (FAST, INK, INK)
    assert brains.cleaned[-1] == (FAST, INK)             # old brains removed only with both in place
    assert "Inkling" in app.messages[-1]


def test_inkling_stays_the_large_brain_when_the_fast_brain_arrives_first(brains):
    s, app = brains.settings, brains.app
    s.two_brains(app)
    brains.downloads[FAST](True, "")
    assert slots(app) == (FAST, "qwen3.5:9b", "qwen3.5:9b")
    s._switch(app, INK)
    assert slots(app) == (FAST, INK, INK)


def test_a_big_model_with_only_a_fast_brain_becomes_the_large_brain(brains, monkeypatch):
    monkeypatch.setitem(config.CFG, "local_model", FAST)
    brains.settings._switch(brains.app, INK)
    assert slots(brains.app) == (FAST, INK, INK)


def test_inkling_is_downloaded_once_as_the_large_brain(brains):
    s, app = brains.settings, brains.app
    assert s.inkling_default(app) is True
    assert app.store.get_state("big_brain_pending") == INK and app.store.get_state("big_brain_retry_at")
    assert "Inkling 2 Mini" in app.messages[-1]
    assert s.inkling_default(app) is False and len(app.messages) == 1     # once


def test_inkling_already_there_is_switched_on_at_once(brains, monkeypatch):
    monkeypatch.setitem(config.CFG, "local_model", FAST)
    brains.have.append(INK)
    assert brains.settings.inkling_default(brains.app) is True
    assert slots(brains.app) == (FAST, INK, INK)


def test_inkling_isnt_downloaded_without_the_memory_for_it(brains, monkeypatch):
    monkeypatch.setattr(config, "ram_mb", lambda: 7800)
    assert brains.settings.inkling_default(brains.app) is False
    assert not brains.app.store.get_state("big_brain_pending")


def test_without_ollama_running_the_inkling_plan_waits_for_the_next_start(brains, monkeypatch):
    monkeypatch.setattr(brains.settings, "installed_models", lambda: [])
    assert brains.settings.inkling_default(brains.app) is False
    assert not brains.app.store.get_state("inkling_v36")


def test_an_ollama_too_old_for_the_brain_is_updated_and_the_brain_switched_on_again(brains, monkeypatch):
    from actos import updates
    s, app = brains.settings, brains.app
    ran = []
    monkeypatch.setattr(updates, "run_with_password", lambda cmd, log_path, **kw: ran.append(cmd) or 0)
    assert s.fix_ollama(app, INK, "connection refused") is False                      # not a version problem
    app.network.state = "no_dns"
    assert s.fix_ollama(app, INK, 'unknown model architecture: "inkling2"') is False   # offline: later
    assert app.store.get_state("ollama_update_pending") == INK
    app.network.state = "online"
    assert s.fix_ollama(app, INK, 'unknown model architecture: "inkling2"') is True
    assert wait_for(lambda: any("switched on again" in m for m in app.messages))
    assert "ollama.com/install.sh" in ran[0][-1] and slots(app)[1:] == (INK, INK)
    assert not app.store.get_state("ollama_update_pending")
    assert s.fix_ollama(app, INK, "unknown model architecture") is False               # at most once a day


def test_when_the_connection_returns_a_waiting_ollama_update_starts(tmp_path, monkeypatch):
    from actos import settings
    from actos.calendar_ics import Calendar
    from actos.core import ActOS
    from actos.mail import Mail
    from actos.sources import DocumentWatcher
    from actos.store import Store

    class Brain:
        lock = threading.RLock()
    store = Store(tmp_path / "t.db")
    app = ActOS(store, Calendar(""), Mail(), DocumentWatcher(store, ""), Brain())
    app.deliver = lambda x: None
    fixed = []
    monkeypatch.setattr(settings, "fix_ollama", lambda a, model, error: fixed.append(model))
    monkeypatch.setattr(settings, "two_brains", lambda a: None)
    store.set_state("ollama_update_pending", INK)
    app.back_online(200)
    assert fixed == [INK]


def test_a_large_brain_that_cant_run_is_repaired_instead_of_only_reported(monkeypatch):
    monkeypatch.setitem(config.CFG, "brain_mix", "auto")
    monkeypatch.setattr(B, "gather", lambda text: "")
    monkeypatch.setattr(CTX, "learning", type("L", (), {"add": lambda *a, **k: None})())
    told, fixing = [], []
    monkeypatch.setattr(CTX, "notify", told.append)
    monkeypatch.setattr(CTX, "fix_runtime", lambda model, error: fixing.append(model) or True)

    class LLM:
        def __init__(self, model, broken=False):
            self.model, self.broken, self.num_ctx = model, broken, 8192

        def chat(self, messages, tools=None, **kw):
            if self.broken:
                raise B.ModelBroken('unknown model architecture: "inkling2"')
            return {"content": "Here is the summary."}

        def json(self, system, text, schema, **kw):
            return {"mode": "act"}
    b = B.LocalBrain()
    b.fast_llm = b.llm = LLM(FAST)
    b.large_llm = LLM(INK, broken=True)
    assert b.ask("summarize my notes about the reactor") == "Here is the summary."
    assert fixing == [INK] and told == [] and b.large_llm is None


# ------------------------------------------------------------------ instant microphone, Stop, context (tasks 1 to 3)
class FakeMic:
    def __init__(self, frames):
        import collections
        self.recent = collections.deque(frames, maxlen=64)
        self.queue = []
        self.muted = threading.Event()

    def drain(self):
        self.queue.clear()

    def since(self, t):
        return [f for when, f in list(self.recent) if when >= t]

    def get(self, timeout=0.2):
        return self.queue.pop(0) if self.queue else None


def test_words_said_right_after_the_tap_are_kept():
    import numpy as np
    from engine import audio
    tap = time.time() - 1.0
    loud = (np.sin(np.arange(1280) / 3) * 4000).astype(np.int16)
    quiet = np.zeros(1280, dtype=np.int16)
    frames = [(tap - 3, loud)] + [(tap + i * 0.08, loud) for i in range(10)] + [(tap + 0.8 + i * 0.08, quiet) for i in range(30)]
    mic = FakeMic(frames)
    got = audio.record_utterance(mic, wait_for_speech=0.5, max_len=10, silence_end=0.0001, since=tap)
    assert got is not None and len(got) >= 10 * 1280          # the speech from before recording started is there
    assert audio.record_utterance(FakeMic([]), wait_for_speech=0.2, since=tap) is None


def test_the_beep_doesnt_hold_up_listening_and_the_mic_ignores_it(monkeypatch):
    from engine import audio
    started = []
    monkeypatch.setattr(audio.shutil, "which", lambda name: "/usr/bin/pw-play" if name == "pw-play" else None)
    monkeypatch.setattr(audio.subprocess, "Popen", lambda *a, **k: started.append(a[0]))
    mic = FakeMic([])
    t = time.time()
    audio.beep(mic=mic)
    assert time.time() - t < 0.1 and started and mic.muted.is_set()
    assert wait_for(lambda: not mic.muted.is_set(), 2)


def test_stop_and_talk_buttons(tmp_path, monkeypatch):
    import json
    import queue
    import socket
    import urllib.request
    from actos import panel_api
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setenv("ACT_PANEL_PORT", str(port))
    monkeypatch.setitem(panel_api._CURRENT, "server", None)
    stopped = []
    app = SimpleNamespace(activity="speaking", inputs=queue.Queue(), wakeup=threading.Event(),
                          interrupt=lambda: stopped.append(1))
    server = panel_api.start(app)

    def post(path):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=b"{}", method="POST",
                                     headers={"X-ActOS-Token": panel_api.token(), "Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(req, timeout=5).read())
    try:
        assert post("/stop")["ok"] and stopped == [1]
        before = time.time()
        assert post("/listen")["ok"] and stopped == [1, 1]        # Talk while it speaks: it stops speaking first
        kind, at = app.inputs.get_nowait()
        assert kind == "listen" and before - 1 <= at <= time.time()  # listening counts from the tap
    finally:
        server.shutdown()
        server.server_close()


def test_the_stop_button_ends_a_task_between_steps(monkeypatch):
    from engine import tools as T
    monkeypatch.setattr(B, "gather", lambda text: "")
    monkeypatch.setattr(CTX, "learning", type("L", (), {"add": lambda *a, **k: None})())
    stop = threading.Event()
    ran = []
    monkeypatch.setitem(T.REGISTRY, "test_step", {"name": "test_step", "description": "a test step",
                                                  "fn": lambda: ran.append(1) or stop.set() or "done",
                                                  "schema": {"type": "object", "properties": {}, "required": []}})

    class LLM:
        model, num_ctx = FAST, 8192

        def chat(self, messages, tools=None, **kw):
            return {"content": "", "tool_calls": [{"function": {"name": "test_step", "arguments": {}}}]}
    b = B.LocalBrain()
    b.llm = b.fast_llm = LLM()
    b.large_llm = None
    reply = b._run_routed("keep doing the test step", {"mode": "act"}, stop)
    assert ran == [1] and "stopped" in reply.lower()


def test_follow_ups_see_what_the_last_steps_found(monkeypatch):
    from engine import tools as T
    monkeypatch.setattr(T, "RECENT_RESULTS", __import__("collections").deque(maxlen=8))
    T.remember_result("web_search", {"query": "falcon studio download"}, "1. Falcon Studio 2.1 https://example.org/hts.zip")
    note = T.recent_results_note()
    assert "hts.zip" in note and "'it'" in note
    assert config.CFG["follow_up_seconds"] >= 10


def test_workers_wait_until_you_have_been_quiet_for_two_minutes(tmp_path):
    from datetime import datetime, timedelta
    from actos.calendar_ics import Calendar
    from actos.core import ActOS
    from actos.mail import Mail
    from actos.sources import DocumentWatcher
    from actos.store import Store

    class Brain:
        lock = threading.RLock()

        def act(self, text):
            return "Two new emails need you."
    store = Store(tmp_path / "t.db")
    app = ActOS(store, Calendar(""), Mail(), DocumentWatcher(store, ""), Brain())
    app.deliver = lambda x: None
    CTX.ask_user = lambda q: True
    app.workers.create("check my email every hour")
    app.touch()
    now = datetime.now()
    assert app.run_workers(now) is None                                   # you just asked something
    assert app.run_workers(now + timedelta(minutes=3)) == "Two new emails need you."


# ------------------------------------------------------------------ hands-free: keyboard
@pytest.fixture
def keys(monkeypatch):
    from actos import abilities as A
    sent = []
    monkeypatch.setattr(A, "ydotool", lambda *args, stdin=None: sent.append((args, stdin)))
    clip = []
    monkeypatch.setattr(A, "set_clipboard", clip.append)
    monkeypatch.setattr(A.time, "sleep", lambda s: None)
    monkeypatch.setattr(A, "_KEYBOARD", {"old": False, "us": True, "layout_at": time.time()})
    return SimpleNamespace(A=A, sent=sent, clip=clip)


def test_keys_on_ubuntus_older_ydotool_use_names_that_press_the_right_key(keys):
    A = keys.A
    A._KEYBOARD["old"] = True
    A.t_press_keys("ctrl+v")
    A.t_press_keys("Return")              # "return" would press R on this version
    A.t_press_keys("escape")              # and "escape" E
    A.t_press_keys("space")               # and "space" S: typed as a space instead
    assert [s[0] for s in keys.sent] == [("key", "ctrl+v"), ("key", "enter"), ("key", "esc"), ("type", "--file", "-")]
    assert keys.sent[-1][1] == " "
    with pytest.raises(RuntimeError):
        A.t_press_keys("print")             # unknown names are refused, never turned into a letter


def test_keys_on_newer_ydotool_use_key_codes(keys):
    keys.A.t_press_keys("ctrl+shift+t")
    assert keys.sent[-1][0] == ("key", "29:1", "42:1", "20:1", "20:0", "42:0", "29:0")


def test_typing_uses_the_keyboard_for_plain_text_and_pastes_the_rest(keys):
    A = keys.A
    A.t_type_text("hello -world")
    assert keys.sent[-1] == (("type", "--file", "-"), "hello -world")   # from stdin: a leading dash is just text
    assert "pasted" in A.t_type_text("Grüße aus München, नमस्ते")         # ydotool can't type these
    assert keys.clip[-1] == "Grüße aus München, नमस्ते" and keys.sent[-1][0] == ("key", "29:1", "47:1", "47:0", "29:0")
    A.t_type_text("ls -la", terminal=True)
    A._KEYBOARD["us"] = False                                             # a German keyboard: y and z would swap
    A.t_type_text("yes")
    assert keys.clip[-1] == "yes"


def test_without_its_background_service_the_keyboard_says_how_to_fix_it(monkeypatch):
    from actos import abilities as A
    monkeypatch.setattr(A.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(A.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stdout="", stderr="failed"))
    with pytest.raises(RuntimeError, match="ydotoold"):
        A.ydotool("type", "--file", "-", stdin="x")


def test_the_installer_sets_up_keyboard_control_for_both_ydotool_versions():
    from pathlib import Path
    text = (Path(__file__).resolve().parents[1] / "install.sh").read_text()
    assert "ydotoold wl-clipboard" in text and "/tmp/.ydotool_socket" in text and "--socket-path=$SOCK" in text
    assert "chmod 0600 $SOCK" in text and "toolkit-accessibility true" in text and "libfuse2t64" in text
    assert "0666" not in text                       # only your user may type through it


# ------------------------------------------------------------------ hands-free: missing programs, opening apps
def test_a_missing_command_says_which_package_has_it(tmp_path, monkeypatch):
    from engine import tools as T
    helper = tmp_path / "cnf"
    helper.write_text("#!/bin/sh\necho \"Command '$2' not found, but can be installed with:\" >&2\n"
                      "echo \"sudo apt install p7zip-full\" >&2\nexit 127\n")
    helper.chmod(0o755)
    monkeypatch.setattr(T, "CNF_HELPER", str(helper))
    hint = T.missing_program_hint("/bin/sh: 1: 7z: not found")
    assert "Command '7z' not found" in hint and "sudo apt install p7zip-full" in hint
    assert T.missing_program_hint("something else went wrong") == ""


def test_installed_programs_open_by_their_name_in_the_app_list(tmp_path, monkeypatch):
    from engine import tools as T
    entry = tmp_path / "actos-falcon-studio.desktop"
    entry.write_text("[Desktop Entry]\nType=Application\nName=Falcon Studio\nExec=/x/Falcon.AppImage\n")
    (tmp_path / "calc.desktop").write_text("[Desktop Entry]\nType=Application\nName=Calculator\nExec=calc\n")
    monkeypatch.setattr(T, "APP_ENTRY_DIRS", [tmp_path])
    monkeypatch.setattr(T.shutil, "which", lambda name: "/usr/bin/gio" if name == "gio" else None)
    assert T.app_command("Falcon Studio") == f"gio launch {entry}"
    assert T.app_command("falcn studio") == f"gio launch {entry}"       # as speech recognition may spell it
    assert T.app_command("Photoshop") is None
    assert T.app_command("studio; rm -rf ~") is None                          # nothing is built from the words


# ------------------------------------------------------------------ hands-free: downloads
class Files:
    """A small web server for downloads: names from the server, links that break, links that don't exist."""

    def __init__(self, body, name="Falcon-Studio-1.0.zip", break_after=None):
        import http.server
        outer = self
        self.body, self.ranges, self.breaks = body, [], [break_after] if break_after else []

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path == "/missing":
                    self.send_response(404)
                    self.end_headers()
                    return
                start = 0
                rng = self.headers.get("Range")
                outer.ranges.append(rng)
                if rng:
                    start = int(rng.split("=")[1].split("-")[0])
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{len(outer.body) - 1}/{len(outer.body)}")
                else:
                    self.send_response(200)
                self.send_header("Content-Disposition", f'attachment; filename="{name}"')
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(len(outer.body) - start))
                self.end_headers()
                cut = outer.breaks.pop(0) if outer.breaks else None
                self.wfile.write(outer.body[start:cut] if cut else outer.body[start:])
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A home folder of its own: Downloads, Applications, the app list."""
    from actos import software as SW
    h = tmp_path / "home"
    for d in ("Downloads", "Desktop", "Documents"):
        (h / d).mkdir(parents=True)
    monkeypatch.setenv("ACT_DOWNLOADS", str(h / "Downloads"))
    monkeypatch.setattr(SW, "HOME", h)
    monkeypatch.setattr(SW, "APPS", h / "Applications")
    monkeypatch.setattr(SW, "BIN", h / ".local/bin")
    monkeypatch.setattr(SW, "MENU", h / ".local/share/applications")
    monkeypatch.setattr(SW, "ICONS", h / ".local/share/icons")
    monkeypatch.setattr(SW, "_pause", lambda s: None)
    monkeypatch.setattr(SW, "_online", lambda: True)
    monkeypatch.setattr(CTX, "stop", None)
    asked = []
    monkeypatch.setattr(CTX, "confirm", lambda q: asked.append(q) or True)
    return SimpleNamespace(path=h, SW=SW, asked=asked, dl=h / "Downloads")


def test_a_download_that_breaks_off_continues_where_it_stopped(home):
    body = bytes(range(256)) * 4000
    files = Files(body, break_after=300_000)
    try:
        path = home.SW.fetch(files.url + "/get")
    finally:
        files.close()
    assert path == home.dl / "Falcon-Studio-1.0.zip" and path.read_bytes() == body
    assert files.ranges[0] is None and files.ranges[1] == "bytes=262144-"      # only the rest was loaded again
    assert sorted(p.name for p in home.dl.iterdir()) == ["Falcon-Studio-1.0.zip"]   # no leftovers


def test_a_stopped_download_continues_when_asked_again(home, monkeypatch):
    body = b"z" * 2_500_000
    files = Files(body)
    stop = threading.Event()
    real_write = home.SW.os.replace
    try:
        monkeypatch.setattr(CTX, "stop", stop)
        calls = {"n": 0}
        original = home.SW.requests.models.Response.iter_content

        def slow(self, chunk_size=1, decode_unicode=False):
            for chunk in original(self, chunk_size, decode_unicode):
                calls["n"] += 1
                if calls["n"] == 2:
                    stop.set()                   # you pressed Stop during the download
                yield chunk
        monkeypatch.setattr(home.SW.requests.models.Response, "iter_content", slow)
        assert "Stopped" in home.SW.t_download_file(files.url + "/get")
        monkeypatch.setattr(CTX, "stop", None)
        monkeypatch.setattr(home.SW.requests.models.Response, "iter_content", original)
        out = home.SW.t_download_file(files.url + "/get")
    finally:
        files.close()
    assert "Downloaded" in out and (home.dl / "Falcon-Studio-1.0.zip").read_bytes() == body
    assert files.ranges[-1] and files.ranges[-1].startswith("bytes=")
    assert real_write is home.SW.os.replace


def test_a_dead_link_is_reported_plainly(home):
    files = Files(b"x")
    try:
        with pytest.raises(RuntimeError, match="doesn't work"):
            home.SW.fetch(files.url + "/missing")
    finally:
        files.close()


def test_browser_downloads_land_in_downloads_without_overwriting(home, monkeypatch):
    pytest.importorskip("playwright")
    from engine import tools as T
    from engine.browser import BROWSER
    monkeypatch.setenv("ACT_BROWSER_HEADLESS", "1")
    (home.dl / "Falcon-Studio-1.0.zip").write_bytes(b"your older copy")
    body = b"p" * 600_000
    files = Files(body)
    try:
        try:
            BROWSER.go("about:blank")
        except Exception as e:
            pytest.skip(f"no browser here: {e}")
        page = f"<a href='{files.url}/get'>Download Falcon Studio</a>"
        BROWSER.call(lambda p: p.set_content(page))
        out = BROWSER.click("Download Falcon Studio")
        out2 = BROWSER.go(files.url + "/get")
    finally:
        BROWSER.stop()
        wait_for(lambda: not BROWSER.thread.is_alive(), 10)
        files.close()
    assert "Downloaded:" in out and "Falcon-Studio-1.0 (1).zip" in out and "(2).zip" in out2
    assert (home.dl / "Falcon-Studio-1.0.zip").read_bytes() == b"your older copy"
    assert (home.dl / "Falcon-Studio-1.0 (1).zip").read_bytes() == body
    assert any("(1).zip" in r for r in T.RECENT_RESULTS)             # "install it" knows the file


# ------------------------------------------------------------------ hands-free: installing anything
def fake_appimage(path, electron=True):
    path.write_text("#!/bin/sh\nif [ \"$1\" = --appimage-extract ]; then mkdir -p squashfs-root; "
                    + ("touch squashfs-root/chrome-sandbox; " if electron else "") + "exit 0; fi\nsleep 5\n")
    path.chmod(0o644)
    return path


def test_install_falcon_studio_by_name_from_an_appimage_in_downloads(home, monkeypatch):
    SW = home.SW
    fake_appimage(home.dl / "Falcon-Studio-1.0-x86_64.AppImage")
    (home.path / "Documents" / "Falcon").mkdir()          # the design files: not a program, never "installed"
    (home.path / "Documents" / "Falcon" / "panel-a.dxf").write_text("drawing")
    started = []
    monkeypatch.setattr(SW, "start_check", lambda cmd, **k: started.append(cmd))
    monkeypatch.setattr(SW, "apt_install", lambda *p, **k: SimpleNamespace(returncode=0, stdout="", stderr=""))
    monkeypatch.setattr(SW, "userns_restricted", lambda: True)
    out = SW.t_install_software("Falcn studio")             # spelled as speech recognition may write it
    target = home.path / "Applications" / "Falcon-Studio-1.0-x86_64.AppImage"
    assert "Installed Falcon Studio as an AppImage" in out and "opens fine" in out
    assert target.exists() and target.stat().st_mode & 0o111 and not (home.dl / target.name).exists()
    entry = (home.path / ".local/share/applications/actos-falcon-studio.desktop").read_text()
    assert "Name=Falcon Studio" in entry and f"Exec={target} --no-sandbox" in entry   # Electron on Ubuntu 24.04+
    assert started == [[str(target), "--no-sandbox"]] and len(home.asked) == 1
    assert "already installed" in SW.t_install_software("Falcon Studio")


def test_a_python_program_in_a_zip_gets_its_own_environment_and_launcher(home, monkeypatch):
    import zipfile
    SW = home.SW
    with zipfile.ZipFile(home.dl / "falcon_studio.zip", "w") as z:
        z.writestr("falcon_studio/main.py", "import tkinter\nprint('Falcon Studio')\n")
        z.writestr("falcon_studio/icon.png", b"\x89PNG fake")
        z.writestr("../outside.txt", "must not escape")
    monkeypatch.setattr(SW, "start_check", lambda cmd, **k: None)
    out = SW.t_install_software(str(home.dl / "falcon_studio.zip"))
    root = home.path / "Applications" / "falcon-studio" / "falcon_studio"
    launcher = home.path / ".local/bin/falcon-studio"
    assert "Installed Falcon Studio as a Python program" in out
    assert (root / ".venv" / "bin" / "python").exists() and launcher.stat().st_mode & 0o111
    assert f'cd "{root}" && exec "{root}/.venv/bin/python" "main.py"' in launcher.read_text()
    entry = (home.path / ".local/share/applications/actos-falcon-studio.desktop").read_text()
    assert "Terminal=false" in entry and "actos-falcon-studio.png" in entry          # a window app, with its icon
    assert not (home.path / "Applications" / "outside.txt").exists() and not (home.path / "outside.txt").exists()


def test_a_deb_goes_through_apt_so_its_dependencies_come_along(home, monkeypatch):
    SW = home.SW
    deb = home.dl / "falcon-studio_2.0_amd64.deb"
    deb.write_bytes(b"!<arch>\n")
    calls = []
    monkeypatch.setattr(SW, "apt_install", lambda *p, **k: calls.append(p) or SimpleNamespace(returncode=0, stdout="", stderr=""))
    monkeypatch.setattr(SW, "start_check", lambda cmd, **k: None)
    out = SW.t_install_software("falcon-studio_2.0_amd64.deb")
    assert calls == [(str(deb.resolve()),)] and "system package" in out


def test_an_unsafe_archive_is_refused(home, monkeypatch):
    import io
    import tarfile
    SW = home.SW
    bad = home.dl / "falcon-studio.tar.gz"
    with tarfile.open(bad, "w:gz") as t:
        data = b"evil"
        info = tarfile.TarInfo("../../evil.sh")
        info.size = len(data)
        t.addfile(info, io.BytesIO(data))
    with pytest.raises(RuntimeError, match="unpacking"):
        SW.install_path(bad)
    assert not (home.path / "evil.sh").exists() and not (home.path / "Applications" / "evil.sh").exists()
    assert list((home.path / "Applications").iterdir()) == []          # nothing half-unpacked is left


def test_a_program_that_cant_be_found_leads_to_a_question_not_a_guess(home, monkeypatch):
    SW = home.SW
    (home.path / "Documents" / "Falcon").mkdir()
    (home.path / "Documents" / "Falcon" / "channel-geometry.dxf").write_text("confidential")

    def none(name):
        raise RuntimeError("couldn't find or install falcon-studio")
    monkeypatch.setattr(SW, "install_by_name", none)
    with pytest.raises(RuntimeError, match="Ask the user where it is"):
        SW.t_install_software("Falcon Studio")


def test_a_program_that_wont_start_reports_why(home, monkeypatch):
    SW = home.SW
    problem = SW.start_check(["sh", "-c", "echo 'error while loading shared libraries: libgtk-3.so.0' >&2; exit 127"],
                             seconds=3)
    assert "libgtk-3.so.0" in problem
    assert SW.start_check(["sh", "-c", "sleep 2"], seconds=0.3) is None


def test_workers_can_install_and_download_never_pay():
    # 3.7: Sam's decision; workers may do everything except payments
    from actos.workers import allowed_for_workers
    assert allowed_for_workers("install_software") and allowed_for_workers("download_file")
    assert not allowed_for_workers("pay_invoice") and not allowed_for_workers("checkout_cart")
