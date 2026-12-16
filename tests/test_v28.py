"""Version 28: ask once and remember, learn what matters, workers, ActOS's own browser."""
import threading
from datetime import datetime, timedelta

import pytest

import actos_main
from actos import tools as actos_tools
from actos.calendar_ics import Calendar
from actos.core import ActOS
from actos.mail import Mail
from actos.sources import DocumentWatcher
from actos.store import Store
from engine import ledger as ledger_mod
from engine.tools import CTX, REGISTRY, run_tool, select_tools


class Brain:
    lock = threading.RLock()

    def __init__(self):
        self.calls = []

    def act(self, text):
        self.calls.append((text, set(CTX.allowed_tools or [])))
        return "Two new emails need you: the landlord and the tax office."


class Memory:
    def __init__(self):
        self.facts = []

    def remember(self, fact):
        self.facts.append(fact)
        return "ok"

    def as_text(self, q=""):
        return ""


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(ledger_mod, "LEDGER", ledger_mod.Ledger(tmp_path / "ledger.jsonl"))
    store = Store(tmp_path / "t.db")
    a = ActOS(store, Calendar(""), Mail(), DocumentWatcher(store, ""), Brain())
    said = []
    a.deliver = said.append
    a.said = said
    monkeypatch.setattr(actos_tools, "APP", a)
    monkeypatch.setattr(CTX, "memory", Memory())
    CTX.untrusted, CTX.approved_call, CTX.task_yes_for_outside, CTX.current_tool, CTX.allowed_tools = "", False, False, "", None
    yield a
    CTX.allowed_tools = None


def asker(*answers):
    asked = []
    it = iter(answers)

    def ask(q):
        asked.append(q)
        return next(it, False)
    return ask, asked


# ------------------------------------------------------------------ ask once, remember
def test_a_yes_is_no_longer_remembered_for_later_tasks(app):
    """6.1: only deleting, unsafe sites, paying and shutting down are asked, so each new task asks again."""
    ask, asked = asker(True, True)
    confirm = actos_main.once_per_task(ask)
    CTX.current_tool = "delete_file"
    assert confirm("Delete a.txt?") is True
    assert confirm("Delete b.txt?") is True       # same task: one yes covers it
    app.new_task()
    CTX.current_tool = "delete_file"
    assert confirm("Delete c.txt?") is True
    assert asked == ["Delete a.txt?", "Delete c.txt?"]


def test_taking_an_approval_back(app):
    ask, asked = asker(True, False)
    confirm = actos_main.once_per_task(ask)
    CTX.current_tool = "close_window"
    confirm("Close it?")
    app.revoke_trust("close_window")
    app.new_task()
    CTX.current_tool = "close_window"
    assert confirm("Close it?") is False and len(asked) == 2


def test_shutting_down_is_always_asked(app):
    ask, asked = asker(True, True)
    confirm = actos_main.once_per_task(ask)
    CTX.current_tool = "power"
    confirm("Shut down?")
    app.new_task()
    CTX.current_tool = "power"
    confirm("Shut down?")
    assert len(asked) == 2 and app.trusted_actions() == []


def test_outside_material_is_asked_once_per_task_and_never_remembered(app):
    ask, asked = asker(True, True)
    confirm = actos_main.once_per_task(ask)
    CTX.untrusted, CTX.current_tool = "an email", "write_file"
    assert confirm("Save it?") and confirm("Save the second one?")
    assert len(asked) == 1
    app.new_task(untrusted="an email")
    CTX.current_tool = "write_file"
    confirm("Save again?")
    assert len(asked) == 2 and app.trusted_actions() == []


# ------------------------------------------------------------------ learning what matters
def add(app, title, importance=3, deadline=None, category="personal"):
    tid = app.store.add_task(title, source="voice", importance=importance, category=category,
                             deadline=deadline.isoformat(timespec="minutes") if deadline else None)[0]
    return app.store.get(tid)


def info(app, task, now):
    from actos import rank as R
    return R.score(task, now, [], app.store)[1]


def test_an_unimportant_task_stops_coming_back_after_two_noes(app):
    now = datetime(2026, 11, 23, 10, 0)
    task = add(app, "Sort the photo folder", importance=2)
    for _ in range(2):
        app.learn(task, "no", now)
    assert not app.worth_asking(task, info(app, task, now), now)
    assert app.store.get(task["id"])["status"] == "open"     # still on the list, just not repeated


def test_an_important_task_comes_back_with_longer_gaps(app):
    now = datetime(2026, 11, 23, 10, 0)
    task = add(app, "Submit the tax return", importance=4, deadline=now + timedelta(hours=20))
    app.learn(task, "no", now)
    app.learn(task, "no", now)
    app.store.set_state(f"asked_at:{task['id']}", now.isoformat())
    assert not app.worth_asking(task, info(app, task, now), now + timedelta(minutes=90))   # gap after 2 noes: 2 hours
    assert app.worth_asking(task, info(app, task, now), now + timedelta(hours=2, minutes=1))


