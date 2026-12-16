"""What you can ask ActOS to do with your tasks, by voice."""
import re
from datetime import datetime, timedelta

from engine import brain as engine_brain
from engine.config import CFG
from engine.tools import B, I, S, tool

from . import rank as R
from .core import t
from .sources import CATEGORIES, parse_deadline

APP = None  # the running ActOS core, set at startup

WEEKDAYS = {name: i for i, name in enumerate(["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"])}
WEEKDAYS.update({name: i for i, name in enumerate(["montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag"])})


MONTHS = {}
for _i, _names in enumerate([("jan", "january", "januar", "jänner"), ("feb", "february", "februar"),
                             ("mar", "march", "märz", "maerz", "mär"), ("apr", "april"), ("may", "mai"),
                             ("jun", "june", "juni"), ("jul", "july", "juli"), ("aug", "august"),
                             ("sep", "sept", "september"), ("oct", "october", "okt", "oktober"), ("nov", "november"),
                             ("dec", "december", "dez", "dezember")], start=1):
    MONTHS.update({n: _i for n in _names})
MONTH_RE = "|".join(sorted(map(re.escape, MONTHS), key=len, reverse=True))


def _last_day(year, month):
    return (datetime(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)).day


def _date(year, month, day, now):
    """A date this year, or next year if it has already passed. None if it doesn't exist."""
    try:
        d = datetime(year or now.year, month, day)
        if year is None and d.date() < now.date():
            d = datetime(now.year + 1, month, day)
        return d
    except ValueError:
        return None


def natural_deadline(text, now=None):
    """Understands 2026-11-20, 20.11., 20.11.2026, 'March 3', 'before March', 'tomorrow', 'friday 14:00',
    'friday 3pm', 'in 3 days', 'next week', 'end of the month', 'morgen', 'bis Freitag 15 Uhr'."""
    now = now or datetime.now()
    text = str(text or "").strip().lower()
    if not text:
        return None
    exact = parse_deadline(text)
    if exact:
        return exact
    day = None
    # dates first, and removed from the text, so "20.11." is never read as the time 20:11
    if m := re.search(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4}|\d{2})?", text):
        year = m.group(3) and int(m.group(3)) + (2000 if len(m.group(3)) == 2 else 0)
        day = _date(year or None, int(m.group(2)), int(m.group(1)), now)
        text = text.replace(m.group(0), " ")
    elif m := re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th|\.)?\s+(?:of\s+)?({MONTH_RE})\b\.?(?:\s+(\d{{4}}))?", text) or \
            re.search(rf"\b({MONTH_RE})\b\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(\d{{4}}))?", text):
        a, b = m.group(1), m.group(2)
        number, month = (a, b) if a.isdigit() else (b, a)
        day = _date(int(m.group(3)) if m.group(3) else None, MONTHS[month], int(number), now)
        text = text.replace(m.group(0), " ")
    elif (m := re.search(rf"\b(before|by|until|till|vor|bis|in|im|end of|ende)?\s*({MONTH_RE})\b", text)) and \
            (m.group(1) or m.group(2) != "may"):  # a bare "may" is usually the verb
        month = MONTHS[m.group(2)]
        year = now.year + (1 if month < now.month else 0)
        if m.group(1) in ("before", "by", "until", "till", "vor", "bis"):
            day = datetime(year, month, 1) - timedelta(days=1)  # "before March": by the end of February
        else:
            day = datetime(year, month, _last_day(year, month))
        text = text.replace(m.group(0), " ")
    tm = (re.search(r"\b(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m\.|p\.m\.|uhr)(?![a-z])", text)
          or re.search(r"\b(\d{1,2})[:.](\d{2})\b", text))
    hour, minute = 23, 59
    if tm:
        hour, minute = int(tm.group(1)), int(tm.group(2) or 0)
        suffix = tm.group(3) if tm.re.groups >= 3 else None
        if suffix and suffix.startswith("p") and hour < 12:
            hour += 12
        elif suffix and suffix.startswith("a") and hour == 12:
            hour = 0
        if hour > 23 or minute > 59:
            hour, minute = 23, 59
    if day is not None:
        pass
    elif re.search(r"\b(today|tonight|heute)\b", text):
        day = now
    elif re.search(r"\b(day after tomorrow|übermorgen)\b", text):
        day = now + timedelta(days=2)
    elif re.search(r"\b(tomorrow|morgen)\b", text):
        day = now + timedelta(days=1)
    elif m := re.search(r"in (\d+) (days?|tagen?)", text):
        day = now + timedelta(days=int(m.group(1)))
    elif m := re.search(r"in (\d+) (weeks?|wochen?)", text):
        day = now + timedelta(weeks=int(m.group(1)))
    elif re.search(r"next week|nächste woche|nächster woche", text):
        day = now + timedelta(days=7)
    elif re.search(r"end of (the )?month|monatsende|ende (des|dieses) monats", text):
        day = now.replace(day=_last_day(now.year, now.month))
    elif re.search(r"\b(this |the )?weekend\b|wochenende", text):
        day = now + timedelta(days=6 - now.weekday())  # by Sunday
    else:
        for name, idx in WEEKDAYS.items():
            if re.search(rf"\b{name}\b", text):
                ahead = (idx - now.weekday()) % 7 or 7
                day = now + timedelta(days=ahead)
                break
    if day is None:
        return None
    return day.replace(hour=hour, minute=minute, second=0, microsecond=0).isoformat(timespec="minutes")


