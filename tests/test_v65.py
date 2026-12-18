"""6.5 (TASKS.md): the microphone is never switched off by the brain, and every start listens again."""
import threading

import pytest

from actos import tools as actos_tools
from actos.calendar_ics import Calendar
from actos.core import ActOS
from actos.mail import Mail
from actos.sources import DocumentWatcher
from actos.store import Store
from engine.tools import CTX, REGISTRY, run_tool

import actos_main


class Brain:
    lock = threading.RLock()

    def __init__(self):
        self.llm = None
        self.requests = []


@pytest.fixture
def app(tmp_path, monkeypatch):
    store = Store(tmp_path / "t.db")
    a = ActOS(store, Calendar(""), Mail(), DocumentWatcher(store, ""), Brain())
    a.deliver = lambda x: None
    monkeypatch.setattr(actos_tools, "APP", a)
    CTX.untrusted, CTX.run_records, CTX.rag, CTX.allowed_tools = "", [], None, None
    return a


# ---------------------------------------------------------------- 1A
def test_the_brain_cannot_switch_the_microphone_off(app):
    assert "stop_listening" not in REGISTRY
    run_tool("stop_listening", {}, [])            # a brain that still asks for it gets nothing
    assert app.listening is True


def session(app):
    asked = []
    s = actos_main.Session(app.brain, app, lambda text: asked.append(text) or "done")
    return s, asked


@pytest.mark.parametrize("words", ["stop listening", "Okay Nova, microphone off", "please turn the microphone off",
                                   "mic off"])
def test_the_words_themselves_still_switch_it_off(app, words):
    s, asked = session(app)
    reply = s.respond(words)
    assert app.listening is False and asked == [] and "Microphone off" in reply
    assert app.listening_history()[-1].endswith(f"Stopped listening: you said '{words}'")


@pytest.mark.parametrize("words", ["why did you stop listening?", "don't stop listening", "what's on my calendar",
                                   "turn on the microphone", "how do I turn the mic off on Zoom"])
def test_other_sentences_never_switch_it_off(app, words):
    s, asked = session(app)
    s.respond(words)
    assert app.listening is True and asked == [words]


def test_the_button_is_logged_and_the_last_five_are_kept(app):
    for i in range(4):
        app.set_listening(False)
        app.set_listening(True)
    history = app.listening_history()
    assert len(history) == 5 and history[-1].endswith("Listening on: button")
    assert any(h.endswith("Stopped listening: button") for h in history)


def test_a_restart_after_stop_listening_starts_listening(app, monkeypatch):
    app.set_listening(False)
    monkeypatch.setattr(app, "check_update", lambda *x, **k: None)
    monkeypatch.setattr(threading, "Thread", lambda *x, **k: type("T", (), {"start": lambda self: None})())
    app.start()
    assert app.listening is True
    assert app.listening_history()[-1].endswith("Listening on: start of ActOS")


def test_the_home_screen_shows_a_banner_when_the_microphone_is_off():
    from pathlib import Path
    html = (Path(actos_main.__file__).parent / "web" / "index.html").read_text()
    assert 'id="micoff"' in html and "Microphone off: tap to turn on" in html
    assert '$("micoff").onclick = () => api("/listening", {on: true})' in html


def test_the_report_lists_who_switched_listening(app):
    from actos import settings
    import inspect
    assert "Listening switched on or off (last 5)" in inspect.getsource(settings)