def test_a_yes_resets_it(app):
    now = datetime(2026, 11, 23, 10, 0)
    task = add(app, "Call the bank", importance=2)
    app.learn(task, "no", now)
    app.learn(task, "no", now)
    app.learn(task, "yes", now)
    assert app.worth_asking(task, info(app, task, now), now)


def test_strong_patterns_go_into_memory(app):
    now = datetime(2026, 11, 23, 10, 0)
    for i in range(6):
        app.learn(add(app, f"Gym session {i}", category="fitness"), "dismiss", now)
    assert any("fitness" in f and "turns down" in f for f in CTX.memory.facts)
    n = len(CTX.memory.facts)
    app.learn(add(app, "Gym session 9", category="fitness"), "dismiss", now)
    assert len(CTX.memory.facts) == n                       # learned once, not repeated


def test_the_same_sentence_is_not_said_twice(app):
    now = datetime(2026, 11, 23, 10, 0)
    assert app.recently_said("Pay the bill?", now) is False
    assert app.recently_said("Pay the bill?", now + timedelta(minutes=5)) is True
    assert app.recently_said("Pay the bill?", now + timedelta(minutes=30)) is False


# ------------------------------------------------------------------ workers
def test_a_worker_is_proposed_asked_once_and_runs_with_only_its_tools(app):
    ask, asked = asker(True)
    CTX.ask_user = ask
    reply = app.workers.create("check my email every hour and tell me what needs me")
    assert "Started the worker “Email check”" in reply and len(asked) == 1 and "every hour" in asked[0]
    result = app.run_workers(datetime.now())
    assert "landlord" in result
    text, tools = app.brain.calls[-1]
    assert tools == {"check_now", "list_tasks"}
    assert CTX.allowed_tools is None                        # back to normal after the run
    assert any("Email check: Two new emails" in m["text"] for m in app.conversation)
    assert app.run_workers(datetime.now() + timedelta(minutes=10)) is None   # not due again yet
    assert len(asked) == 1                                  # running never asks


def test_a_worker_cannot_use_other_tools(app):
    CTX.allowed_tools = {"list_tasks"}
    out, failed = run_tool("write_file", {"path": "/tmp/x", "content": "y"}, [])
    assert failed and "isn't one of this worker's tools" in out
    assert select_tools("write a file please") == ["list_tasks"]


def test_declining_a_worker_starts_nothing(app):
    ask, _ = asker(False)
    CTX.ask_user = ask
    assert "didn't create" in app.workers.create("watch my downloads for letters")
    assert app.workers.all() == []


def test_stop_pause_and_stop_all(app):
    CTX.ask_user = lambda q: True
    app.workers.create("check my email every hour")
    app.workers.create("daily weather")
    assert REGISTRY["stop_worker"]["fn"](match="email", action="pause").startswith("Paused")
    assert [w["status"] for w in app.workers.all() if w["name"] == "Email check"] == ["paused"]
    assert REGISTRY["stop_all_workers"]["fn"]() == "Stopped 2 worker(s)."
    assert app.workers.all() == []


def test_powerful_tools_are_given_to_workers_since_3_7(app):
    # 3.7 (Sam's decision): workers may use every tool except payments; runs stay at least 10 minutes apart
    class Llm:
        def chat(self, messages, **kw):
            return {"content": '{"name": "Cleaner", "job": "Clean up", "tools": ["run_command", "power", "list_files"], "every_minutes": 5}'}
    app.llm = Llm()
    spec = app.workers.design("tidy my computer regularly")
    assert spec["tools"] == ["run_command", "power", "list_files"] and spec["every_minutes"] == 10


# ------------------------------------------------------------------ browser
def test_the_browser_never_pays(app):
    out = REGISTRY["browser_click"]["fn"](text="Buy now")
    assert "never pays" in out
    out = REGISTRY["browser_type"]["fn"](field="Card number", text="4111")
    assert "never enters payment details" in out


def test_browser_tools_are_offered_when_a_website_is_mentioned():
    names = select_tools("log in to the HomeWiFi website and check my bill")
    assert {"browser_open", "browser_read", "browser_click", "browser_type"} <= set(names)