def task_line(task, info, now):
    due = f", {('fällig' if CFG['language'] == 'de' else 'due')} {R.when_text(info['deadline'], now)}" if info["deadline"] else ""
    return f"#{task['id']} {task['title']}{due} ({R.duration_text(info['effort'])}, {task['who']})"


VAGUE = re.compile(r"^(it|that|this|this one|that one|the task|this task|that task|the last one|"
                   r"es|das|die|diese|diese aufgabe|die aufgabe)?$", re.I)


def find_task(match):
    """A task by number or words. "it", "that" or nothing means the task talked about last."""
    app = need_app()
    text = str(match or "").strip().strip(".!?")
    if VAGUE.match(text):
        last = app.last_task_id or (app.pending or {}).get("task_id")
        task = app.store.get(last) if last else None
        if not task:
            raise RuntimeError("I'm not sure which task you mean. Say its name or number.")
        return task
    task = app.store.find(text)
    if not task:
        raise RuntimeError(f"no task matches '{match}'. Open tasks: " +
                           "; ".join(f"#{t['id']} {t['title']}" for t in app.store.all_open()[:8]))
    return task


def need_app():
    if APP is None:
        raise RuntimeError("the task system isn't running")
    return APP


def _number(value, default):
    """The model sometimes writes "30 minutes" or "high" instead of a number."""
    m = re.search(r"\d+", str(value or ""))
    return int(m.group()) if m else default


@tool("add_task", "Add something the user needs to do to their task list.",
      {"title": S("short task, starting with a verb"), "deadline": S("YYYY-MM-DD or YYYY-MM-DD HH:MM, or the user's words like tomorrow, friday 3pm or before March"),
       "effort_minutes": I("how long it takes"), "importance": I("1 trivial to 5 serious consequences"),
       "who": S("actos if the assistant can do it alone, together if it can prepare it, user if only the user can"),
       "category": S(", ".join(CATEGORIES))}, ["title"])
def t_add_task(title, deadline="", effort_minutes=30, importance=3, who="user", category="personal"):
    app = need_app()
    due = natural_deadline(deadline)
    task_id, created = app.store.add_task(
        title, source="voice", deadline=due, effort_min=max(5, min(600, _number(effort_minutes, 30))),
        importance=max(1, min(5, _number(importance, 3))), who=who if who in ("actos", "together", "user") else "user",
        category=category if category in CATEGORIES else "personal", action=title, announced=0)
    if not created:
        return f"That's already on the list as task #{task_id}."
    return f"Added task #{task_id}: {title}" + (f", due {due.replace('T', ' ')}" if due else "")


