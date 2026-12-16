"""Workers (version 28): small agents ActOS (the lead agent) creates for one job each.

You say "Hey ActOS, check my email every morning and tell me what needs me" and ActOS proposes a worker:
its job, how often it runs, and the exact tools it may use. You approve once; from then on it runs on its
schedule without asking again, using only those tools. You can pause, resume or stop any worker, or stop
all of them. Every run, and every tool call inside it, is in the ledger.

Rules no worker can break: it can't use tools outside its own list, it can't change its own list, and it never
pays: no paying, ordering, entering card or bank details, or confirming a purchase.
Version 3.7 (Sam's decision, 1 Dec 2026): workers may use every tool ActOS has (installing, downloading, running
commands, updating, removing apps, deleting files) except payments. A step that comes from an email, document or
web page is still asked once per task and never remembered.
"""
import json
import re
import threading
from datetime import datetime, timedelta

from engine.brain import strip_thinking
from engine.tools import CTX, REGISTRY
from engine.ui import log

SCHEMA = """create table if not exists workers(id integer primary key autoincrement, name text, job text, tools text,
  every_minutes integer, status text, created text, last_run text, last_result text default '', runs integer default 0)"""

# Only payments are off limits (3.7). There is no payment tool; any tool whose name is about paying is kept out,
# and the browser and typing tools themselves refuse pay buttons, card numbers and IBANs.
PAYMENT_WORDS = re.compile(r"(pay|purchase|checkout|order|bank|transfer|card|wallet|invoice_pay)", re.I)
NEVER = {n for n in REGISTRY if PAYMENT_WORDS.search(n)}


def allowed_for_workers(name):
    return name in REGISTRY and not PAYMENT_WORDS.search(name)

# Ready-made workers for common jobs: reliable with a small local brain.
TEMPLATES = [
    # 4.4: before the email template, which would also match "email backlog"
    (r"\b(backlog|old (email )?tasks|clean ?up (my )?(task|email)|sort (my )?(task|email)s?)\b", "Backlog sorter",
     "Check the email tasks already on the list with the email door and move what needs nothing to Later.",
     ["sort_email_backlog"], 0),
    (r"\b(e-?mail|inbox|mail)\b", "Email check",
     "Check for new emails. Put anything that needs the user on the task list and say in one sentence what needs them.",
     ["check_now", "list_tasks"], 60),
    (r"\b(calendar|appointments?|meetings?|schedule|termin)\b", "Calendar look-ahead",
     "Look at today's and tomorrow's appointments and say in one sentence what's coming and anything to prepare.",
     ["today_schedule"], 180),
    (r"\b(letters?|downloads?|documents?|scans?|pdfs?|dokument|brief)\b", "Letter watcher",
     "Look for new letters and documents and put what needs doing on the task list.",
     ["check_now", "scan_old_documents", "list_tasks"], 30),
    (r"\b(news|papers?|research|articles?|publications?|pbpk|pfas)\b", "Research digest",
     "Search the web for new articles about the topic and summarize the three most relevant in a few sentences.",
     ["web_search", "read_webpage"], 24 * 60),
    (r"\b(weather|rain|wetter)\b", "Weather watch", "Check the weather and mention rain or extreme temperatures.",
     ["weather"], 6 * 60),
    (r"\b(priorit|morning|briefing|what matters|today)\b", "Morning priorities",
     "Say the three most important tasks right now and why, in two sentences.", ["whats_next", "list_tasks"], 24 * 60),
]


ONCE = re.compile(r"\b(once|one time|one-time|right now|now|today only|this time|einmal|jetzt)\b", re.I)


def every_from_text(text, default):
    t = text.lower()
    if ONCE.search(t) and not re.search(r"\bevery\b|\bdaily\b|\bweekly\b|\bhourly\b", t):
        return 0   # a one-off worker: does its job once, reports, and removes itself
    m = re.search(r"every (\d+) ?(min|minute|hour|h)\b", t)
    if m:
        n = int(m.group(1))
        return max(10, n * 60 if m.group(2).startswith("h") else n)
    if re.search(r"\b(hourly|every hour|stündlich)\b", t):
        return 60
    if re.search(r"\b(daily|every day|every morning|each morning|every evening|täglich|jeden (tag|morgen))\b", t):
        return 24 * 60
    if re.search(r"\b(weekly|every week|wöchentlich)\b", t):
        return 7 * 24 * 60
    return default


