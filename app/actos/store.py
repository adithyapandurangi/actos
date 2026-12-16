"""Everything ActOS knows about your tasks, stored in one SQLite file on this device."""
import re
import sqlite3
import threading
from datetime import datetime

from engine.config import DATA

SCHEMA = """
create table if not exists tasks(
  id integer primary key autoincrement,
  title text not null,
  kind text default 'general',       -- general, payment, email_reply, prep
  who text default 'user',           -- actos (ActOS can do it), together (ActOS prepares), user (only you)
  action text default '',            -- the request ActOS runs when you say yes
  source text default 'voice',       -- voice, document, email, calendar
  source_ref text default '',
  context text default '',           -- the material the task came from
  deadline text,                     -- ISO date-time or null
  effort_min integer default 30,
  importance integer default 3,      -- 1 to 5
  consequence text default '',
  category text default 'personal',
  status text default 'open',        -- open, snoozed, done, dismissed
  snooze_until text,
  created text, updated text,
  offered integer default 0,
  postponed integer default 0,
  announced integer default 0,
  fingerprint text unique
);
create table if not exists seen(key text primary key, info text, time text);
create table if not exists weights(name text primary key, value real);
create table if not exists decisions(id integer primary key autoincrement, task_id integer, decision text,
  time text, score real, category text, source text);
create table if not exists state(key text primary key, value text);
"""

TASK_FIELDS = {"title", "kind", "who", "action", "source", "source_ref", "context", "deadline", "effort_min",
               "importance", "consequence", "category", "status", "snooze_until", "offered", "postponed",
               "announced"}


def now_iso():
    return datetime.now().isoformat(timespec="seconds")


def _words(text):
    return {w for w in re.findall(r"\w{3,}", (text or "").lower())}


def similar(a, b):
    """Two task titles mean the same thing: most of their words are the same."""
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return False
    return len(wa & wb) / min(len(wa), len(wb)) >= 0.6


# 4.3: no repeated tasks. A new email about the same thing (a reminder, a reply in the thread, the same sender
# asking again) merges into the task you already have instead of adding a second one.
REPLY_PREFIX = re.compile(r"^\s*((re|fwd?|aw|wg|antw|rv|tr)\s*(\[\d+\])?\s*:\s*)+", re.I)
RECENT_DAYS = 14   # a finished or dropped task blocks repeats this long; next month's bill still comes in


def header(context, name):
    for line in (context or "").splitlines()[:12]:
        if line.startswith(name + ": "):
            return line[len(name) + 2:].strip()
    return ""


def thread_of(context):
    """The email's subject without Re:/Fwd:/AW:, lower case: the same for every mail of one thread."""
    return REPLY_PREFIX.sub("", header(context, "Subject")).strip().lower()


def sender_of(context):
    m = re.search(r"[\w.+-]+@[\w-]+(\.[\w-]+)+", header(context, "From"))
    return m.group(0).lower() if m else ""


FILLER = frozenset("the and for your you with from about regarding this that into before after der die das und für mit".split())


def overlap(a, b, skip=frozenset()):
    wa, wb = _words(a) - skip - FILLER, _words(b) - skip - FILLER
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / min(len(wa), len(wb))


def fingerprint(title, source_ref):
    words = re.findall(r"\w+", title.lower())
    return " ".join(words[:12]) + "|" + (source_ref or "")