@tool("list_tasks", "List the most important open tasks, in priority order.", {"count": I("how many, default 5")})
def t_list_tasks(count=5):
    app = need_app()
    now = datetime.now()
    ranked = app.ranked(now)
    if not ranked:
        return "No open tasks."
    return "\n".join(task_line(task, info, now) for s, task, info in ranked[:max(1, int(count or 5))])


@tool("whats_next", "Find the most important task to do right now and ask the user whether to start. Read the result out exactly.")
def t_whats_next():
    return need_app().offer_next()


@tool("explain_priority", "Explain why a task is ranked where it is. Empty match means the top task.", {"match": S("task number or words")})
def t_explain_priority(match=""):
    app = need_app()
    now = datetime.now()
    ranked = app.ranked(now)
    if not ranked:
        return "No open tasks."
    if match:
        task = app.store.find(match)
        if not task:
            raise RuntimeError(f"no task matches '{match}'")
        entry = next(((s, tk, i) for s, tk, i in ranked if tk["id"] == task["id"]), None)
        if not entry:
            return f"#{task['id']} is not active right now (status: {task['status']})."
    else:
        entry = ranked[0]
    position = [x[1]["id"] for x in ranked].index(entry[1]["id"]) + 1
    return f"#{entry[1]['id']} {entry[1]['title']} is number {position} of {len(ranked)}. " + R.explain(entry[1], entry[2], now)


@tool("complete_task", "Mark a task as done.", {"match": S("task number or words from it, or 'it' for the task just discussed")})
def t_complete_task(match=""):
    app = need_app()
    task = find_task(match)
    app.store.update(task["id"], status="done")
    app.store.log_decision(task, "done")
    app.store.set_state(f"followup:{task['id']}", "")
    if app.pending and app.pending.get("task_id") == task["id"]:
        app.pending = None
    return f"Done: #{task['id']} {task['title']}"


@tool("snooze_task", "Postpone a task until a later time.", {"match": S("task number or words"), "until": S("when to bring it up again, like tomorrow or friday 10:00")}, ["match"])
def t_snooze_task(match, until="tomorrow"):
    app = need_app()
    task = find_task(match)
    when = natural_deadline(until) or (datetime.now() + timedelta(hours=2)).isoformat(timespec="minutes")
    if when.endswith("23:59"):
        when = when[:-5] + "09:00"
    app.store.update(task["id"], status="snoozed", snooze_until=when, postponed=int(task["postponed"] or 0) + 1)
    return f"Postponed #{task['id']} until {when.replace('T', ' ')}"


@tool("dismiss_task", "Remove a task that is no longer needed. It never comes back.", {"match": S("task number or words, or 'it' for the task just discussed")})
def t_dismiss_task(match=""):
    app = need_app()
    task = find_task(match)
    app.store.update(task["id"], status="dismissed")
    app.store.log_decision(task, "dismiss")
    if app.pending and app.pending.get("task_id") == task["id"]:
        app.pending = None
    return f"Removed #{task['id']} {task['title']}. It won't come back."


@tool("reopen_task", "Put a finished or removed task back on the list.", {"match": S("task number or words")}, ["match"])
def t_reopen_task(match):
    app = need_app()
    task = find_task(match)
    app.store.update(task["id"], status="open")
    return f"Reopened #{task['id']} {task['title']}"


@tool("focus_mode", "Stop proactive questions for a while so the user can concentrate. 0 ends focus mode.", {"minutes": I("how long, default 60")})
def t_focus_mode(minutes=60):
    app = need_app()
    minutes = int(minutes if minutes is not None else 60)
    if minutes <= 0:
        app.focus_until = None
        return "Focus mode ended. I'll suggest tasks again."
    app.focus_until = datetime.now() + timedelta(minutes=minutes)
    return f"Focus mode until {app.focus_until:%H:%M}. I'll only interrupt for appointment reminders."


