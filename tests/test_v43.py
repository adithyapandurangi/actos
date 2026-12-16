"""Version 4.3: the email door (only email you must act on becomes a task), events never tasks, no repeated tasks,
optional cloud sorting. No real Ollama and no real cloud: the brains here are fakes."""
import json
import threading
from pathlib import Path

import pytest

from actos import core, settings
from actos import sources as S
from actos import tools as actos_tools
from actos.calendar_ics import Calendar
from actos.core import ActOS
from actos.mail import Mail
from actos.sources import DocumentWatcher
from actos.store import Store
from engine.tools import CTX


def gate(sender="person", event=False, act=True, reason="person_waiting"):
    return {"sender": sender, "about_event": event, "must_act": act, "reason": reason, "evidence": ""}


class FakeLLM:
    def __init__(self, answers):
        self.answers = answers      # subject -> gate answer
        self.asked = []

    def json(self, system, user, schema, num_predict=1200):
        subject = user.split("Subject: ")[1].split("\n")[0] if "Subject: " in user else user
        self.asked.append(subject)
        return self.answers.get(subject, gate(act=False, reason="none"))


class Brain:
    lock = threading.Lock()

    def __init__(self, llm):
        self.llm = llm


def mail(subject, sender="Anna Weber <anna@example.com>"):
    return {"key": subject, "bulk": False, "subject": subject, "from": sender, "to": "me", "date": "",
            "message_id": f"<{subject}>", "references": "", "body": "text", "reply_to": ""}


def task(title, importance=4, deadline=None):
    return {"title": title, "deadline": deadline, "effort_min": 15, "importance": importance, "consequence": "",
            "category": "personal", "kind": "general", "who": "user", "action": title}


@pytest.fixture
def app(tmp_path, monkeypatch):
    def make(answers):
        store = Store(tmp_path / "t.db")
        a = ActOS(store, Calendar(""), Mail(), DocumentWatcher(store, ""), Brain(FakeLLM(answers)))
        monkeypatch.setattr(actos_tools, "APP", a)
        CTX.untrusted, CTX.run_records, CTX.rag = "", [], None
        return a
    return make


# ------------------------------------------------------------------ the door's rules
@pytest.mark.parametrize("subject,g,verdict", [
    ("Your statement is ready", gate("automated_service", act=False, reason="none"), "task"),     # a bill always
    ("Rechnung 2026-11", gate("organisation", act=False, reason="none"), "task"),
    ("Big invoice sale!", gate("marketing", act=False, reason="none"), "skip"),                 # unless it's an advert
    ("Your verification code is 482913", gate("automated_service", reason="security"), "skip"),
    ("New sign-in from Chrome on Windows", gate("automated_service", reason="security"), "mention"),
    ("Webinar: AI in 2027", gate("marketing", event=True, reason="none"), "skip"),
    ("Weekly digest", gate("automated_service", act=False, reason="none"), "skip"),
    ("Can you send me the draft?", gate("person"), "task"),
    ("Question about your application", gate("organisation"), "task"),
    ("Eventbot introduced you to Sam", gate("automated_service"), "skip"),                       # a bot, not a person
    ("Interview booked for Monday", gate("organisation", event=True), "skip"),                  # in the calendar
    ("Team lunch on Friday", gate("person", event=True, reason="sign"), "skip"),
    ("Your payment failed", gate("automated_service", reason="pay"), "task"),
    ("Storage almost full", gate("automated_service", reason="official_deadline"), "task"),
    ("Please sign the contract", gate("organisation", reason="sign"), "task"),
])
def test_the_door_lets_in_only_what_needs_the_user(subject, g, verdict):
    assert S.door(g, subject) == verdict


@pytest.mark.parametrize("title,event", [
    ("Attend the AGI roundtable", True), ("Join the weekly sync call", True), ("Add the workshop to your calendar", True),
    ("Register for the webinar", True), ("Pay the Stadtwerke bill", False), ("Reply to Anna about the draft", False),
    ("Prepare the slides for the review", False),
])
def test_events_are_never_tasks(title, event):
    assert S.is_event_task(title) == event


