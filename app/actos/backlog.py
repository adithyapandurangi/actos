"""4.4: the backlog sorter. It puts the email tasks you already have through the 4.3 email door, in the
background: the cloud brain sorts when a key is set (Falcon emails stay on this laptop), else the brain on this
laptop. 5.0: it runs by itself once a day and moves what needs nothing from you to Later on its own, then says
what it moved. Nothing is deleted: moved tasks stay visible under Later, and "undo the backlog move" brings them back.
"""
import json
import threading
import time

from engine.tools import S, tool
from engine.ui import log

from .sources import door, gate_mail, is_event_task

PARKED = "9999-12-31T00:00:00"   # snoozed until this time: in Later, never offered, until you open it again
_run = {"thread": None, "done": 0, "total": 0, "stop": False}


def _app():
    from . import tools
    if tools.APP is None:
        raise RuntimeError("ActOS isn't running")
    return tools.APP


def _cloud(app):
    """The cloud brain when a key is set: you asked for it for this kind of sorting. Otherwise None."""
    from engine import cloud
    try:
        if not cloud.configured():
            return None
    except Exception:
        return None
    return getattr(app.brain, "cloud", None) or cloud.CloudBrain()


def email_groups(app):
    """Open email tasks grouped by the email they came from: {message id: [tasks]}."""
    groups = {}
    for task in app.store.all_open():
        if task["source"] == "email" and task.get("snooze_until") != PARKED:
            groups.setdefault(task["source_ref"], []).append(task)
    return groups


def sort_all(app, wait=20.0, sleep=time.sleep):
    """Ask the door about every email behind an open task. Waits while you talk to ActOS. Returns the verdicts."""
    verdicts = json.loads(app.store.get_state("backlog_verdicts", "{}") or "{}")
    groups = email_groups(app)
    todo = [ref for ref in groups if ref not in verdicts]
    _run.update(done=0, total=len(todo))
    cloud = _cloud(app)
    for ref in todo:
        if _run["stop"]:
            break
        context = groups[ref][0].get("context") or ""
        subject = next((line[9:] for line in context.splitlines()[:12] if line.startswith("Subject: ")), "")
        while True:
            try:
                got = app._llm_idle(lambda: gate_mail(app.llm, context, cloud))
            except Exception as e:
                log("ERROR", f"backlog sorter: {str(e)[:120]}")
                got = "error"
            if got is not None or _run["stop"]:
                break
            sleep(wait)   # you're talking to ActOS: the sorter waits
        if got is None:
            break
        if got == "error":
            verdicts[ref] = {"verdict": "task", "why": "unclear"}   # no answer: the task stays where it is
        else:
            g, where = got
            verdicts[ref] = {"verdict": door(g, subject), "why": "event" if g["about_event"] else g["reason"],
                             "sender": g["sender"], "where": where}
        _run["done"] += 1
        app.store.set_state("backlog_verdicts", json.dumps(verdicts))
    return verdicts


def proposal(app, verdicts=None):
    """The tasks the door would not have made: email tasks whose email needs nothing, and event tasks."""
    verdicts = verdicts if verdicts is not None else json.loads(app.store.get_state("backlog_verdicts", "{}") or "{}")
    move, why = [], {"event": 0, "notice": 0, "security": 0}
    placed = json.loads(app.store.get_state("task_places", "{}") or "{}")   # 7.4: you put it there yourself: it stays (D21)
    for task in app.store.all_open():
        if task.get("snooze_until") == PARKED or placed.get(str(task["id"]), {}).get("section"):
            continue
        v = verdicts.get(task["source_ref"]) if task["source"] == "email" else None
        if is_event_task(task["title"]) or (v and v.get("why") == "event" and v["verdict"] != "task"):
            move.append(task["id"]); why["event"] += 1
        elif v and v["verdict"] == "mention":
            move.append(task["id"]); why["security"] += 1
        elif v and v["verdict"] == "skip":
            move.append(task["id"]); why["notice"] += 1
    return move, why


def summary(app, total_tasks):
    move, why = proposal(app)
    if not move:
        return f"Backlog check done: all {total_tasks} open tasks look like real ones. Nothing to move."
    names = {"event": ("event", "events"), "notice": ("newsletter or notice", "newsletters or notices"),
             "security": ("security notice", "security notices")}
    parts = ", ".join(f"{n} {names[k][n != 1]}" for k, n in why.items() if n)
    return (f"Backlog check done: {len(move)} of {total_tasks} open tasks need nothing from you ({parts}). "
            "Say “move them to Later” to move them. Nothing is deleted, and “undo the backlog move” brings them back.")


