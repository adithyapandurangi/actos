"""How ActOS decides what matters most. Plain arithmetic, so every decision can be explained.

The language model only extracts facts (deadline, effort, importance, consequence).
The ranking is done here:

  time pressure  = how little free time is left before the deadline, compared with the work needed
  importance     = the task's importance (1 to 5), scaled by what ActOS learned about this category
  score          = importance x (0.3 + 0.7 x time pressure), plus a bonus when overdue
"""
from datetime import datetime, timedelta

from engine.config import CFG, env


def _hm(text, default):
    try:
        h, m = str(text).split(":")
        return int(h), int(m)
    except ValueError:
        return default


DAY_START = _hm(env("DAY_START", "08:00"), (8, 0))
DAY_END = _hm(env("DAY_END", "20:00"), (20, 0))
DE = CFG["language"] == "de"


def parse_dt(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def day_window(day):
    start = day.replace(hour=DAY_START[0], minute=DAY_START[1], second=0, microsecond=0)
    end = day.replace(hour=DAY_END[0], minute=DAY_END[1], second=0, microsecond=0)
    return start, end


def free_minutes(start, end, busy):
    """Free waking minutes between start and end, minus calendar events."""
    if end <= start:
        return 0
    total = 0.0
    day = start.replace(hour=0, minute=0, second=0, microsecond=0)
    while day < end:
        w0, w1 = day_window(day)
        a, b = max(w0, start), min(w1, end)
        if b > a:
            minutes = (b - a).total_seconds() / 60
            for s, e in busy:
                o0, o1 = max(a, s), min(b, e)
                if o1 > o0:
                    minutes -= (o1 - o0).total_seconds() / 60
            total += max(0.0, minutes)
        day += timedelta(days=1)
    return int(total)


def score(task, now, busy, store=None):
    deadline = parse_dt(task.get("deadline"))
    effort = max(5, int(task.get("effort_min") or 30))
    info = {"deadline": deadline, "effort": effort, "overdue": False, "free": None}
    if deadline:
        if deadline <= now:
            urgency, info["overdue"] = 1.0, True
        else:
            free = free_minutes(now, deadline, busy)
            slack = free - effort
            info["free"] = free
            urgency = (effort + 60) / (max(slack, 0) + effort + 60)
    else:
        created = parse_dt(task.get("created")) or now
        age_days = max(0.0, (now - created).total_seconds() / 86400)
        urgency = min(0.3, 0.1 + 0.01 * age_days)
    weight = store.weight("cat:" + (task.get("category") or "personal")) if store else 1.0
    importance = max(1, min(5, int(task.get("importance") or 3))) / 5 * weight
    s = importance * (0.3 + 0.7 * urgency)
    if info["overdue"]:
        s += 0.3
    s *= 0.97 ** int(task.get("postponed") or 0)
    info.update({"urgency": round(urgency, 3), "importance": round(importance, 3), "score": round(s, 4)})
    return s, info


def rank(tasks, now, busy, store=None):
    ranked = []
    for t in tasks:
        s, info = score(t, now, busy, store)
        ranked.append((s, t, info))
    ranked.sort(key=lambda x: x[0], reverse=True)
    return ranked


def pick(ranked, window_min=None):
    """The best task that fits the time available. Returns (task, info, fits_top)."""
    if not ranked:
        return None, None, True
    if window_min is None:
        return ranked[0][1], ranked[0][2], True
    for s, t, info in ranked:
        if info["effort"] <= window_min:
            return t, info, t is ranked[0][1]
    return None, None, False


# ------------------------------------------------------------------ explanations
WEEKDAYS_EN = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
WEEKDAYS_DE = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]


def when_text(dt, now):
    days = (dt.date() - now.date()).days
    time = "" if (dt.hour, dt.minute) in ((0, 0), (23, 59)) else dt.strftime(" %H:%M")
    if DE:
        if days == 0:
            return "heute" + (f" um{time}" if time else "")
        if days == 1:
            return "morgen" + (f" um{time}" if time else "")
        if 1 < days < 7:
            return WEEKDAYS_DE[dt.weekday()] + (f" um{time}" if time else "")
        return dt.strftime("%d.%m.") + (f" um{time}" if time else "")
    if days == 0:
        return "today" + (f" at{time}" if time else "")
    if days == 1:
        return "tomorrow" + (f" at{time}" if time else "")
    if 1 < days < 7:
        return WEEKDAYS_EN[dt.weekday()] + (f" at{time}" if time else "")
    return dt.strftime("%d %B") + (f" at{time}" if time else "")


def duration_text(minutes):
    if minutes < 60:
        return f"{minutes} Minuten" if DE else f"{minutes} minutes"
    hours = round(minutes / 60 * 2) / 2
    h = int(hours) if hours == int(hours) else hours
    if DE:
        return "eine Stunde" if h == 1 else f"{h} Stunden".replace(".", ",")
    return "an hour" if h == 1 else f"{h} hours"


def explain(task, info, now):
    """One or two spoken sentences: why this task, why now."""
    parts = []
    d = info.get("deadline")
    if d and info.get("overdue"):
        parts.append(f"Das ist seit {when_text(d, now)} überfällig" if DE else f"It was due {when_text(d, now)} and is overdue")
    elif d:
        parts.append(f"Es ist {when_text(d, now)} fällig" if DE else f"It's due {when_text(d, now)}")
    effort = duration_text(info["effort"])
    parts.append(f"dauert etwa {effort}" if DE else f"takes about {effort}")
    if info.get("free") is not None and d and not info.get("overdue") and info["free"] < 8 * 60:
        free = duration_text(max(info["free"], 5))
        parts.append(f"und bis dahin hast du nur noch etwa {free} frei" if DE
                     else f"and you only have about {free} of free time before then")
    sentence = (", ".join(parts[:-1]) + (" und " if DE else " and ") + parts[-1]) if len(parts) > 1 else parts[0]
    sentence = sentence.replace(" und und ", " und ").replace(" and and ", " and ") + "."
    if task.get("consequence"):
        sentence += (f" Wenn es liegen bleibt: {task['consequence']}." if DE
                     else f" If it's missed: {task['consequence']}.")
    return sentence.replace("..", ".")