@tool("today_schedule", "List calendar appointments for a day.", {"day": S("today, tomorrow, a weekday or YYYY-MM-DD")})
def t_today_schedule(day="today"):
    app = need_app()
    if not app.calendar.enabled:
        return "No calendar is connected."
    target = natural_deadline(day or "today")
    target = datetime.fromisoformat(target) if target else datetime.now()
    events = app.calendar.on_day(target)
    if not events:
        return f"Nothing in the calendar on {target:%A %d %B}."
    return "\n".join(("all day" if e["all_day"] else f"{e['start']:%H:%M}-{e['end']:%H:%M}") + f" {e['title']}"
                     + (f" ({e['location']})" if e["location"] else "") for e in events)


@tool("check_now", "Check email and new documents right away instead of waiting.", {"what": S("email, documents or all")})
def t_check_now(what="all"):
    app = need_app()
    what = (what or "all").lower()
    if what in ("all", "email", "mail"):
        app.flags["mail"] = True
    if what in ("all", "documents", "docs", "files"):
        app.flags["docs"] = True
    app.nudge.set()
    return "Checking now. New tasks will appear on screen."


@tool("scan_old_documents", "Read existing letters and documents (not just new ones) to find tasks.", {"count": I("how many recent files, default 30")})
def t_scan_old_documents(count=30):
    app = need_app()
    n = app.docs.rescan_existing(int(count or 30))
    app.flags["docs"] = True
    app.nudge.set()
    return f"I'll read your {n} most recent documents in the background."


@tool("rate_priority", "When the user says a kind of task matters more or less to them.", {"category": S(", ".join(CATEGORIES)), "more": B("true if more important")}, ["category", "more"])
def t_rate_priority(category, more=True):
    app = need_app()
    if category not in CATEGORIES:
        raise RuntimeError(f"unknown category; use one of {', '.join(CATEGORIES)}")
    value = app.store.adjust_weight("cat:" + category, 1.2 if more else 0.8)
    return f"{category} tasks now weigh {value:.2f}"


# ---------- the "gather" step: what ActOS checks before deciding (cheap, local, shown in the activity feed)
CAL_WORDS = re.compile(r"\b(today|tomorrow|tonight|week|weekend|monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
                       r"free|busy|meeting|appointment|calendar|schedule|when|morning|afternoon|evening|heute|morgen|termin)\b", re.I)
TASK_WORDS = re.compile(r"\b(task|todo|to do|next|priority|important|deadline|due|overdue|remind|aufgabe|wichtig)\b", re.I)
MAIL_WORDS = re.compile(r"\b(email|e-mail|mail|inbox|reply|answer|wrote|sent|message|nachricht)\b", re.I)


def _calendar(text):
    if not APP or not APP.calendar.enabled:
        return ""
    now = datetime.now()
    lines = [f"{e['start']:%a %d %b %H:%M}-{e['end']:%H:%M} {e['title']}" + (f" ({e['location']})" if e.get("location") else "")
             for e in APP.calendar.events if e["end"] > now and e["start"] < now + timedelta(days=7)][:12]
    return "\n".join(lines) or "No appointments in the next 7 days."


def _tasks(text):
    if not APP:
        return ""
    now = datetime.now()
    return "\n".join(task_line(t, i, now) for s_, t, i in APP.ranked(now)[:6])


def _mail_tasks(text):
    if not APP:
        return ""
    mails = [t for t in APP.store.all_open() if t["source"] == "email"][:6]
    return "\n".join(f"#{t['id']} {t['title']}" for t in mails)


@tool("stop_listening", "Turn the microphone off until the user switches listening on again on the screen.")
def t_stop_listening():
    need_app().set_listening(False)
    return "Microphone off. Tap Start listening on the screen when you want me to listen again."


UPLOAD_WORDS = re.compile(r"\b(upload|uploaded|file|attached|attachment|document|this letter|the letter|photo|picture|"
                          r"recording|pdf|datei|dokument|brief)\b", re.I)


