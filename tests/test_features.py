"""Every built-in feature, one test each (rule 8: a working feature must never disappear without the owner asking).

Read this file before a change. Stubs only: no real mailbox, calendar, network, brain or microphone.
"""
import threading
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from actos import core
from actos import tools as actos_tools
from actos.calendar_ics import Calendar
from actos.core import ActOS
from actos.mail import Mail
from actos.sources import DocumentWatcher
from actos.store import Store
from engine.tools import CTX

ROOT = Path(__file__).resolve().parents[1]


class FakeLLM:
    def json(self, system, user, schema, num_predict=1200):   # the email door: a person is waiting
        return {"sender": "person", "about_event": False, "must_act": True, "reason": "person_waiting", "evidence": ""}

    def chat(self, messages, **k):
        return {"content": "{}"}


class Brain:
    lock = threading.RLock()

    def __init__(self):
        self.llm = FakeLLM()

    def act(self, text):
        return "Checked: nothing new."


class FakeMail(Mail):
    def __init__(self, messages):
        super().__init__()
        self.messages, self.fetches = messages, 0

    @property
    def enabled(self):
        return True

    def addresses(self):
        return ["me@example.com"]

    def fetch_recent(self, seen):
        self.fetches += 1
        return [m for m in self.messages if not seen(m["key"])]


class FakeCalendar(Calendar):
    def __init__(self):
        super().__init__("")
        self.refreshes = 0

    @property
    def enabled(self):
        return True

    def refresh(self, now=None, days=14):
        self.refreshes += 1
        self.events = []
        return []


def email(subject):
    return {"key": subject, "bulk": False, "subject": subject, "from": "Anna Weber <anna@example.com>", "to": "me",
            "date": "", "message_id": f"<{subject}>", "references": "", "body": "Could you send me the report by Friday?",
            "reply_to": ""}


@pytest.fixture
def app(tmp_path, monkeypatch):
    def make(messages=(), calendar=None):
        store = Store(tmp_path / "t.db")
        a = ActOS(store, calendar or Calendar(""), FakeMail(list(messages)), DocumentWatcher(store, ""), Brain())
        a.deliver = lambda x: None
        monkeypatch.setattr(actos_tools, "APP", a)
        monkeypatch.setattr(a, "check_update", lambda *x, **k: None)
        monkeypatch.setattr(a, "check_disk", lambda now: None)
        CTX.untrusted, CTX.run_records, CTX.rag, CTX.allowed_tools = "", [], None, None
        CTX.ask_user = lambda q: True
        return a
    return make


# ---------------------------------------------------------------- email
def test_email_is_checked_by_itself_every_10_minutes_without_a_worker(app, monkeypatch):
    monkeypatch.setattr(core, "extract_tasks", lambda *x, **k: [{
        "title": "Send Anna the report", "deadline": None, "effort_min": 20, "importance": 4, "consequence": "",
        "category": "work", "kind": "general", "who": "user", "action": "send the report"}])
    a = app([email("The report")])
    assert a.workers.all() == []
    start = datetime(2026, 12, 18, 9, 0)
    a.collect(start)
    assert a.mail.fetches == 1
    assert [t["title"] for t in a.store.all_open()] == ["Send Anna the report"]
    a.collect(start + timedelta(minutes=5))
    assert a.mail.fetches == 1                     # not again before 10 minutes
    a.collect(start + timedelta(minutes=10))
    assert a.mail.fetches == 2


# ---------------------------------------------------------------- calendar
def test_calendar_is_collected_every_15_minutes(app):
    cal = FakeCalendar()
    a = app(calendar=cal)
    start = datetime(2026, 12, 18, 9, 0)
    a.collect(start)
    a.collect(start + timedelta(minutes=10))
    assert cal.refreshes == 1
    a.collect(start + timedelta(minutes=15))
    assert cal.refreshes == 2


# ---------------------------------------------------------------- wake phrase
def test_the_wake_detector_is_created_at_start():
    main = (ROOT / "app" / "actos_main.py").read_text()
    assert "wake = make_wake()" in main
    from engine import audio
    assert callable(audio.make_wake)
    assert audio.WakePhrase and audio.WakeWord


# ---------------------------------------------------------------- task list
def test_tasks_can_be_added_finished_and_cleared(app):
    a = app()
    ids = [a.store.add_task(t, source="voice", who="user")[0] for t in ("Call the bank", "Buy milk", "Book the dentist")]
    assert len(a.store.all_open()) == 3
    assert a.tick_task(ids[0], "done")[0] is True
    assert a.tick_task(ids[1], "drop")[0] is True
    assert [t["title"] for t in a.store.all_open()] == ["Book the dentist"]
    assert a.tick_task(ids[1], "undo")[0] is True
    assert len(a.store.all_open()) == 2


# ---------------------------------------------------------------- workers
def test_a_one_off_worker_is_created_and_runs(app):
    a = app()
    reply = a.workers.create("check my email once now")
    assert "Started the worker" in reply
    assert a.run_workers(datetime.now()) is not None
    assert a.workers.all()[0]["status"] == "done"


# ---------------------------------------------------------------- updates
def test_a_newer_signed_zip_in_downloads_is_found(tmp_path, monkeypatch):
    import importlib.util
    from actos import updates
    spec = importlib.util.spec_from_file_location("signer", ROOT / "tools" / "sign-release.py")
    signer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(signer)
    key, pub = signer.keygen(tmp_path / "keys")
    monkeypatch.setenv("ACT_RELEASE_PUBKEY", str(pub))
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    zp = downloads / "actos-99.9.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("actos-os/VERSION", "999\n")
    signer.sign(zp, key)
    monkeypatch.setattr(updates, "search_folders", lambda: [downloads])
    monkeypatch.setattr(updates, "installed_version", lambda: 64)
    found = updates.find_update()
    assert found and found[1] == str(zp)


# ---------------------------------------------------------------- listening (6.5, task 1A)
def test_after_a_restart_actos_is_listening(app, monkeypatch):
    a = app()
    a.set_listening(False)
    assert a.listening is False
    restarted = ActOS(a.store, Calendar(""), a.mail, a.docs, a.brain)   # the same database, a new start
    monkeypatch.setattr(restarted, "check_update", lambda *x, **k: None)
    monkeypatch.setattr(threading, "Thread", lambda *x, **k: type("T", (), {"start": lambda self: None})())
    restarted.start()
    assert restarted.listening is True


# ---------------------------------------------------------------- clear several tasks (6.5, task 3)
def test_several_tasks_are_cleared_at_once_and_undo_brings_them_back(app):
    a = app()
    ids = [a.store.add_task(t, source="voice", who="user")[0] for t in ("Call the bank", "Buy milk", "Book the dentist")]
    assert a.clear_tasks(ids[:2])[0] is True
    assert [t["title"] for t in a.store.all_open()] == ["Book the dentist"]
    a.undo_clear()
    assert len(a.store.all_open()) == 3
