"""Version 5.5: calendar events never become tasks, not even "prepare for ..." tasks."""
import threading
from datetime import datetime, timedelta

import pytest

from actos.calendar_ics import Calendar
from actos.core import ActOS
from actos.mail import Mail
from actos.sources import DocumentWatcher
from actos.store import Store

NOW = datetime(2026, 12, 16, 8, 0)


class Brain:
    lock = threading.Lock()
    llm = object()


class FakeCalendar(Calendar):
    def __init__(self):
        super().__init__("")
        self.refreshed = 0
        self.events = [{"uid": "u1", "start": NOW + timedelta(hours=2), "end": NOW + timedelta(hours=3), "all_day": False,
                        "title": "Diabetologist", "location": "Praxis", "description": "bring the blood results"}]

    def refresh(self, now):
        self.refreshed += 1


@pytest.fixture
def app(tmp_path, monkeypatch):
    store = Store(tmp_path / "t.db")
    a = ActOS(store, FakeCalendar(), Mail(), DocumentWatcher(store, ""), Brain())
    import actos.core as core
    monkeypatch.setattr(core, "extract_tasks", lambda *a, **k: pytest.fail("the calendar must not be turned into tasks"))
    return a


def test_calendar_events_make_no_tasks_but_the_calendar_is_still_read(app):
    assert app.collect_calendar(NOW) == 0
    assert app.calendar.refreshed == 1
    assert app.store.all_open() == []


def test_old_calendar_tasks_are_closed_once_and_kept(app):
    cal_id, _ = app.store.add_task("Prepare for diabetologist appointment", source="calendar", kind="prep",
                                   deadline="2026-12-16T09:30")
    mail_id, _ = app.store.add_task("Pay the electricity bill", source="email")
    app.collect_calendar(NOW)
    assert app.store.get(cal_id)["status"] == "dismissed"          # still there, just closed
    assert app.store.get(mail_id)["status"] == "open"
    app.store.update(cal_id, status="open")                        # put back by hand: stays
    app.collect_calendar(NOW)
    assert app.store.get(cal_id)["status"] == "open"