def _last_upload(text):
    up = getattr(APP, "last_upload", None) if APP else None
    if not up or not up.get("text"):
        return ""
    return f"{up['name']}:\n{up['text'][:2500]}"


engine_brain.GATHERERS += [
    ("The file you uploaded last", lambda t: bool(UPLOAD_WORDS.search(t)), _last_upload),
    ("Calendar (next 7 days)", lambda t: bool(CAL_WORDS.search(t)), _calendar),
    ("Your open tasks", lambda t: bool(TASK_WORDS.search(t)), _tasks),
    ("Emails that need you", lambda t: bool(MAIL_WORDS.search(t)), _mail_tasks),
]


@tool("search_memory", "Look something up in everything ActOS knows: past conversations, letters, emails, facts and tasks.",
      {"query": S("what to look for, in your own words"), "kind": S("conversation, document, email, fact or task (empty = all)")}, ["query"])
def t_search_memory(query, kind=""):
    from engine.tools import CTX
    if CTX.rag is None:
        return "Memory search isn't available."
    kinds = (kind,) if kind in ("conversation", "document", "email", "fact", "task") else None
    hits = CTX.rag.search(query, k=8, kinds=kinds)
    if not hits:
        return "Nothing found."
    return "\n".join(f"[{m.get('kind')}, {m.get('when', '')[:10]}] {t[:500]}" for t, m, sim in hits if sim >= 0.25) or "Nothing close enough."


@tool("activity_history", "What ActOS did on a day: actions, refused steps, finished tasks. From the permanent record.",
      {"day": S("today, yesterday, a weekday or YYYY-MM-DD"), "what": S("all, actions, refused or tasks (default all)")})
def t_activity_history(day="today", what="all"):
    from engine.ledger import LEDGER
    from engine.tools import describe_call
    text = str(day or "today").strip().lower()
    now = datetime.now()
    if text in ("yesterday", "gestern"):
        target = (now - timedelta(days=1)).date()
    else:
        found = natural_deadline(text, now)
        target = datetime.fromisoformat(found).date() if found else now.date()
        if found and target > now.date():  # "monday" asked about the past means the last monday
            target -= timedelta(days=7)
    kinds = {"actions": {"tool"}, "refused": {"refused", "asked"}, "tasks": {"check", "answer", "task"}}.get(
        (what or "all").lower(), {"tool", "refused", "asked", "check", "answer", "task"})
    lines = []
    for r in LEDGER.rows(day=target, kinds=kinds):
        at, kind = r["time"][11:16], r["kind"]
        if kind == "tool":
            lines.append(f"{at} {describe_call(r.get('tool', ''), r.get('args') or {})}"
                         + ("" if r.get("ok") else f" (failed: {r.get('error', '')[:80]})"))
        elif kind == "refused":
            lines.append(f"{at} did NOT do {r.get('tool')}: {r.get('reason')}")
        elif kind == "asked" and not r.get("approved"):
            lines.append(f"{at} you said no to: {r.get('question', '')[:120]}")
        elif kind == "check":
            lines.append(f"{at} task #{r.get('task_id')} {r.get('title', '')}: "
                         + ("done, checked" if r.get("ok") else f"not done ({r.get('detail', '')})"))
        elif kind == "answer":
            lines.append(f"{at} your answer to #{r.get('task_id')} {r.get('title', '')}: {r.get('decision')}")
        elif kind == "task":
            lines.append(f"{at} new task from {r.get('source')}: {r.get('title', '')}")
    if not lines:
        return f"Nothing recorded on {target:%A %d %B}."
    head = f"{target:%A %d %B}: {len(lines)} event(s)."
    return head + "\n" + "\n".join(lines[-60:])


