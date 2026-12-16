"""Turning letters, documents, emails and calendar events into tasks.

The local model reads the material and fills in a fixed form for each task it finds.
Everything it writes is checked here before it becomes a task.
"""
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

from engine.config import CFG, HOME, OS_NAME, env

CATEGORIES = ["bills", "admin", "work", "health", "family", "social", "shopping", "home", "travel",
              "finance", "learning", "personal"]
DOC_EXT = {".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".docx", ".txt", ".md"}

TASKS_SCHEMA = {"type": "object", "properties": {"tasks": {"type": "array", "maxItems": 5, "items": {
    "type": "object", "properties": {
        "title": {"type": "string"},
        "deadline": {"type": "string"},
        "effort_minutes": {"type": "integer"},
        "importance": {"type": "integer"},
        "consequence": {"type": "string"},
        "category": {"type": "string", "enum": CATEGORIES},
        "kind": {"type": "string", "enum": ["general", "payment", "email_reply", "prep"]},
        "who": {"type": "string", "enum": ["actos", "together", "user"]},
        "action": {"type": "string"}},
    "required": ["title", "deadline", "effort_minutes", "importance", "consequence", "category", "kind", "who",
                 "action"]}}}, "required": ["tasks"]}

EXTRACT_PROMPT = """You find tasks for OSNAME, a personal assistant. Read the material and list only real things the user has to do: pay, reply, sign, send, book, prepare, renew, cancel, bring, call, attend. Reply with JSON only.
If nothing needs doing (newsletters, adverts, confirmations, receipts already paid, pure information), return {"tasks": []}.
Today is TODAY. Write deadlines as YYYY-MM-DD or YYYY-MM-DD HH:MM and turn words like "Friday" or "within 14 days" into real dates. Use an empty string if there is no deadline.
- title: short, starting with a verb, in LANG, for example "Pay the Stadtwerke electricity bill".
- effort_minutes: realistic time the user needs.
- importance: 5 = serious consequences (money, legal, health, job), 3 = normal, 1 = trivial.
- consequence: what happens if it's missed, in a few words, or an empty string.
- who: "actos" if a computer can do it completely with text and files (draft a reply, write a summary), "together" if OSNAME can prepare it and the user finishes (prepare payment details for the user's banking app, fill in what can be filled), "user" if only the user can do it (go somewhere, sign on paper, phone call).
- kind: "payment" for a bill to pay, "email_reply" when an email needs an answer, "prep" to prepare for an event, otherwise "general".
- action: what OSNAME should do when the user agrees, as a request, for example "Prepare the bank transfer details for the Stadtwerke bill".
EXTRA
Material type: SOURCE"""

# ------------------------------------------------------------------ 4.1: which emails matter
# Most email needs nothing from you. These never become tasks: replies to your invitations, receipts, order and
# shipping notes, newsletters. They are still kept in the searchable memory.
INFO_SUBJECT = re.compile(
    r"^\s*(accepted|declined|tentative(ly accepted)?|updated invitation|invitation|angenommen|abgelehnt|zugesagt|"
    r"abgesagt)\b|\b(receipt|your order|order confirm|payment (received|confirmation|successful)|thank you for your "
    r"(order|payment|purchase)|has (been )?shipped|out for delivery|was delivered|newsletter|digest|webinar|"
    r"quittung|bestellbest[äa]tigung|versandbest[äa]tigung|zahlung (erhalten|eingegangen))\b", re.I)
# Sent by a machine (no-reply, alerts): only something serious becomes a task, and at most one.
AUTOMATED = re.compile(r"no-?reply|do-?not-?reply|notifications?@|alerts?@|news(letter)?@|mailer|updates?@|"
                       r"statements?@|info@", re.I)
NEEDS_ACTION = re.compile(r"\b(action (required|needed)|overdue|due (date|today|tomorrow)|deadline|expir|verify|"
                          r"final notice|unpaid|payment failed|suspend|frist|mahnung|f[äa]llig|letzte erinnerung)\b", re.I)


def mail_kind(msg):
    """info: no task at all. automated: from a machine, only serious things. personal: a person wrote it."""
    subject, sender = msg.get("subject", "") or "", msg.get("from", "") or ""
    if NEEDS_ACTION.search(subject):
        return "automated" if AUTOMATED.search(sender) else "personal"
    if INFO_SUBJECT.search(subject):
        return "info"
    return "automated" if AUTOMATED.search(sender) else "personal"


def keep_important(tasks, kind):
    """At most two tasks per email (one from a machine), only importance 3 or more, most important first."""
    floor, most = 3, (1 if kind == "automated" else 2)
    keep = [t for t in tasks if t["importance"] >= floor]
    return sorted(keep, key=lambda t: -t["importance"])[:most]


# ------------------------------------------------------------------ 4.3: the email door
# Before any task is made, one short question to the brain: does this email need the user to act, and why?
# Fixed rules decide from the answer. Measured on 188 real emails: events and newsletters stay out, bills stay in.
GATE_SCHEMA = {"type": "object", "properties": {
    "sender": {"type": "string", "enum": ["person", "organisation", "automated_service", "marketing"]},
    "about_event": {"type": "boolean"},
    "must_act": {"type": "boolean"},
    "reason": {"type": "string", "enum": ["pay", "sign", "person_waiting", "official_deadline", "security", "none"]},
    "evidence": {"type": "string"}},
    "required": ["sender", "about_event", "must_act", "reason", "evidence"]}

GATE_PROMPT = """You decide whether one email needs the user to act. Reply with JSON only, with the keys sender, about_event, must_act, reason and evidence.
sender:
- "person": a real individual wrote this to the user personally (not a platform, bot or mass mailing in their name).
- "organisation": a bank, tax office, authority, insurer, landlord, university, school, doctor or employer.
- "automated_service": an app, platform, online service or bot (account notices, storage, reminders, introductions by a bot).
- "marketing": adverts, offers, newsletters, events and webinars to sign up for, product tips.
about_event: true if the email is mainly about a meeting, call, event, webinar, interview slot or appointment: an invitation, booking, acceptance, registration or reminder. The user sees these in the calendar.
must_act: true only if the user personally has to do something, and something bad happens if they don't.
reason:
- "pay": money is due from the user: a bill, an invoice or a statement with an amount to pay, a failed or overdue payment.
- "sign": the user must sign or formally confirm a document or agreement.
- "person_waiting": a real person (also one writing for a company, university or recruiter) asked the user a question or for something, and waits for the answer.
- "official_deadline": an authority, bank, university or employer sets a deadline for the user.
- "security": the user's account may be compromised or locked (unknown sign-in, password reset they did not ask for).
- "none": anything else, including invitations to events, offers, reminders of things already done, information.
evidence: the sentence from the email that shows it, or an empty string."""

CODE_SUBJECT = re.compile(r"verification code|security code|one[- ]time (pass)?code|\bOTP\b|login code|sign[- ]in code|"
                          r"confirmation code|best[äa]tigungscode|c[óo]digo de (verificaci[óo]n|seguridad)", re.I)
BILL_SUBJECT = re.compile(r"statement|invoice|\bbill\b|factura|rechnung|payment due|amount due|zahlungserinnerung|mahnung",
                          re.I)
EVENT_REPLY = re.compile(r"\b(booked|accepted|reminder)\b", re.I)
SENDERS = {"person", "organisation", "automated_service", "marketing"}
REASONS = {"pay", "sign", "person_waiting", "official_deadline", "security", "none"}


def door(g, subject=""):
    """The door's rules. Returns "task" (make tasks), "mention" (say it once, no task) or "skip"."""
    subject = subject or ""
    if CODE_SUBJECT.search(subject):
        return "skip"
    sender, reason = g.get("sender"), g.get("reason")
    if BILL_SUBJECT.search(subject) and sender != "marketing":
        return "task"
    if reason == "security":
        return "mention"
    if sender == "marketing" or not g.get("must_act") or reason in (None, "none"):
        return "skip"
    if reason == "person_waiting":
        if g.get("about_event") and EVENT_REPLY.search(subject):
            return "skip"
        return "task" if sender in ("person", "organisation") else "skip"
    if g.get("about_event"):
        return "skip"
    if sender == "automated_service":
        return "task" if reason in ("pay", "official_deadline") else "skip"
    return "task"


def valid_gate(g):
    return (isinstance(g, dict) and g.get("sender") in SENDERS and g.get("reason") in REASONS
            and isinstance(g.get("must_act"), bool) and isinstance(g.get("about_event"), bool))


def json_in(text):
    """The JSON object in a cloud brain's reply (it may wrap it in ``` or a sentence)."""
    import json
    text = text or ""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON in the reply")
    return json.loads(text[start:end + 1])


def gate_mail(llm, context, cloud=None):
    """Ask the door's question. With cloud given (the cloud-sorting setting), the cloud brain answers first; Falcon
    material never goes there, and any cloud failure falls back to the brain on this laptop.
    Returns (answer, "cloud" or "local")."""
    if cloud is not None:
        from engine.tools import CONFIDENTIAL
        if not CONFIDENTIAL.search(context):
            try:
                msg = cloud._chat([{"role": "system", "content": GATE_PROMPT}, {"role": "user", "content": context[:4000]}])
                g = json_in(msg.get("content") or "")
                if valid_gate(g):
                    return g, "cloud"
            except Exception:
                pass
    g = llm.json(GATE_PROMPT, context[:4000], GATE_SCHEMA, num_predict=200)
    if not valid_gate(g):
        raise ValueError("the door's answer was incomplete")
    return g, "local"


# Events are never tasks: you see them in the calendar.
EVENT_TASK = re.compile(r"^\s*(attend|join|go to|participate in|take part in|register for|sign up for|rsvp|"
                        r"teilnehmen|besuchen)\b|\badd (it |this |the \w+ )?to (your |the )?calendar\b|"
                        r"\b(in|im) (den )?kalender eintragen\b", re.I)


def is_event_task(title):
    return bool(EVENT_TASK.search(title or ""))


def work_words():
    """ACT_WORK_WORDS: names that mean work (your companies, clients), for example "Falcon, Globex"."""
    return [w.strip().lower() for w in env("WORK_WORDS", "").split(",") if w.strip()]


def area_of(task):
    """Work or personal, for grouping the task list. Work: the "work" category, or a work name in the task."""
    if task.get("category") == "work":
        return "work"
    text = f"{task.get('title', '')} {task.get('context', '')[:600]}".lower()
    return "work" if any(w in text for w in work_words()) else "personal"


EMAIL_EXTRA = ("This is one email. Most emails need nothing from the user: return no task for confirmations, "
               "replies to invitations, receipts, statements that only inform, notifications and anything sent "
               "just for information. Return at most two tasks; when several steps belong to the same thing, "
               "make them one task (for example \"Check the broker balance and contact the broker if it's wrong\"). "
               "Use importance 3 or more only when the user really has to act. Use category \"work\" for anything "
               "about the user's job or company: colleagues, clients, partners, investors, projects, work meetings, "
               "job applications and interviews.")

CALENDAR_EXTRA = ("These are upcoming calendar events. Only create a task when an event clearly needs preparation "
                  "(a presentation, an exam, a doctor's visit that needs documents, a trip that needs packing). "
                  "Ordinary meetings and routine events need no task. Set the deadline to the event's start.")


def today_text():
    return datetime.now().strftime("%A, %Y-%m-%d %H:%M")


def parse_deadline(text):
    text = str(text or "").strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(text[:len(datetime.now().strftime(fmt))], fmt)
            if fmt == "%Y-%m-%d":
                dt = dt.replace(hour=23, minute=59)
            return dt.isoformat(timespec="minutes")
        except ValueError:
            continue
    return None


def clean_task(raw):
    """Check and normalize one task the model produced. Returns None if it isn't usable."""
    title = str(raw.get("title", "")).strip()
    if len(title) < 4:
        return None
    try:
        effort = int(raw.get("effort_minutes") or 30)
    except (TypeError, ValueError):
        effort = 30
    try:
        importance = int(raw.get("importance") or 3)
    except (TypeError, ValueError):
        importance = 3
    category = raw.get("category") if raw.get("category") in CATEGORIES else "personal"
    kind = raw.get("kind") if raw.get("kind") in ("general", "payment", "email_reply", "prep") else "general"
    who = raw.get("who") if raw.get("who") in ("actos", "together", "user") else "user"
    return {"title": title[:140], "deadline": parse_deadline(raw.get("deadline")),
            "effort_min": max(5, min(600, effort)), "importance": max(1, min(5, importance)),
            "consequence": str(raw.get("consequence", "")).strip()[:160], "category": category,
            "kind": kind, "who": who, "action": str(raw.get("action", "")).strip()[:300] or title}


def extract_tasks(llm, material, source_label, extra=""):
    lang = "German" if CFG["language"] == "de" else "English"
    system = (EXTRACT_PROMPT.replace("OSNAME", OS_NAME).replace("TODAY", today_text()).replace("LANG", lang)
              .replace("EXTRA", extra).replace("SOURCE", source_label))
    result = llm.json(system, material[:5000], TASKS_SCHEMA, num_predict=1200)
    tasks = [clean_task(t) for t in result.get("tasks", []) if isinstance(t, dict)]
    return [t for t in tasks if t]


# ------------------------------------------------------------------ documents
def _run(cmd, timeout=120):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout


def ocr_image(path, lang):
    if not shutil.which("tesseract"):
        return ""
    return _run(["tesseract", str(path), "-", "-l", lang])


def document_text(path, limit=6000):
    """Text of a letter or document. Scanned PDFs and photos are read with OCR (German and English)."""
    p = Path(path)
    suffix = p.suffix.lower()
    lang = env("OCR_LANG", "deu+eng")
    text = ""
    if suffix == ".pdf" and shutil.which("pdftotext"):
        text = _run(["pdftotext", "-layout", "-l", "5", str(p), "-"])
        if len(text.strip()) < 60 and shutil.which("pdftoppm"):
            with tempfile.TemporaryDirectory() as tmp:
                subprocess.run(["pdftoppm", "-f", "1", "-l", "3", "-r", "200", "-png", str(p), f"{tmp}/page"],
                               capture_output=True, timeout=180)
                text = "\n".join(ocr_image(img, lang) for img in sorted(Path(tmp).glob("page*.png")))
    elif suffix in (".jpg", ".jpeg", ".png", ".tif", ".tiff"):
        text = ocr_image(p, lang)
    elif suffix == ".docx":
        import docx
        text = "\n".join(par.text for par in docx.Document(str(p)).paragraphs)
    elif suffix in (".txt", ".md"):
        text = p.read_text(errors="replace")
    text = re.sub(r"[ \t]{3,}", "  ", text)
    return text.strip()[:limit]


class DocumentWatcher:
    """Notices new letters and documents in your folders."""

    def __init__(self, store, dirs=None):
        raw = dirs if dirs is not None else env("WATCH_DIRS", f"{HOME / 'Downloads'},{CFG['workspace']}")
        self.dirs = [Path(os.path.expanduser(d.strip())) for d in raw.split(",") if d.strip()]
        self.store = store

    def _files(self):
        for root in self.dirs:
            if not root.is_dir():
                continue
            for dirpath, dirnames, filenames in os.walk(root):
                depth = len(Path(dirpath).relative_to(root).parts)
                dirnames[:] = [] if depth >= 2 else [d for d in dirnames if not d.startswith(".") and d != OS_NAME]
                for name in filenames:
                    p = Path(dirpath) / name
                    if p.suffix.lower() in DOC_EXT and not name.startswith("."):
                        yield p

    @staticmethod
    def key(p):
        try:
            return f"doc:{p}:{int(p.stat().st_mtime)}"
        except OSError:
            return None

    def baseline(self):
        """On the very first start, existing files are noted but not processed, so you aren't flooded."""
        if self.store.get_state("docs_baseline"):
            return 0
        n = 0
        for p in self._files():
            k = self.key(p)
            if k:
                self.store.mark_seen(k, "baseline")
                n += 1
        self.store.set_state("docs_baseline", datetime.now().isoformat(timespec="seconds"))
        return n

    def new_files(self, limit=5):
        found = []
        for p in self._files():
            k = self.key(p)
            if k and not self.store.seen(k):
                found.append((p, k))
        found.sort(key=lambda x: x[0].stat().st_mtime, reverse=True)
        return found[:limit]

    def rescan_existing(self, newest=30):
        """Process existing documents too (the newest ones), when the user asks for it."""
        files = sorted(self._files(), key=lambda p: p.stat().st_mtime, reverse=True)[:newest]
        for p in files:
            k = self.key(p)
            if k:
                with self.store.lock:
                    self.store.db.execute("delete from seen where key=? and info='baseline'", (k,))
                    self.store.db.commit()
        return len(files)
