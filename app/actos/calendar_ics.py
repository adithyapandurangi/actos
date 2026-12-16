"""Reads your calendar through its private calendar link (ICS), read-only.

Google Calendar: Settings > your calendar > "Secret address in iCal format".
Outlook.com: Settings > Calendar > Shared calendars > Publish a calendar > ICS link.
Apple iCloud: share the calendar as a public calendar and copy the link.
"""
import re
from datetime import date, datetime, timedelta, timezone

import requests

from engine.config import env


def to_local(value):
    """Turn an ICS date or date-time into a local, timezone-free datetime. Returns (datetime, all_day)."""
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone().replace(tzinfo=None)
        return value, False
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day), True
    return None, False


def _local_until(match):
    raw = match.group(1)
    try:
        dt = datetime.strptime(raw, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        return "UNTIL=" + dt.astimezone().replace(tzinfo=None).strftime("%Y%m%dT%H%M%S")
    except ValueError:
        return "UNTIL=" + raw.rstrip("Z")


def parse_ics(text, start, end):
    """All event occurrences overlapping [start, end], as dicts sorted by start time."""
    from dateutil.rrule import rrulestr
    from icalendar import Calendar
    events = []
    cal = Calendar.from_ical(text)
    comps = cal.walk("VEVENT")
    # One occurrence of a series that was moved or cancelled is stored as its own event with a RECURRENCE-ID.
    # The series must then skip that occurrence, or the meeting shows up twice (or despite being cancelled).
    replaced = set()
    for comp in comps:
        if comp.get("RECURRENCE-ID"):
            rid, _ = to_local(comp.decoded("RECURRENCE-ID"))
            if rid is not None:
                replaced.add((str(comp.get("UID", "")), rid))
    for comp in comps:
        if str(comp.get("STATUS", "")).upper() == "CANCELLED":
            continue
        dtstart, all_day = to_local(comp.decoded("DTSTART")) if comp.get("DTSTART") else (None, False)
        if dtstart is None:
            continue
        if comp.get("DTEND"):
            dtend, _ = to_local(comp.decoded("DTEND"))
        elif comp.get("DURATION"):
            dtend = dtstart + comp.decoded("DURATION")
        else:
            dtend = dtstart + (timedelta(days=1) if all_day else timedelta(hours=1))
        length = dtend - dtstart
        base = {"uid": str(comp.get("UID", "")), "title": str(comp.get("SUMMARY", "")).strip() or "(no title)",
                "description": str(comp.get("DESCRIPTION", ""))[:500], "location": str(comp.get("LOCATION", "")),
                "all_day": all_day, "busy": str(comp.get("TRANSP", "OPAQUE")).upper() != "TRANSPARENT"}
        starts = []
        if comp.get("RRULE"):
            rule = comp.get("RRULE").to_ical().decode()
            rule = re.sub(r"UNTIL=(\d{8}T\d{6}Z?)", _local_until, rule)
            rule = re.sub(r"UNTIL=(\d{8})(?=;|$)", r"UNTIL=\1T235959", rule)
            try:
                starts = list(rrulestr(rule, dtstart=dtstart).between(start - length, end, inc=True))
            except (ValueError, TypeError):
                starts = [dtstart]
            exdates = set()
            ex = comp.get("EXDATE")
            for item in (ex if isinstance(ex, list) else [ex] if ex else []):
                for d in item.dts:
                    exdates.add(to_local(d.dt)[0])
            starts = [s for s in starts if s not in exdates and (base["uid"], s) not in replaced]
        else:
            starts = [dtstart]
        for s in starts:
            e = s + length
            if e > start and s < end:
                events.append({**base, "start": s, "end": e})
    events.sort(key=lambda ev: ev["start"])
    return events


class Calendar:
    def __init__(self, urls=None):
        raw = urls if urls is not None else env("CALENDAR_URLS", "")
        self.urls = [u.strip() for u in raw.split(",") if u.strip()]
        self.events = []
        self.error = None
        self._last_good = {}  # url -> events from the last successful download

    @property
    def enabled(self):
        return bool(self.urls)

    def refresh(self, now=None, days=14):
        now = now or datetime.now()
        start, end = now - timedelta(days=1), now + timedelta(days=days)
        events, errors = [], []
        for number, url in enumerate(self.urls, 1):
            try:
                url = url.replace("webcal://", "https://", 1)
                r = requests.get(url, timeout=30)
                r.raise_for_status()
                self._last_good[url] = parse_ics(r.text, start, end)
            except Exception as e:  # one broken calendar shouldn't stop the others
                # the error text of requests contains the whole link, which holds a secret: only its kind is kept
                errors.append(f"calendar {number}: {type(e).__name__}")
            # offline for a moment: keep what was there, so reminders and free time stay right
            events += self._last_good.get(url, [])
        events.sort(key=lambda ev: ev["start"])
        self.events = events
        self.error = "; ".join(errors) or None
        return events

    def busy(self):
        return [(e["start"], e["end"]) for e in self.events if e["busy"] and not e["all_day"]]

    def current(self, now):
        return next((e for e in self.events if e["busy"] and not e["all_day"] and e["start"] <= now < e["end"]), None)

    def next_start(self, now):
        return next((e for e in self.events if not e["all_day"] and e["start"] > now), None)

    def on_day(self, day):
        d = day.date()
        return [e for e in self.events if e["start"].date() <= d <= (e["end"] - timedelta(seconds=1)).date()]