engine_brain.EXTRA_ACT_RULES += [
    "When the user asks what you did, changed or refused (today, yesterday, a day), call activity_history.",
    "To find something from earlier (a letter, an email, something said days ago), use search_memory.",
    "When the user mentions something they need or want to do, call add_task.",
    "When the user asks what to do next or what matters most, call whats_next and say its result exactly.",
    "When the user says a task is finished, call complete_task. For appointments, use today_schedule.",
    "When the user wants quiet or to concentrate, call focus_mode.",
]
engine_brain.EXTRA_ROUTER_EXAMPLES += [
    '"I need to renew my passport before March" -> {"mode":"act"}',
    '"what should I do next" -> {"mode":"act"}',
    '"what\'s on my calendar tomorrow" -> {"mode":"act"}',
    '"I paid the electricity bill" -> {"mode":"act"}',
    '"what did you do yesterday" -> {"mode":"act"}',
]

__all__ = ["APP", "natural_deadline", "t"]


# ------------------------------------------------------------------ workers (version 28): ActOS as the lead agent
@tool("create_worker", "Create a small worker agent: one that does a job regularly (checking email every hour, watching for "
      "new letters, a daily research digest) or a one-off one that does a single job now, reports and removes itself "
      "(say 'once' or 'now'). ActOS proposes it and the user approves once.",
      {"goal": S("what the worker should do and how often, in the user's words")}, ["goal"])
def t_create_worker(goal):
    return need_app().workers.create(goal)


@tool("list_workers", "List the worker agents: what each does, how often, and what it found last.")
def t_list_workers():
    ws = need_app().workers.all()
    if not ws:
        return "No workers yet."
    return "\n".join(f"#{w['id']} {w['summary']} ({w['status']}" + (f", last: {w['last_result'][:120]}" if w["last_result"] else "")
                     + ")" for w in ws)


@tool("stop_worker", "Stop, pause or resume a worker agent by its name or number. action is stop, pause or resume.",
      {"match": S("the worker's name or number"), "action": S("stop, pause or resume")}, ["match"])
def t_stop_worker(match, action="stop"):
    app = need_app()
    action = action if action in ("stop", "pause", "resume") else "stop"
    hits = app.workers.find(match)
    if not hits:
        return "I couldn't find that worker. " + t_list_workers()
    status = {"stop": "stopped", "pause": "paused", "resume": "active"}[action]
    for w in hits:
        app.workers.set_status(w["id"], status)
    verb = {"stop": "Stopped", "pause": "Paused", "resume": "Resumed"}[action]
    return f"{verb} " + ", ".join(w["name"] for w in hits) + "."


@tool("stop_all_workers", "Stop every worker agent and every helper at once.")
def t_stop_all_workers():
    from . import helpers   # 6.2: "stop everything" also stops helpers working right now
    n = len(helpers.running())
    helpers.t_stop_helpers("all")
    return f"Stopped {need_app().workers.stop_all()} worker(s)" + (f" and {n} helper(s)." if n else ".")


@tool("clean_workers", "Remove stopped and finished worker agents from the list.")
def t_clean_workers():
    app = need_app()
    with app.store.lock:
        n = app.store.db.execute("delete from workers where status in ('stopped', 'declined', 'done')").rowcount
        app.store.db.commit()
    return f"Removed {n} old worker(s)." if n else "There were no old workers to remove."


@tool("fix_network", "Check the internet connection, say what kind of problem it is (Wi-Fi, name lookup or the "
      "internet itself), and repair what ActOS can.")
def t_fix_network():
    from engine import network
    state = network.check()
    if state == "online":
        return "The connection works: names are found and the internet answers."
    done = network.repair(state)
    after = network.check()
    what = {"no_wifi": "the Wi-Fi isn't connected", "no_dns": "the internet works but the router's name lookup fails",
            "no_internet": "the Wi-Fi is connected but the internet doesn't answer (router or provider)"}[state]
    text = f"The problem: {what}. " + (f"I {', '.join(done)}. " if done else "") + \
        ("It works again now." if after == "online" else "It isn't fixed yet.")
    if after != "online" or state == "no_dns":
        text += " For a lasting fix, run once in a terminal: sudo bash /opt/actos/wifi-fix.sh"
    return text


from . import backlog  # noqa: E402,F401  4.4: registers the backlog sorter's tools