# ------------------------------------------------------------------ local or cloud sorting
class FakeCloud:
    def __init__(self, reply=None, fail=False):
        self.reply, self.fail, self.sent = reply, fail, []

    def _chat(self, messages, tools=None):
        self.sent.append(messages)
        if self.fail:
            raise RuntimeError("all cloud brains have reached their limit")
        return {"content": self.reply}


def test_cloud_sorting_is_used_when_on():
    cloud = FakeCloud("```json\n" + json.dumps(gate("organisation", reason="pay")) + "\n```")
    g, where = S.gate_mail(FakeLLM({}), "Subject: Invoice 42\n\nPlease pay", cloud)
    assert where == "cloud" and g["reason"] == "pay"


def test_falcon_mail_never_goes_to_the_cloud():
    cloud = FakeCloud(json.dumps(gate()))
    llm = FakeLLM({"Falcon pilot data": gate()})
    g, where = S.gate_mail(llm, "Subject: Falcon pilot data\n\nsensor values", cloud)
    assert where == "local" and cloud.sent == [] and not CTX.confidential


@pytest.mark.parametrize("cloud", [FakeCloud(fail=True), FakeCloud("I can't help with that"),
                                   FakeCloud(json.dumps({"sender": "alien"}))])
def test_a_failing_cloud_falls_back_to_this_laptop(cloud):
    llm = FakeLLM({"Invoice 42": gate("organisation", reason="pay")})
    g, where = S.gate_mail(llm, "Subject: Invoice 42\n\nPlease pay", cloud)
    assert where == "local" and g["reason"] == "pay"


def test_the_cloud_setting_is_off_by_default_and_needs_a_key(app, monkeypatch):
    a = app({})
    assert a._sort_cloud() is None and settings.public(a)["mail_sort_cloud"] is False
    from engine import cloud
    monkeypatch.setattr(cloud, "configured", lambda: False)
    ok, msg = settings.set_mail_sort(a, True)
    assert ok and "No cloud key" in msg and a._sort_cloud() is None
    monkeypatch.setattr(cloud, "configured", lambda: True)
    assert a._sort_cloud() is not None and settings.public(a)["mail_sort_cloud"] is True
    settings.set_mail_sort(a, False)
    assert a._sort_cloud() is None


# ------------------------------------------------------------------ the mail loop
def test_only_emails_through_the_door_become_tasks_and_the_rest_is_said_once(app, monkeypatch):
    a = app({"Invoice 42": gate("organisation", reason="pay"),
             "Weekly digest": gate("marketing", act=False, reason="none"),
             "New sign-in from Windows": gate("automated_service", reason="security"),
             "Roundtable tonight": gate("person", event=True, reason="none")})
    news = dict(mail("Black Friday deals"), bulk=True)
    a.mail.fetch_recent = lambda seen: [mail(s) for s in ("Invoice 42", "Weekly digest", "New sign-in from Windows",
                                                          "Roundtable tonight") if not seen(s)] + ([news] if not seen(news["key"]) else [])
    extracted = []

    def fake_extract(llm, context, label, extra=""):
        extracted.append(context.split("Subject: ")[1].split("\n")[0])
        return [task("Pay invoice 42"), task("Attend the invoice review meeting")]
    monkeypatch.setattr(core, "extract_tasks", fake_extract)
    assert a.collect_mail() == 1
    assert extracted == ["Invoice 42"]                     # the brain wrote tasks only for the bill
    assert [x["title"] for x in a.store.all_open()] == ["Pay invoice 42"]   # and the event task was dropped
    line = a.quiet_mail_line()
    assert "3 emails needed nothing from you (1 newsletter or adverts)" in line
    assert "Security notice: New sign-in from Windows" in line
    assert a.quiet_mail_line() == ""                       # said once
    assert a.collect_mail() == 0 and len(a.brain.llm.asked) == 3    # nothing is read twice


def test_a_door_failure_makes_no_task_and_no_guess(app, monkeypatch):
    a = app({})

    def broken(*args, **kw):
        raise ValueError("bad JSON")
    monkeypatch.setattr(core, "gate_mail", broken)
    a.mail.fetch_recent = lambda seen: [mail("Hello")] if not seen("Hello") else []
    monkeypatch.setattr(core, "extract_tasks", lambda *x, **k: pytest.fail("no tasks without the door"))
    assert a.collect_mail() == 0 and a.store.all_open() == []


