"""Version 4.1: only important email becomes a task, Work and Personal, quiet nights, dark evenings."""
import threading
from datetime import datetime

import pytest

from actos import core
from actos import tools as actos_tools
from actos.calendar_ics import Calendar
from actos.core import ActOS
from actos.mail import Mail
from actos.sources import DocumentWatcher, area_of, keep_important, mail_kind
from actos.store import Store
from engine.config import evening, quiet_night
from engine.tools import CTX


class Brain:
    lock = threading.Lock()
    llm = object()


@pytest.fixture
def app(tmp_path, monkeypatch):
    store = Store(tmp_path / "t.db")
    a = ActOS(store, Calendar(""), Mail(), DocumentWatcher(store, ""), Brain())
    monkeypatch.setattr(actos_tools, "APP", a)
    CTX.untrusted, CTX.run_records, CTX.rag = "", [], None
    return a


def mail(subject, sender="Anna Weber <anna@example.com>", key=None):
    return {"key": key or subject, "bulk": False, "subject": subject, "from": sender, "to": "me", "date": "",
            "message_id": f"<{subject}>", "references": "", "body": "text", "reply_to": ""}


def task(title, importance=3, category="personal"):
    return {"title": title, "deadline": None, "effort_min": 15, "importance": importance, "consequence": "",
            "category": category, "kind": "general", "who": "user", "action": title}


# ------------------------------------------------------------------ which emails matter
@pytest.mark.parametrize("subject,sender,kind", [
    ("Accepted: Catchup @ Thu Dec 3, 2026 4:30pm", "Alex <a@gmail.com>", "info"),
    ("Declined: Weekly sync", "Matt <m@x.com>", "info"),
    ("Your receipt from Example Cloud Ltd #2425", "Anthropic <billing@cloud.example>", "info"),
    ("Your order has shipped", "Shop <shop@x.com>", "info"),
    ("Funds/Securities Balance", "Broker <noreply@broker.example>", "automated"),
    ("Action required: verify your account", "Bank <no-reply@bank.com>", "automated"),
    ("Re: Work Plan direction", "Matt Miller <matt@company.com>", "personal"),
    ("Tonight's AGI roundtable, 20:00 Berlin", "Eventbot <events@example.org>", "personal"),
])
def test_each_email_gets_a_kind(subject, sender, kind):
    assert mail_kind(mail(subject, sender)) == kind


def test_an_email_brings_at_most_two_tasks_and_a_machine_only_one():
    many = [task("Open the attachment", 2), task("Compare the balance", 3), task("Contact the broker", 4),
            task("File a complaint", 3)]
    assert [t["title"] for t in keep_important(many, "personal")] == ["Contact the broker", "Compare the balance"]
    assert [t["title"] for t in keep_important(many, "automated")] == ["Contact the broker"]
    assert keep_important([task("Read the newsletter", 1)], "personal") == []


def test_info_emails_never_become_tasks_and_the_rest_is_trimmed(app, monkeypatch):
    msgs = [mail("Accepted: Catchup @ Thu Dec 3"), mail("Funds/Securities Balance", "Broker <noreply@broker.example>"),
            mail("Re: Work Plan direction", "Matt <matt@company.com>")]
    app.mail.fetch_recent = lambda seen: msgs
    asked = []

    def fake_extract(llm, context, label, extra=""):
        asked.append(context.split("Subject: ")[1].split("\n")[0])
        assert "at most two tasks" in extra
        if "Balance" in context:
            return [task("Open the balance attachment", 3), task("Contact the broker about the balance", 4),
                    task("File a complaint with the exchange", 3)]
        return [task("Reply to Matt about the work plan", 4, "work")]
    monkeypatch.setattr(core, "extract_tasks", fake_extract)
    assert app.collect_mail() == 2
    assert asked == ["Funds/Securities Balance", "Re: Work Plan direction"]     # the reply to an invitation: no brain
    titles = sorted(t["title"] for t in app.store.all_open())
    assert titles == ["Contact the broker about the balance", "Reply to Matt about the work plan"]


# ------------------------------------------------------------------ work and personal
def test_tasks_are_work_or_personal(app, monkeypatch):
    assert area_of({"title": "Reply to Matt", "category": "work"}) == "work"
    assert area_of({"title": "Pay the HDFC credit card bill", "category": "bills"}) == "personal"
    monkeypatch.setenv("ACT_WORK_WORDS", "Falcon, Globex")
    assert area_of({"title": "Complete and submit the Falcon application", "category": "admin"}) == "work"
    app.store.add_task("Reply to Matt about the work plan", category="work", importance=4)
    app.store.add_task("Pay the HDFC credit card bill", category="bills", importance=4)
    sections = app.task_sections(datetime(2026, 12, 4, 10, 0))
    assert {t["title"]: t["area"] for t in sections} == {"Reply to Matt about the work plan": "work",
                                                          "Pay the HDFC credit card bill": "personal"}
    assert all("score" in t for t in sections)


# ------------------------------------------------------------------ quiet nights
@pytest.mark.parametrize("hour,minute,quiet", [(21, 59, False), (22, 0, True), (23, 30, True), (2, 0, True),
                                                (6, 59, True), (7, 0, False), (12, 0, False)])
def test_the_night_is_quiet_from_ten_to_seven(hour, minute, quiet):
    assert quiet_night(datetime(2026, 12, 4, hour, minute)) is quiet


def test_quiet_hours_can_be_changed(monkeypatch):
    monkeypatch.setenv("ACT_QUIET_FROM", "23:00")
    monkeypatch.setenv("ACT_QUIET_UNTIL", "06:30")
    assert not quiet_night(datetime(2026, 12, 4, 22, 30)) and quiet_night(datetime(2026, 12, 4, 6, 0))


def test_no_reminder_or_question_at_night(app):
    start = datetime(2026, 12, 4, 23, 10)
    app.calendar.events = [{"uid": "x", "title": "Late call", "start": start, "end": start.replace(minute=50),
                            "all_day": False, "location": ""}]
    app.store.add_task("Pay the HDFC credit card bill", importance=5, deadline="2026-12-01T23:59")
    app.last_interaction = datetime(2026, 12, 4, 20, 0)
    app.tick(datetime(2026, 12, 4, 23, 0))
    assert app.items.empty() and app.pending is None


def test_the_reminder_still_comes_in_the_evening(app):
    start = datetime(2026, 12, 4, 21, 40)
    app.calendar.events = [{"uid": "x", "title": "Roundtable", "start": start, "end": start.replace(minute=59),
                            "all_day": False, "location": ""}]
    app.tick(datetime(2026, 12, 4, 21, 30))
    assert "Roundtable" in app.items.get_nowait()["text"]


# ------------------------------------------------------------------ dark evenings
def test_the_look_follows_the_time_of_day(app):
    assert evening(datetime(2026, 12, 4, 19, 0)) and evening(datetime(2026, 12, 4, 6, 0))
    assert not evening(datetime(2026, 12, 4, 7, 0)) and not evening(datetime(2026, 12, 4, 18, 59))
    assert app.theme(datetime(2026, 12, 4, 9, 0)) == "light" and app.theme(datetime(2026, 12, 4, 20, 0)) == "dark"
    app.store.set_state("theme", "light")                  # the old fixed choice no longer blocks the evening look
    assert app.theme(datetime(2026, 12, 4, 20, 0)) == "dark"
    app.store.set_state("theme_mode", "light")
    assert app.theme(datetime(2026, 12, 4, 20, 0)) == "light"
    state = app.panel_state()
    assert state["theme_mode"] == "light" and "night" in state
