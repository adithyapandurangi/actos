"""Version 5.0: Urgent is this week; Later in groups that can be cleared at once; the backlog sorter acts by itself."""
import threading
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from actos import backlog
from actos import tools as actos_tools
from actos.calendar_ics import Calendar
from actos.core import ActOS
from actos.mail import Mail
from actos.sources import DocumentWatcher
from actos.store import Store
from engine.tools import CTX

NOW = datetime(2026, 12, 16, 10, 0)
iso = lambda d: d.isoformat(timespec="seconds")   # noqa: E731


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


def add(app, title, due=None, importance=3, created=None, **kw):
    tid, _ = app.store.add_task(title, deadline=iso(due) if due else None, importance=importance, effort_min=10, **kw)
    if created:
        app.store.db.execute("update tasks set created=? where id=?", (iso(created), tid))
    return tid


def sections(app):
    return {x["title"]: x for x in app.task_sections(NOW)}


def test_urgent_is_this_week_and_recently_overdue(app):
    add(app, "Pay the rent", NOW + timedelta(days=2))
    add(app, "Send the thesis chapter", NOW + timedelta(days=6, hours=20))
    add(app, "Renew the passport", NOW + timedelta(days=20))
    add(app, "Reply about the flat viewing", NOW - timedelta(days=3))
    add(app, "File the old expense report", NOW - timedelta(days=30))
    add(app, "Attend the AGI roundtable", NOW - timedelta(days=2, hours=1))
    add(app, "Call the bank about the card", importance=5, created=NOW - timedelta(days=1))
    add(app, "Learn Rust someday", importance=5, created=NOW - timedelta(days=40))
    add(app, "Clean the cellar")
    s = sections(app)
    urgent = {t for t, x in s.items() if x["section"] == "urgent"}
    assert urgent == {"Pay the rent", "Send the thesis chapter", "Reply about the flat viewing",
                      "Call the bank about the card"}
    assert s["Attend the AGI roundtable"]["group"] == "events"    # 5.1: an event that is over is never urgent
    assert s["Renew the passport"]["group"] == "dated"
    assert s["File the old expense report"]["group"] == "past"
    assert s["Learn Rust someday"]["group"] == "nodate" and s["Clean the cellar"]["group"] == "nodate"


def test_events_that_are_over_and_parked_tasks_get_their_own_groups(app):
    add(app, "Join the weekly sync call", NOW - timedelta(days=9))
    parked = add(app, "Read the newsletter")
    app.store.update(parked, status="snoozed", snooze_until=backlog.PARKED)
    off = add(app, "Book the dentist")
    app.store.update(off, status="snoozed", snooze_until=iso(NOW + timedelta(days=3)))
    s = sections(app)
    assert s["Join the weekly sync call"]["group"] == "events"
    assert s["Read the newsletter"]["group"] == "noaction" and s["Read the newsletter"]["back"] == "no action needed"
    assert s["Book the dentist"]["group"] == "putoff"


def test_a_whole_group_is_cleared_and_undo_brings_it_back(app):
    for i, title in enumerate(["File the old expense report", "Return the library book", "Answer the old survey"]):
        add(app, title, NOW - timedelta(days=20 + i))
    keep = add(app, "Pay the rent", NOW + timedelta(days=1))
    parked = add(app, "Read the newsletter")
    app.store.update(parked, status="snoozed", snooze_until=backlog.PARKED)
    ok, msg, ids = app.clear_group("past", NOW)
    assert ok and msg == "Cleared “Past due”: 3 tasks." and len(ids) == 3
    assert [x["title"] for x in app.store.all_open() if x["status"] == "open"] == ["Pay the rent"]
    app.clear_group("noaction", NOW)
    assert app.store.get(parked)["status"] == "dismissed"
    ok, msg = app.undo_clear()                              # the last clear comes back, as it was
    assert msg == "Brought 1 task back." and app.store.get(parked)["snooze_until"] == backlog.PARKED
    assert app.store.get(keep)["status"] == "open"
    assert app.clear_group("nonsense", NOW)[0] is False


def test_suggestions_come_from_urgent_first_and_never_from_old_past_due(app):
    add(app, "File the old expense report", NOW - timedelta(days=30), importance=5)
    add(app, "Clean the cellar")
    assert [r[1]["title"] for r in app.ranked(NOW)] == ["Clean the cellar"]
    add(app, "Pay the rent", NOW + timedelta(days=2))
    assert [r[1]["title"] for r in app.ranked(NOW)] == ["Pay the rent"]


def test_the_sorter_starts_by_itself_once_a_day_and_not_at_night(app, monkeypatch):
    started = []

    class T:
        def __init__(self, target, args, daemon, name):
            started.append(name)

        def start(self):
            backlog._run["thread"] = None   # finishes at once
    monkeypatch.setattr(backlog.threading, "Thread", T)
    backlog._run["thread"] = None
    monkeypatch.setenv("ACT_QUIET_FROM", "22:00")
    monkeypatch.setenv("ACT_QUIET_UNTIL", "07:00")
    assert backlog.auto_tick(app, datetime(2026, 12, 16, 23, 30)) is False     # quiet night
    assert backlog.auto_tick(app, datetime(2026, 12, 16, 9, 0)) is True
    assert backlog.auto_tick(app, datetime(2026, 12, 16, 15, 0)) is False      # once a day
    assert backlog.auto_tick(app, datetime(2026, 12, 17, 9, 0)) is True
    assert started == ["backlog-sorter", "backlog-sorter"]


def test_the_window_groups_later_and_asks_before_clearing():
    html = (Path(__file__).resolve().parents[1] / "app" / "web" / "index.html").read_text()
    assert '"/tasks/clear_group"' in html and '"/tasks/undo_clear"' in html and "Tap again to delete" in html
    for label in ("Past due", "Events over", "No action needed", "Put off", "Due later", "No deadline"):
        assert label in html


def test_preparing_for_an_event_that_is_over_is_not_urgent(app):
    add(app, "Prepare for interview with the fund", NOW - timedelta(days=2))
    add(app, "Rehearse the questions for the call", NOW - timedelta(hours=5))
    add(app, "Pack for the trip", NOW - timedelta(days=1), kind="prep")
    add(app, "Prepare the slides for Friday's talk", NOW + timedelta(days=2))
    add(app, "Reply about the flat viewing", NOW - timedelta(days=3))
    s = sections(app)
    for title in ("Prepare for interview with the fund", "Rehearse the questions for the call", "Pack for the trip"):
        assert s[title]["section"] == "later" and s[title]["group"] == "events", title
    assert s["Prepare the slides for Friday's talk"]["section"] == "urgent"    # still ahead
    assert s["Reply about the flat viewing"]["section"] == "urgent"           # a real task, recently overdue