def test_the_browser_opens_reads_types_and_clicks(app, tmp_path, monkeypatch):
    pytest.importorskip("playwright")
    from engine import browser as B
    page = tmp_path / "form.html"
    page.write_text("<html><title>Test form</title><body><h1>Search the library</h1>"
                    "<label>Query <input name=q></label><button onclick=\"document.title='Clicked '+"
                    "document.querySelector('input').value\">Find</button></body></html>")
    monkeypatch.setattr(B, "PROFILE", tmp_path / "profile")
    monkeypatch.setenv("ACT_BROWSER_HEADLESS", "1")
    br = B.Browser()
    monkeypatch.setattr(B, "BROWSER", br)
    import actos.abilities as ab
    monkeypatch.setattr(ab, "BROWSER", br)
    CTX.confirm = lambda q: True
    try:
        with pytest.raises(RuntimeError):   # 4.2: the tool never opens file:// links
            REGISTRY["browser_open"]["fn"](url=page.as_uri())
        ab._need_browser()
        assert "Test form" in br.go(page.as_uri())
        text = REGISTRY["browser_read"]["fn"]()
        assert "Search the library" in text and "button/submit: Find" in text
        assert "Typed into" in REGISTRY["browser_type"]["fn"](field="Query", text="PBPK models")
        assert REGISTRY["browser_click"]["fn"](text="Find").startswith("Clicked “Find”")
        assert br.call(lambda p: p.title()) == "Clicked PBPK models"
    finally:
        br.stop()


# ------------------------------------------------------------------ bigger brain
def test_big_brains_keep_full_working_memory(monkeypatch):
    from engine import config
    monkeypatch.setitem(config.CFG, "num_ctx", 0)
    monkeypatch.setattr(config, "gpu_memory_mb", lambda: 4096)
    monkeypatch.setitem(config.CFG, "local_model", "gpt-oss:20b")
    assert config.choose_context() == 8192
    monkeypatch.setitem(config.CFG, "local_model", "qwen3.5:9b-q8_0")
    assert config.choose_context() == 8192
    monkeypatch.setitem(config.CFG, "local_model", "qwen3.5:4b")
    assert config.choose_context() == 4096


def test_gpt_oss_reasons_briefly_and_stays_loaded(monkeypatch):
    from engine import brain
    sent = {}
    o = brain.Ollama()
    o.model = "gpt-oss:20b"
    monkeypatch.setattr(o, "_send", lambda body, stream: sent.update(body) or {"content": "ok"})
    o.chat([{"role": "user", "content": "hi"}])
    assert sent["think"] == "low" and sent["keep_alive"] == __import__("engine.config").config.CFG["keep_alive_large"]


def test_a_brain_too_big_for_this_computer_is_refused(app, monkeypatch):
    from actos import settings
    from engine import config
    monkeypatch.setattr(config, "ram_mb", lambda: 8000)
    ok, msg = settings.set_brain(app, "gpt-oss:20b")
    assert not ok and "needs about 15 GB" in msg and "8 GB" in msg


def test_not_enough_disk_space_is_said_before_downloading(app, monkeypatch):
    from actos import settings
    from engine import config
    import shutil
    monkeypatch.setattr(config, "ram_mb", lambda: 15800)
    monkeypatch.setattr(settings, "installed_models", lambda: ["qwen3:4b-instruct-2507-q4_K_M"])
    monkeypatch.setattr(shutil, "disk_usage", lambda p: type("U", (), {"free": 9e9})())
    ok, msg = settings.set_brain(app, "gpt-oss:20b")
    assert not ok and "17 GB of free disk space" in msg


def test_switches_to_the_bigger_brain_once(app, monkeypatch):
    from actos import settings
    from engine import config
    calls = []
    monkeypatch.setattr(config, "ram_mb", lambda: 15800)
    monkeypatch.setattr(settings, "installed_models", lambda: ["qwen3:4b-instruct-2507-q4_K_M"])
    monkeypatch.setattr(settings, "set_brain", lambda a, m=None, mode=None: calls.append(m) or (True, "Downloading gpt-oss:20b"))
    monkeypatch.setitem(config.CFG, "local_model", "qwen3:4b-instruct-2507-q4_K_M")
    monkeypatch.setattr(settings, "load", lambda: {})
    settings.apply(app)
    settings.apply(app)                                        # a restart: not again
    assert calls == ["gpt-oss:20b"]
    assert any("more accurate brain" in m["text"] for m in app.conversation)


def test_a_smaller_computer_gets_the_10_gb_brain(app, monkeypatch):
    from actos import settings
    from engine import config
    calls = []
    monkeypatch.setattr(config, "ram_mb", lambda: 12000)
    monkeypatch.setattr(settings, "installed_models", lambda: ["qwen3:4b-instruct-2507-q4_K_M"])
    monkeypatch.setattr(settings, "set_brain", lambda a, m=None, mode=None: calls.append(m) or (True, "Switched"))
    monkeypatch.setitem(config.CFG, "local_model", "qwen3:4b-instruct-2507-q4_K_M")
    monkeypatch.setattr(settings, "load", lambda: {})
    settings.apply(app)
    assert calls == ["qwen3.5:9b-q8_0"]


def test_screen_questions_use_the_vision_brain_when_the_main_one_cant_see(monkeypatch):
    import actos.abilities as ab
    from engine import config
    monkeypatch.setitem(config.CFG, "local_model", "gpt-oss:20b")
    monkeypatch.setattr(ab, "_sees", lambda m: m == "qwen3.5:4b")
    assert ab.vision_model() == "qwen3.5:4b"