def test_the_briefing_tells_about_quiet_mail(app, monkeypatch):
    a = app({})
    a.note_quiet_mail(mail("Digest"), gate("marketing"), "skip")
    said = []
    monkeypatch.setattr(a, "deliver", lambda item: said.append(item["text"]))
    from datetime import datetime
    a.briefing(datetime(2026, 12, 15, 8, 0))
    assert "1 email needed nothing from you" in said[0]


# ------------------------------------------------------------------ no repeated tasks
def ctx(subject, sender="Anna Weber <anna@uni.example>"):
    return f"From: {sender}\nTo: me\nSubject: {subject}\nDate: x\n\nbody"


def test_a_reminder_in_the_same_thread_merges_and_keeps_the_earlier_deadline(tmp_path):
    s = Store(tmp_path / "d.db")
    tid, _ = s.add_task("Send the signed rental contract", source="email", source_ref="<1>",
                        context=ctx("Rental contract"), deadline="2026-12-20T23:59")
    same, created = s.add_task("Send back the rental contract signed", source="email", source_ref="<2>",
                               context=ctx("Re: AW: Rental contract"), deadline="2026-12-18T23:59")
    assert not created and same == tid and s.get(tid)["deadline"] == "2026-12-18T23:59"
    s.add_task("Send rental contract", source="email", source_ref="<3>", context=ctx("Fwd: Rental contract"),
               deadline="2026-12-30T23:59")
    assert s.get(tid)["deadline"] == "2026-12-18T23:59" and len(s.all_open()) == 1


def test_the_same_sender_asking_for_something_else_is_a_new_task(tmp_path):
    s = Store(tmp_path / "d.db")
    s.add_task("Submit the thesis form", source="email", source_ref="<1>", context=ctx("Thesis"))
    _, created = s.add_task("Submit the travel form", source="email", source_ref="<2>", context=ctx("Travel"))
    assert created


def test_the_users_own_name_never_makes_tasks_the_same(tmp_path):
    s = Store(tmp_path / "d.db")
    s.own_words = frozenset({"sam"})
    s.add_task("Reply to Sam about Sam's visa", source="email", source_ref="<1>", context=ctx("Visa", "a@x.org"))
    _, created = s.add_task("Send Sam's grades to Sam", source="email", source_ref="<2>", context=ctx("Grades", "b@y.org"))
    assert created


def test_the_same_task_from_another_place_is_not_added_again(tmp_path):
    s = Store(tmp_path / "d.db")
    tid, _ = s.add_task("Pay the Stadtwerke electricity bill", source="document", source_ref="letter.pdf")
    same, created = s.add_task("Pay Stadtwerke electricity bill", source="email", source_ref="<9>",
                               context=ctx("Ihre Rechnung", "Stadtwerke <rechnung@stadtwerke.de>"))
    assert not created and same == tid


def test_next_months_bill_still_comes_in(tmp_path):
    s = Store(tmp_path / "d.db")
    tid, _ = s.add_task("Pay the Stadtwerke electricity bill", source="email", source_ref="<nov>",
                        context=ctx("Rechnung November", "Stadtwerke <rechnung@stadtwerke.de>"))
    s.update(tid, status="done")
    s.db.execute("update tasks set updated='2026-11-10T10:00:00' where id=?", (tid,))
    _, created = s.add_task("Pay the Stadtwerke electricity bill", source="email", source_ref="<dec>",
                            context=ctx("Rechnung Dezember", "Stadtwerke <rechnung@stadtwerke.de>"))
    assert created


# ------------------------------------------------------------------ the setting in the window
def test_the_email_settings_show_the_cloud_sorting_switch():
    html = (Path(__file__).resolve().parents[1] / "app" / "web" / "index.html").read_text()
    assert 'id="ecloud"' in html and '"/settings/mail_sort"' in html
    assert "Emails about your confidential projects (ACT_CONFIDENTIAL_WORDS) never leave this laptop" in html
    api = (Path(__file__).resolve().parents[1] / "app" / "actos" / "panel_api.py").read_text()
    assert '"/settings/mail_sort"' in api
