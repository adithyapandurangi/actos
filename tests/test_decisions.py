"""ACTOS-SPEC.md section 3: one test per owner decision, named test_dNN_... A commit that breaks one is refused.
Started in 7.2 with the decisions changed or added that day; the others follow when TASKS.md asks for them."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))


def test_d2_memory_never_blocks_only_the_request_or_a_confidential_folder_does(monkeypatch):
    from engine import cloud
    from engine import tools as T
    from engine.tools import CTX
    CTX.confidential = False
    h = cloud.HybridBrain.__new__(cloud.HybridBrain)
    CTX.rag = type("R", (), {"search": lambda s, q, k=6, kinds=None: [("Falcon notes", {"source": "/x/Falcon/a.pdf"}, 0.9)]})()
    try:
        assert h.confidential("plan my week") is False
        assert h.confidential("check the Falcon panel")
    finally:
        CTX.rag = None
        CTX.confidential = False
    assert T.leave_out_confidential("a\nFalcon b\nc") == "a\n(left out: confidential)\nc"
    assert "Falcon" not in (ROOT / "app" / "actos" / "software.py").read_text().split("EXTRA_ACT_RULES")[-1]


def test_d20_listening_goes_on_until_20_seconds_of_silence(monkeypatch):
    from engine import config
    assert config.LISTEN_AT_LEAST >= 20 and config.CFG["follow_up_seconds"] >= 20
    # an old, shorter setting (ACT_FOLLOW_UP=6 was on the laptop) can't bring it under 20 s
    assert 'max(LISTEN_AT_LEAST, float(_env("FOLLOW_UP"' in (ROOT / "app" / "engine" / "config.py").read_text()
    main = (ROOT / "app" / "actos_main.py").read_text()
    assert 'wait = 9 if app.pending else CFG["follow_up_seconds"]' in main


def test_d20_wake_phrase_default_is_hey_nova():
    src = (ROOT / "app" / "engine" / "config.py").read_text()
    assert '_env("WAKE_PHRASE", "hey nova")' in src


def test_d21_a_task_stays_where_the_owner_dragged_it(tmp_path):
    from datetime import datetime, timedelta
    from actos import backlog
    from actos.core import ActOS
    from actos.calendar_ics import Calendar
    from actos.mail import Mail
    from actos.sources import DocumentWatcher
    from actos.store import Store
    store = Store(tmp_path / "t.db")
    a = ActOS(store, Calendar(""), Mail(), DocumentWatcher(store, ""), type("Brain", (), {"cloud": None})())
    now = datetime.now()
    soon = store.add_task("Pay the electricity bill", source="email", source_ref="m1", who="user",
                          deadline=(now + timedelta(days=1)).isoformat(timespec="seconds"))[0]
    some_day = store.add_task("Sort the photos", source="voice", who="user", importance=2)[0]
    where = lambda: {x["id"]: (x["section"], x["group"], x["area"]) for x in a.task_sections(datetime.now())}
    first = where()
    assert first[soon][0] == "urgent" and first[some_day][0] == "later"
    assert a.move_tasks([soon], "later")[0] and a.move_tasks([some_day], "urgent", area="work")[0]
    assert where()[soon][:2] == ("later", "putoff") and where()[some_day] == ("urgent", "", "work")
    assert [t["id"] for _, t, _ in a.ranked(datetime.now())] == [some_day]           # suggestions follow
    a.undo_move()                                                                  # only the last move goes back
    assert where()[some_day] == first[some_day] and where()[soon][0] == "later"
    # ActOS's own sorter leaves a placed task alone
    a.move_tasks([soon], "urgent")
    assert backlog.proposal(a, {"m1": {"verdict": "skip", "why": "notice"}})[0] == []
    # "later, tomorrow" puts it off until then; dragging it to Urgent brings it back at once
    store.update(soon, status="snoozed", snooze_until=(now + timedelta(days=1)).isoformat(timespec="seconds"))
    assert where()[soon][:2] == ("later", "putoff")
    a.move_tasks([soon], "urgent")
    assert where()[soon][0] == "urgent" and store.get(soon)["status"] == "open"
    a.move_tasks([soon], "later", "nodate")
    assert where()[soon][:2] == ("later", "nodate")
    # undo never brings back a task that was finished in between
    store.update(soon, status="done")
    a.undo_move()
    assert store.get(soon)["status"] == "done"
    for bad in (("elsewhere", "", ""), ("urgent", "past", ""), ("later", "nope", ""), ("", "", "home"), ("", "", "")):
        assert not a.move_tasks([some_day], *bad)[0]
