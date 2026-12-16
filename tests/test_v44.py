"""Version 4.4: the backlog sorter worker. Fake brains only: no Ollama, no cloud."""
import json
import threading
from datetime import datetime

import pytest

from actos import backlog, core
from actos import tools as actos_tools
from actos.calendar_ics import Calendar
from actos.core import ActOS
from actos.mail import Mail
from actos.sources import DocumentWatcher
from actos.store import Store
from actos.workers import Workers
from engine.tools import CTX


def gate(sender="person", event=False, act=True, reason="person_waiting"):
    return {"sender": sender, "about_event": event, "must_act": act, "reason": reason, "evidence": ""}


ANSWERS = {"Invoice 42": gate("organisation", reason="pay"),
           "Weekly digest": gate("marketing", act=False, reason="none"),
           "Team call Friday": gate("person", event=True, reason="none"),
           "New sign-in": gate("automated_service", reason="security")}


class FakeLLM:
    def __init__(self):
        self.asked = []

    def json(self, system, user, schema, num_predict=1200):
        subject = user.split("Subject: ")[1].split("\n")[0]
        self.asked.append(subject)
        return ANSWERS[subject]


class Brain:
    lock = threading.Lock()
    llm = FakeLLM()


@pytest.fixture
def app(tmp_path, monkeypatch):
    store = Store(tmp_path / "t.db")
    Brain.llm = FakeLLM()
    a = ActOS(store, Calendar(""), Mail(), DocumentWatcher(store, ""), Brain())
    monkeypatch.setattr(actos_tools, "APP", a)
    CTX.untrusted, CTX.run_records, CTX.rag = "", [], None
    from engine import cloud
    monkeypatch.setattr(cloud, "configured", lambda: False)
    for i, (subject, title) in enumerate([("Invoice 42", "Pay invoice 42"), ("Weekly digest", "Read the weekly digest"),
                                          ("Team call Friday", "Prepare notes for the team call"),
                                          ("New sign-in", "Check the new sign-in")]):
        store.add_task(title, source="email", source_ref=f"<{i}>", context=f"From: x{i}@y.org\nSubject: {subject}\n\nbody")
    store.add_task("Attend the AGI roundtable", source="calendar", source_ref="event:1")
    store.add_task("Renew the passport", source="voice")
    return a


def test_the_sorter_proposes_and_moves_to_later_and_undo_brings_back(app):
    backlog._run["stop"] = False
    backlog.sort_all(app)
    assert sorted(app.brain.llm.asked) == ["Invoice 42", "New sign-in", "Team call Friday", "Weekly digest"]
    text = backlog.summary(app, 6)
    assert "4 of 6" in text and "2 events" in text and "1 newsletter or notice" in text and "1 security notice" in text
    assert "Nothing is deleted" in text
    msg = backlog.t_move_backlog_to_later("move")
    assert msg.startswith("Moved 4 tasks to Later")
    open_titles = {x["title"] for x in app.store.active()}
    assert open_titles == {"Pay invoice 42", "Renew the passport"}          # never offered any more
    sections = {x["title"]: x for x in app.task_sections(datetime.now())}
    assert len(sections) == 6                                               # still visible
    assert sections["Read the weekly digest"]["section"] == "later"
    assert sections["Read the weekly digest"]["back"] == "no action needed"
    assert backlog.t_move_backlog_to_later("undo") == "Brought 4 tasks back."
    assert len(app.store.active()) == 6


def test_already_sorted_emails_are_not_asked_again(app):
    backlog._run["stop"] = False
    backlog.sort_all(app)
    app.brain.llm.asked.clear()
    backlog.sort_all(app)
    assert app.brain.llm.asked == []


def test_the_sorter_waits_while_you_talk(app):
    backlog._run["stop"] = False
    waits = []
    app.brain.lock.acquire()

    def sleep(s):
        waits.append(s)
        app.brain.lock.release()     # you stopped talking
    backlog.sort_all(app, sleep=sleep)
    assert waits == [20.0] and len(app.brain.llm.asked) == 4


def test_a_failed_answer_keeps_the_task(app, monkeypatch):
    backlog._run["stop"] = False

    def broken(*a, **k):
        raise ValueError("bad JSON")
    monkeypatch.setattr(backlog, "gate_mail", broken)
    backlog.sort_all(app)
    move, _ = backlog.proposal(app)
    assert [app.store.get(i)["title"] for i in move] == ["Attend the AGI roundtable"]   # only the event title


def test_the_tool_runs_in_the_background_and_reports(app):
    said = []
    app.add_message = lambda who, text: said.append(text)
    reply = backlog.t_sort_email_backlog()
    assert "the brain on this laptop" in reply and "4 groups" in reply
    backlog._run["thread"] and backlog._run["thread"].join(5)
    assert said and said[0].startswith("I moved 4 of your 6 open tasks to Later")   # 5.0: it acts by itself
    assert len(app.store.active()) == 2
    assert backlog.t_sort_email_backlog("status") == "The backlog sorter isn't running."


def test_falcon_emails_stay_local_even_with_the_cloud(app, monkeypatch):
    from engine import cloud
    sent = []

    class Cloud:
        def _chat(self, messages, tools=None):
            sent.append(messages[1]["content"])
            return {"content": json.dumps(gate("organisation", reason="pay"))}
    monkeypatch.setattr(cloud, "configured", lambda: True)
    monkeypatch.setattr(backlog, "_cloud", lambda a: Cloud())
    app.store.add_task("Reply about the Falcon panel", source="email", source_ref="<h>",
                       context="From: p@q.org\nSubject: Team call Friday\n\nHariTerra channel geometry")
    backlog._run["stop"] = False
    backlog.sort_all(app)
    assert sent and not any("Falcon" in s for s in sent)
    assert not CTX.confidential


def test_asking_for_it_makes_a_one_off_worker(app):
    spec = Workers(app).design("sort my email backlog with the cloud brain")
    assert spec["name"] == "Backlog sorter" and spec["tools"] == ["sort_email_backlog"] and spec["every_minutes"] == 0