def move_to_later(app):
    """Moves every task the door would not have made to Later. Returns (ids, reasons)."""
    move, why = proposal(app)
    for tid in move:
        app.store.update(tid, status="snoozed", snooze_until=PARKED)
    if move:
        done = json.loads(app.store.get_state("backlog_moved", "[]") or "[]")
        app.store.set_state("backlog_moved", json.dumps(done + move))
        log("TASK", f"Backlog: moved {len(move)} tasks to Later")
    return move, why


def moved_text(move, why, total):
    names = {"event": ("event", "events"), "notice": ("newsletter or notice", "newsletters or notices"),
             "security": ("security notice", "security notices")}
    parts = ", ".join(f"{n} {names[k][n != 1]}" for k, n in why.items() if n)
    return (f"I moved {len(move)} of your {total} open tasks to Later: they need nothing from you ({parts}). "
            "They're under Later, marked “no action needed”. Say “undo the backlog move” to bring them back.")


def _work(app):
    try:
        total = len(app.store.all_open())
        sort_all(app)
        if _run["stop"]:
            app.add_message("actos", f"Backlog sorter stopped after {_run['done']} of {_run['total']} emails.")
            return
        move, why = move_to_later(app)   # 5.0: it acts by itself, and says what it did
        if move:
            app.add_message("actos", moved_text(move, why, total))
        app.store.set_state("backlog_auto_day", time.strftime("%Y-%m-%d"))
    except Exception as e:
        log("ERROR", f"backlog sorter: {e}")
        app.add_message("actos", f"The backlog sorter stopped: {str(e)[:120]}")
    finally:
        _run["thread"] = None


def auto_tick(app, now):
    """5.0: called by ActOS's background loop. Once a day, in the day (not in the quiet night), the sorter runs
    by itself. Emails it has already sorted are not asked again, so later runs are short."""
    from engine.config import quiet_night
    if _run["thread"] is not None or quiet_night(now):
        return False
    if app.store.get_state("backlog_auto_day", "") == now.strftime("%Y-%m-%d"):
        return False
    app.store.set_state("backlog_auto_day", now.strftime("%Y-%m-%d"))   # one try a day, even if it fails
    _run.update(stop=False, done=0, total=len(email_groups(app)))
    _run["thread"] = threading.Thread(target=_work, args=(app,), daemon=True, name="backlog-sorter")
    _run["thread"].start()
    log("TASK", "Backlog sorter started by itself (once a day)")
    return True


@tool("sort_email_backlog", "Check the email tasks already on the list with the email door, in the background, "
      "then offer to move the ones that need nothing to Later. Also: stop it, or ask how far it is.",
      {"what": S("start (default), status or stop")})
def t_sort_email_backlog(what="start"):
    app = _app()
    what = (what or "start").lower()
    busy = _run["thread"] is not None
    if what.startswith("stat"):
        return f"Sorted {_run['done']} of {_run['total']} emails." if busy else "The backlog sorter isn't running."
    if what.startswith("stop"):
        _run["stop"] = True
        return "Stopping the backlog sorter." if busy else "The backlog sorter isn't running."
    if busy:
        return f"Already sorting: {_run['done']} of {_run['total']} emails done."
    n = len(email_groups(app))
    _run.update(stop=False, done=0, total=n)
    where = "the cloud brain (emails about your confidential projects stay on this laptop)" if _cloud(app) else "the brain on this laptop"
    _run["thread"] = threading.Thread(target=_work, args=(app,), daemon=True, name="backlog-sorter")
    _run["thread"].start()
    return (f"Sorting the emails behind your {n} groups of email tasks with {where}. What needs nothing from you "
            "goes to Later by itself; I'll tell you what moved.")


@tool("move_backlog_to_later", "After the backlog check: move the tasks that need nothing to Later, or undo that.",
      {"action": S("move (default) or undo")})
def t_move_backlog_to_later(action="move"):
    app = _app()
    if (action or "move").lower().startswith("undo"):
        ids = json.loads(app.store.get_state("backlog_moved", "[]") or "[]")
        for tid in ids:
            task = app.store.get(tid)
            if task and task.get("snooze_until") == PARKED:
                app.store.update(tid, status="open", snooze_until=None)
        app.store.set_state("backlog_moved", "[]")
        return f"Brought {len(ids)} task{'s' if len(ids) != 1 else ''} back." if ids else "There's nothing to undo."
    move, _ = proposal(app)
    if not move:
        return "Nothing to move. Say “sort my email backlog” first if you haven't."
    for tid in move:
        app.store.update(tid, status="snoozed", snooze_until=PARKED)
    done = json.loads(app.store.get_state("backlog_moved", "[]") or "[]")
    app.store.set_state("backlog_moved", json.dumps(done + move))
    log("TASK", f"Backlog: moved {len(move)} tasks to Later")
    return f"Moved {len(move)} tasks to Later. They're still there under Later, marked “no action needed”."