class Workers:
    def __init__(self, app):
        self.app = app
        self.store = app.store
        with self.store.lock:
            self.store.db.execute(SCHEMA)
            cols = [r[1] for r in self.store.db.execute("pragma table_info(workers)").fetchall()]
            if "idle" not in cols:  # version 33: how many runs in a row found nothing
                self.store.db.execute("alter table workers add column idle integer default 0")
            self.store.db.commit()
        self.running = threading.Lock()

    # ---------- the lead agent designs a worker
    def design(self, goal):
        """A proposal for your goal: from a template when one fits, otherwise designed by the brain."""
        for pattern, name, job, tools, every in TEMPLATES:
            if re.search(pattern, goal, re.I):
                topic = goal.strip().rstrip(".")
                return {"name": name, "job": f"{job} (Your request: {topic}.)", "tools": tools,
                        "every_minutes": every_from_text(goal, every)}
        allowed = [n for n in REGISTRY if allowed_for_workers(n)]
        catalog = "\n".join(f"- {n}: {REGISTRY[n]['description'].split('.')[0]}" for n in allowed)
        reply = self.app.llm.chat([
            {"role": "system", "content": "Design one small worker for a personal assistant. It may install, download, "
             "run commands and change files, but it never pays or orders anything. Use only these tools:\n"
             f"{catalog}\nReply with JSON only: {{\"name\": short name, \"job\": one or two sentences, "
             "\"tools\": [tool names], \"every_minutes\": number of minutes between runs (at least 10)}"},
            {"role": "user", "content": goal}], num_predict=300, temperature=0.2).get("content", "")
        text = strip_thinking(reply)
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            raise ValueError("I couldn't design a worker for that. Try describing what it should check and how often.")
        spec = json.loads(m.group(0))
        spec["tools"] = [t for t in spec.get("tools", []) if allowed_for_workers(t)][:6]
        if not spec["tools"]:
            raise ValueError("None of the tools that worker would need are allowed for workers.")
        spec["every_minutes"] = max(10, int(spec.get("every_minutes") or 60))
        spec["every_minutes"] = every_from_text(goal, spec["every_minutes"])
        return {k: spec[k] for k in ("name", "job", "tools", "every_minutes")}

    def describe(self, spec):
        every = spec["every_minutes"]
        how_often = ("once, now" if every == 0 else "once a day" if every == 1440 else "once a week" if every == 10080 else
                     f"every {every // 60} hours" if every % 60 == 0 and every > 60 else
                     "every hour" if every == 60 else f"every {every} minutes")
        uses = ", ".join(REGISTRY[t]["description"].split(".")[0].lower() if t in REGISTRY else t.replace("_", " ")
                         for t in spec["tools"])
        return f"“{spec['name']}”, {how_often}: {spec['job']} It may: {uses}."

    def create(self, goal):
        """Propose, ask you once, and start it. Returns what to tell you."""
        spec = self.design(goal)
        question = f"I'd create a worker {self.describe(spec)} Should I start it?"
        ask = CTX.ask_user or CTX.confirm
        if not (ask and ask(question)):
            self.save(spec, "declined")
            return "Okay, I didn't create it."
        wid = self.save(spec, "active")
        if CTX.untrusted:   # 4.2: a worker made while outside material was in play keeps working under suspicion
            self.store.set_state(f"worker_origin:{wid}", CTX.untrusted)
        log("TASK", f"Worker started: {spec['name']}")
        if spec["every_minutes"] == 0:
            return f"Started the worker “{spec['name']}”. It does the job once, tells you the result, and then removes itself."
        return f"Started the worker “{spec['name']}” (number {wid}). It runs on its own; say stop the worker to end it."

    def save(self, spec, status):
        with self.store.lock:
            cur = self.store.db.execute(
                "insert into workers(name, job, tools, every_minutes, status, created) values(?,?,?,?,?,?)",
                (spec["name"], spec["job"], json.dumps(spec["tools"]), spec["every_minutes"], status,
                 datetime.now().isoformat(timespec="seconds")))
            self.store.db.commit()
        from engine import ledger
        ledger.LEDGER.write("worker", action=status, name=spec["name"], tools=spec["tools"], every=spec["every_minutes"])
        return cur.lastrowid

    # ---------- managing them
    def all(self, include_stopped=False):
        with self.store.lock:
            rows = self.store.db.execute("select * from workers where status in ('active','paused','done')" +
                                         (" or status='stopped'" if include_stopped else "") + " order by id desc").fetchall()
        out = []
        for r in rows:
            w = dict(r)
            w["tools"] = json.loads(w["tools"] or "[]")
            w["summary"] = self.describe(w)
            out.append(w)
        return out

    def set_status(self, wid, status):
        with self.store.lock:
            n = self.store.db.execute("update workers set status=? where id=? and status!='stopped'", (status, wid)).rowcount
            self.store.db.commit()
        if n:
            from engine import ledger
            ledger.LEDGER.write("worker", action=status, id=wid)
            log("TASK", f"Worker {wid}: {status}")
        return bool(n)

    def find(self, match):
        match = (match or "").strip().lower()
        ws = self.all()
        if match.isdigit():
            return [w for w in ws if w["id"] == int(match)]
        hits = [w for w in ws if match and match in w["name"].lower()]
        return hits or (ws if len(ws) == 1 else [])

    def stop_all(self):
        with self.store.lock:
            n = self.store.db.execute("update workers set status='stopped' where status!='stopped'").rowcount
            self.store.db.commit()
        log("TASK", f"All workers stopped ({n})")
        return n

    # ---------- running them
    def due(self, now):
        out = []
        for w in self.all():
            if w["status"] != "active":
                continue
            last = datetime.fromisoformat(w["last_run"]) if w["last_run"] else None
            if w["every_minutes"] == 0 and last is not None:
                continue
            if last is None or now - last >= timedelta(minutes=w["every_minutes"]):
                out.append(w)
        return out

    def run(self, w, act):
        """One run: the brain does the job with only this worker's tools. Approved once at creation,
        so nothing inside the run asks you; tools outside its list are refused."""
        now = datetime.now()
        with self.store.lock:
            self.store.db.execute("update workers set last_run=?, runs=runs+1 where id=?", (now.isoformat(timespec="seconds"), w["id"]))
            self.store.db.commit()
        saved = (CTX.allowed_tools, self.app.task_approved, CTX.untrusted, CTX.task_yes_for_outside,
                 CTX.approved_call, CTX.run_records)
        # 4.2: a worker starts from a clean state: nothing is inherited from the last task you gave
        self.app.new_task(untrusted=self.store.get_state(f"worker_origin:{w['id']}") or "")
        CTX.allowed_tools = set(w["tools"])
        self.app.task_approved = True   # you approved this worker once; its own steps don't ask again
        try:
            result = act(f"[Worker “{w['name']}”] {w['job']} Use only your tools. Reply in at most two sentences; "
                         "if there's nothing new, reply exactly: Nothing new.")
        except Exception as e:
            result = f"failed: {e}"
        finally:
            # 4.2: the worker's state ends with it: the next thing is a fresh task, nothing carried back
            CTX.allowed_tools = saved[0]
            self.app.new_task()
        result = (result or "").strip()
        with self.store.lock:
            self.store.db.execute("update workers set last_result=? where id=?", (result[:1000], w["id"]))
            self.store.db.commit()
        from engine import ledger
        ledger.LEDGER.write("worker", action="run", id=w["id"], name=w["name"], result=result[:500])
        log("TASK", f"{w['name']}: {result[:140]}")
        nothing = not result or bool(re.match(r"^\W*nothing new", result, re.I))
        if not nothing and not result.startswith("failed"):
            self.app.add_message("actos", f"{w['name']}: {result}")
        with self.store.lock:
            self.store.db.execute("update workers set idle = case when ? then idle + 1 else 0 end where id=?", (nothing, w["id"]))
            if w["every_minutes"] == 0:
                self.store.db.execute("update workers set status='done' where id=?", (w["id"],))
            self.store.db.commit()
        idle = (w.get("idle") or 0) + (1 if nothing else 0)
        if nothing and idle == 20:   # say it once, not every run
            self.app.add_message("actos", f"The worker “{w['name']}” has found nothing 20 times in a row. "
                                          f"Say “stop the {w['name']} worker” if you don't need it any more.")
        return result

    def clean(self, now=None):
        """Removes stopped, declined and finished one-off workers (after a day, so you can still see the result)."""
        now = now or datetime.now()
        cutoff = (now - timedelta(days=1)).isoformat(timespec="seconds")
        with self.store.lock:
            n = self.store.db.execute("delete from workers where status in ('stopped', 'declined', 'done') "
                                      "and coalesce(last_run, created) < ?", (cutoff,)).rowcount
            self.store.db.commit()
        if n:
            log("TASK", f"Cleaned up {n} old worker(s)")
        return n

    def tick(self, act, now=None):
        """Called by the proactive loop. Runs at most one due worker, only while the brain is free."""
        now = now or datetime.now()
        if now - getattr(self, "last_clean", datetime.min) >= timedelta(hours=1):
            self.last_clean = now
            self.clean(now)
        if not self.running.acquire(blocking=False):
            return None
        try:
            due = self.due(now)
            if not due:
                return None
            return self.run(due[0], act)
        finally:
            self.running.release()