class Store:
    def __init__(self, path=None):
        self.path = path or (DATA / "actos.db")
        self.lock = threading.RLock()
        self.db = sqlite3.connect(str(self.path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self.lock:
            self.db.executescript(SCHEMA)

    # ---------- tasks
    def add_task(self, title, **fields):
        """Add a task. Returns (id, created). Duplicates of an existing task are not added again."""
        title = title.strip()
        fp = fingerprint(title, fields.get("source_ref", ""))
        data = {k: v for k, v in fields.items() if k in TASK_FIELDS}
        data.update({"title": title, "fingerprint": fp, "created": now_iso(), "updated": now_iso()})
        with self.lock:
            row = self.db.execute("select id from tasks where fingerprint=?", (fp,)).fetchone()
            if row:
                return row["id"], False
            # The same email or letter read again (or in other words by the brain) never brings back a task
            # you already have, finished or dropped. Only new material, like a new email, creates a new task.
            if data.get("source_ref"):
                for r in self.db.execute("select id, title from tasks where source_ref=?", (data["source_ref"],)):
                    if similar(r["title"], title):
                        return r["id"], False
            same = self.same_task(title, data)
            if same:
                return same, False
            cols = ", ".join(data)
            marks = ", ".join("?" for _ in data)
            cur = self.db.execute(f"insert into tasks({cols}) values({marks})", list(data.values()))
            self.db.commit()
            return cur.lastrowid, True

    own_words = frozenset()   # 4.3: the user's own name: in many titles, so it never counts as "the same words"

    def same_task(self, title, data):
        """An open task that means the same: a near-identical title from anywhere, or a similar title from the same
        email thread or the same sender. It takes the earlier deadline. A task finished or dropped in the last 14 days
        also counts, for a near-identical title or the same thread. Returns its id or None."""
        from datetime import timedelta
        since = (datetime.now() - timedelta(days=RECENT_DAYS)).isoformat(timespec="seconds")
        context = data.get("context", "")
        thread, sender = thread_of(context), sender_of(context)
        for r in self.db.execute("select id, title, status, deadline, context from tasks where kind != 'brains' and "
                                 "(status in ('open','snoozed') or updated >= ?) order by id", (since,)):
            o = overlap(r["title"], title, self.own_words)
            size = min(len(_words(r["title"]) - self.own_words - FILLER), len(_words(title) - self.own_words - FILLER))
            near = o >= 0.8 and size >= 3
            same_thread = bool(thread) and thread_of(r["context"]) == thread
            same_sender = bool(sender) and sender_of(r["context"]) == sender
            closed = r["status"] not in ("open", "snoozed")
            if (near or (same_thread and o >= 0.6)) or (not closed and same_sender and o >= 0.75):
                new_due = data.get("deadline")
                if r["status"] in ("open", "snoozed") and new_due and (not r["deadline"] or new_due < r["deadline"]):
                    self.db.execute("update tasks set deadline=?, updated=? where id=?", (new_due, now_iso(), r["id"]))
                    self.db.commit()
                return r["id"]
        return None

    def get(self, task_id):
        with self.lock:
            row = self.db.execute("select * from tasks where id=?", (task_id,)).fetchone()
            return dict(row) if row else None

    def update(self, task_id, **fields):
        data = {k: v for k, v in fields.items() if k in TASK_FIELDS}
        if not data:
            return
        data["updated"] = now_iso()
        sets = ", ".join(f"{k}=?" for k in data)
        with self.lock:
            self.db.execute(f"update tasks set {sets} where id=?", list(data.values()) + [task_id])
            self.db.commit()

    def active(self, now=None):
        """Open tasks, plus snoozed ones whose snooze time has passed."""
        now = (now or datetime.now()).isoformat(timespec="seconds")
        with self.lock:
            rows = self.db.execute(
                "select * from tasks where kind != 'brains' and (status='open' or (status='snoozed' and snooze_until<=?))", (now,)).fetchall()
            return [dict(r) for r in rows]

    def all_open(self):
        with self.lock:
            return [dict(r) for r in self.db.execute("select * from tasks where kind != 'brains' and status in ('open','snoozed')")]   # 4.2: the brain question is not a task

    def find(self, match):
        """Find a task by number or by words from its title."""
        match = str(match or "").strip().lstrip("#")
        with self.lock:
            if match.isdigit():
                row = self.db.execute("select * from tasks where id=?", (int(match),)).fetchone()
                return dict(row) if row else None
            words = [w for w in re.findall(r"\w{3,}", match.lower())]
            if not words:
                return None
            best, best_score = None, 0
            for r in self.db.execute("select * from tasks order by status in ('open','snoozed') desc, id desc"):
                title = r["title"].lower()
                # also the words around it: the action, and the email's subject or the file name
                around = " ".join([r["action"] or "", r["source_ref"] or "", (r["context"] or "")[:400]]).lower()
                hits = sum(1 for w in words if w in title) + sum(0.6 for w in words if w not in title and w in around)
                score = hits + (0.5 if r["status"] in ("open", "snoozed") and hits else 0)
                if score > best_score:
                    best, best_score = dict(r), score
            return best if best_score >= 1 else None

    # ---------- things already processed (emails, files, events)
    def seen(self, key):
        with self.lock:
            return self.db.execute("select 1 from seen where key=?", (key,)).fetchone() is not None

    def mark_seen(self, key, info=""):
        with self.lock:
            self.db.execute("insert or replace into seen values(?,?,?)", (key, info, now_iso()))
            self.db.commit()

    def unmark_prefix(self, prefix):
        with self.lock:
            self.db.execute("delete from seen where key like ?", (prefix + "%",))
            self.db.commit()

    # ---------- what ActOS has learned about your priorities
    def weight(self, name, default=1.0):
        with self.lock:
            row = self.db.execute("select value from weights where name=?", (name,)).fetchone()
            return row["value"] if row else default

    def adjust_weight(self, name, factor, low=0.4, high=1.6):
        with self.lock:  # read and write in one step, so two answers at once can't lose an update
            value = max(low, min(high, self.weight(name) * factor))
            self.db.execute("insert or replace into weights values(?,?)", (name, value))
            self.db.commit()
        return value

    def log_decision(self, task, decision, score=None):
        with self.lock:
            self.db.execute("insert into decisions(task_id, decision, time, score, category, source) values(?,?,?,?,?,?)",
                            (task["id"], decision, now_iso(), score, task.get("category"), task.get("source")))
            self.db.commit()

    # ---------- small persistent state
    def get_state(self, key, default=None):
        with self.lock:
            row = self.db.execute("select value from state where key=?", (key,)).fetchone()
            return row["value"] if row else default

    def set_state(self, key, value):
        with self.lock:
            self.db.execute("insert or replace into state values(?,?)", (key, str(value)))
            self.db.commit()
