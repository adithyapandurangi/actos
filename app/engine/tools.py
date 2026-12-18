"""Everything the OS can do on the device.

Each tool is registered with a description and argument schema. File changes go
through the undo journal, so any change the OS makes can be reversed by voice.
"""
import difflib
import json
import os
import re
import shlex
import shutil
import subprocess
import threading
import uuid
import time
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import requests

from .config import CFG, DATA, HOME, env
from .memory import LearningLog, Memory


class Context:
    """Shared objects the tools need. Filled in at startup."""
    confirm = None          # function(question) -> bool, asks the user
    notify = None           # function(text): tells the user something later (a long command finished)
    fix_runtime = None      # function(model, error) -> bool: repairs what keeps a brain from running (3.6)
    stop = None             # the Stop button of the request running now (a threading.Event), for long steps (3.6)
    memory = Memory()
    learning = LearningLog()
    journal = None
    index = None
    scheduler = None
    skills = None
    conversation = None     # function() -> list of {"who": "you"/"actos", "text"}: the shared conversation
    rag = None              # the retrieval store (engine/rag.py)
    ask_user = None         # function(question) -> bool that never reuses an earlier yes (6.1: still only asks when it matters)
    ask_always = None       # 6.1: function(question) -> bool that really asks: for steps outside material could steer
    confidential = False    # confidential material (ACT_CONFIDENTIAL_WORDS) is in this request: nothing goes to a cloud service
    confidential_yes = False   # you said yes once in this task to running a confidential project's program
    request_text = ""       # what you asked in this request (to tell your own sites from a page's)
    untrusted = ""          # set while a request works with outside material: "an email", "a web page", ...
    approved_call = False   # the user just approved this one step; its own safety question needs no repeat
    task_yes_for_outside = False  # you said yes once in this task to steps steered by outside material
    current_tool = ""       # the tool running right now, so an approval can be remembered for this kind of action
    allowed_tools = None    # while a worker runs: the only tools it may use (None = no limit)
    run_records = []        # every tool step of the current request, for checking that the work really happened
    file_written = None     # function(path): ActOS wrote this file itself, so it is never read as a new letter


# ------------------------------------------------------------------ 6.2: each helper is its own task
# What belongs to one task (what was approved, what outside material was read, which tools it may use, its Stop
# button) is kept per task. Ordinary requests and workers share one set, exactly as before; a helper thread
# (actos/helpers.py) gets its own inside task_scope(), so several helpers can work at once without one's "yes"
# or one's email reaching another.
_PER_TASK = {"untrusted": "", "task_yes_for_outside": False, "approved_call": False, "current_tool": "",
             "allowed_tools": None, "run_records": list, "confidential": False, "confidential_yes": False,
             "request_text": "", "stop": None, "task_approved": False, "helper": "", "denied_tools": frozenset(),
             "has_hands": False}


class _TaskLocal(threading.local):
    scope = None   # a helper's own task values, or None for the shared ones


def _per_task(name, default):
    def values(self):
        own = Context._local.scope
        return own if own is not None else Context._shared

    def get(self):
        d = values(self)
        if name not in d:
            d[name] = default() if callable(default) else default
        return d[name]

    def put(self, value):
        values(self)[name] = value
    return property(get, put)


for _name, _default in _PER_TASK.items():
    setattr(Context, _name, _per_task(_name, _default))
Context._local = _TaskLocal()
Context._shared = {}


class task_scope:
    """with task_scope(helper="Downloads", ...): this thread's work is one separate task until the block ends."""

    def __init__(self, **values):
        self.values = values

    def __enter__(self):
        self.old = Context._local.scope
        Context._local.scope = dict(self.values)
        return self

    def __exit__(self, *exc):
        Context._local.scope = self.old
        return False


# Material that can carry instructions aimed at the model. Once a request has read any of it,
# steps that change something are asked about one by one, and an earlier "yes" no longer counts.
READS_OUTSIDE = {"delegate_coding_agent": "a coding agent's report", "read_webpage": "a web page", "web_search": "web search results", "read_document": "a document",
                 "look_at_screen": "the screen", "read_screen_text": "the screen", "see_window": "a window on screen", "screen_elements": "a window on screen",
                 "search_memory": "stored emails and letters", "today_schedule": "calendar entries",
                 "list_tasks": "task titles taken from emails", "explain_priority": "task titles taken from emails",
                 "list_workers": "what a worker found", "browser_open": "a web page"}
GUARDED = {"delegate_coding_agent", "run_command", "write_file", "append_file", "move_file", "delete_file", "undo", "remove_duplicates",
           "empty_trash", "sort_photos", "click", "click_element", "type_into", "fill_field", "type_text", "press_keys", "install_app",
           "remove_app", "update_system", "power", "open_website", "search_in_browser", "schedule_task",
           "cancel_scheduled", "remember", "forget", "forget_skill", "close_window", "wifi", "bluetooth",
           "complete_task", "dismiss_task", "rate_priority", "focus_mode"}


from .askpolicy import needs_asking, sending_step, unsafe_url  # noqa: E402  (6.1, 6.5)
CTX = Context()
REGISTRY = {}


def tool(name, description, properties=None, required=()):
    def deco(fn):
        REGISTRY[name] = {"name": name, "description": description, "fn": fn,
                          "schema": {"type": "object", "properties": properties or {}, "required": list(required)}}
        return fn
    return deco


def S(d):
    return {"type": "string", "description": d}


def I(d):
    return {"type": "integer", "description": d}


def B(d):
    return {"type": "boolean", "description": d}


def signatures(names=None):
    """Compact one-line descriptions for prompts: name(arg, arg): what it does."""
    lines = []
    for t in ([REGISTRY[n] for n in names if n in REGISTRY] if names else REGISTRY.values()):
        args = ", ".join(t["schema"]["properties"].keys())
        lines.append(f"{t['name']}({args}): {t['description']}")
    return "\n".join(lines)


def openai_tools(names=None):
    tools = [REGISTRY[n] for n in names if n in REGISTRY] if names else REGISTRY.values()
    return [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                              "parameters": t["schema"]}} for t in tools]


def anthropic_tools():
    return [{"name": t["name"], "description": t["description"], "input_schema": t["schema"]}
            for t in REGISTRY.values()]


ALWAYS = ["remember", "undo", "run_command", "open_app", "find_file"]
_TOOL_VECTORS = {}


TOOL_GROUPS = []  # (pattern, [tool names]): when a request mentions this, these tools are always offered
PROMPT_HINTS = []  # 6.2: (pattern, sentence): when a request mentions this, the brain is told how to handle it
BEFORE_ACT = []    # 6.2: functions(text, llm, records) -> a reply, or None to go on as usual (helpers split work first)


def select_tools(text, k=14):
    """A small model works best with a short tool list: pick the tools that fit this request.
    Uses the embedding model when available, otherwise matching words."""
    if CTX.allowed_tools is not None:  # a worker: only its own tools
        return [n for n in REGISTRY if n in CTX.allowed_tools]
    names = list(REGISTRY)
    if len(names) <= k:
        return names
    scores = {}
    try:
        missing = [n for n in names if n not in _TOOL_VECTORS]
        if missing:
            r = requests.post(CFG["ollama_url"] + "/api/embed", timeout=60, json={
                "model": CFG["embed_model"], "input": [f"{n}: {REGISTRY[n]['description']}" for n in missing],
                "keep_alive": CFG["keep_alive"], "options": {"num_gpu": 0}})
            r.raise_for_status()
            for n, v in zip(missing, r.json()["embeddings"]):
                _TOOL_VECTORS[n] = np.array(v, dtype=np.float32)
        r = requests.post(CFG["ollama_url"] + "/api/embed", timeout=60, json={"model": CFG["embed_model"], "input": [text],
                                                                                     "keep_alive": CFG["keep_alive"], "options": {"num_gpu": 0}})
        r.raise_for_status()
        q = np.array(r.json()["embeddings"][0], dtype=np.float32)
        for n in names:
            v = _TOOL_VECTORS[n]
            scores[n] = float(q @ v / (np.linalg.norm(q) * np.linalg.norm(v) + 1e-9))
    except Exception:
        words = set(re.findall(r"\w{3,}", text.lower()))
        for n in names:
            desc = set(re.findall(r"\w{3,}", (n.replace("_", " ") + " " + REGISTRY[n]["description"]).lower()))
            scores[n] = len(words & desc)
    best = sorted(names, key=lambda n: scores.get(n, 0), reverse=True)[:k]
    group = [n for pattern, members in TOOL_GROUPS if pattern.search(text) for n in members if n in REGISTRY]
    return list(dict.fromkeys(group + best + [n for n in ALWAYS if n in REGISTRY]))


def describe_call(name, args, full=False):
    """full=True is for questions to you: every argument, nothing cut short (up to 800 characters each)."""
    if name == "run_command":
        return f"$ {args.get('command')}"
    cut = 800 if full else 60
    skip = () if full else ("content", "input")
    shown = ", ".join(f"{k}={str(v)[:cut]!r}" for k, v in args.items() if k not in skip)
    return f"{name}({shown})"


def protected_dirs():
    """Folders the brain may never change or read by tool: ActOS's data and settings, the signing key, ssh keys."""
    return [Path(DATA), Path("/etc/actos"), Path.home() / ".config" / "actos-release", Path.home() / ".ssh",
            Path.home() / ".config" / "local-brains.json"]


def _inside(path, folders):
    try:
        target = Path(os.path.realpath(os.path.expanduser(str(path))))
    except (OSError, ValueError):
        return False
    for f in folders:
        try:
            target.relative_to(Path(os.path.realpath(f)))
            return True
        except ValueError:
            continue
    return False


def check_changeable(path):
    """4.2: the brain may not write, move or delete inside ActOS's own folders (an email could otherwise
    rewrite the settings or add a phone)."""
    if _inside(path, protected_dirs()):
        raise RuntimeError(f"{path} belongs to ActOS itself. I don't change it from a request.")


APP_DOCS = {"actos.md", "readme.md", "actos_tools.json"}   # an app's instructions for ActOS, not designs or results


def check_readable(path):
    """4.2: the brain may not read secrets, or anything with a confidential name in its path (any case or separator:
    the app folders, ~/Documents/<name>-studio, an uploaded zip). The three instruction files in the
    top folder of the app (ACTOS.md, README.md, actos_tools.json) may be read; specs, runs and data may not."""
    if _inside(path, protected_dirs()):
        raise RuntimeError(f"{path} belongs to ActOS itself. I don't read it from a request.")
    real = Path(os.path.realpath(os.path.expanduser(str(path))))
    hits = [i for i, part in enumerate(real.parts) if CONFIDENTIAL.search(part)]
    if hits:
        i = hits[0]
        if i == len(real.parts) - 2 and real.parts[-1].lower() in APP_DOCS and not real.parts[i].startswith("."):
            return
        raise RuntimeError(f"{path} is {CONFIDENTIAL.label(str(real))} material. Its files stay on this computer, so I don't read them from a request.")


PLACEHOLDER_HOME = re.compile(r"^/home/(user|username|you|me|USER)(/|$)")
HOME_FOLDERS = {"downloads", "desktop", "pictures", "videos", "music", "documents"}


def _unique_child(folder, name):
    """name inside folder: the exact one, or the only one that differs just by capital letters. None if
    there is none or more than one."""
    try:
        if (folder / name).exists():
            return folder / name
        low = name.casefold()
        hits = [c for c in folder.iterdir() if c.name.casefold() == low]
    except OSError:
        return None
    return hits[0] if len(hits) == 1 else None


def _walk_unique(base, parts):
    cur = base
    for part in parts:
        if part in ("", "."):
            continue
        cur = cur.parent if part == ".." else _unique_child(cur, part)
        if cur is None:
            return None
    return cur


def known_fix(path):
    """4.2: the real path for a missing one, only for the two known mistakes, and only if the answer is unique:
    ~/Documents/Downloads/x is ~/Downloads/x (also Desktop, Pictures ...), and wrong capital letters under home.
    Nothing else is guessed: a missing path stays missing. Returns None when nothing applies."""
    path = Path(path)
    if path.exists():
        return path
    if ".." in path.parts:
        return None   # never guess around a path that climbs out of a folder
    home = Path.home()
    try:
        rel = path.relative_to(home).parts
    except ValueError:
        return None
    tries = [rel]
    if len(rel) >= 2 and rel[0].casefold() == "documents" and rel[1].casefold() in HOME_FOLDERS:
        tries.append(rel[1:])
    hits = {h for h in (_walk_unique(home, parts) for parts in tries) if h is not None}
    return hits.pop() if len(hits) == 1 else None


def fix_home(raw):
    """Brains often guess a generic home folder ("/home/user/..."); that always means yours."""
    m = PLACEHOLDER_HOME.match(raw)
    if m and not Path("/home/" + m.group(1)).exists():
        return str(Path.home()) + raw[len("/home/" + m.group(1)):]
    return raw


def resolve_path_info(p, must_exist=False):
    """(path, corrected). With must_exist (reading, opening, listing, the source of a move or delete), a
    missing path may be replaced by known_fix. Never for something that is written."""
    raw = fix_home(str(p).strip().strip('"').strip("'"))
    p = Path(os.path.expanduser(raw))
    if not p.is_absolute():
        p = CFG["workspace"] / p
    if must_exist and not p.exists():
        found = known_fix(p)
        if found is not None:
            return found, True
    return p, False


def resolve_path(p, must_exist=False):
    return resolve_path_info(p, must_exist)[0]


# ------------------------------------------------------------------ text extraction
TEXT_EXT = {".txt", ".md", ".pdf", ".docx", ".csv", ".json", ".py", ".html", ".xml", ".log", ".yaml", ".yml", ".tex"}


def extract_text(p, limit):
    suffix = p.suffix.lower()
    if suffix == ".pdf":
        if not shutil.which("pdftotext"):
            raise RuntimeError("pdftotext is not installed")
        text = subprocess.run(["pdftotext", "-layout", "-l", "30", str(p), "-"],
                              capture_output=True, text=True, timeout=60).stdout
    elif suffix == ".docx":
        import docx
        text = "\n".join(par.text for par in docx.Document(str(p)).paragraphs)
    else:
        with open(p, errors="replace") as f:
            text = f.read(limit + 1)
    text = re.sub(r"[ \t]{3,}", "  ", text)
    return text[:limit] + ("\n[truncated]" if len(text) > limit else "")


# ------------------------------------------------------------------ undo journal
class Journal:
    """Records every file change before it happens, so it can be reversed."""

    def __init__(self):
        self.dir = DATA / "undo"
        self.path = self.dir / "journal.jsonl"
        self.trash = DATA / "trash"
        self._lock = threading.Lock()

    def _add(self, entry):
        entry.update({"id": uuid.uuid4().hex[:10], "time": datetime.now().isoformat(timespec="seconds")})
        with self._lock, open(self.path, "a") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def before_write(self, p):
        if p.exists():
            backup = self.dir / f"{uuid.uuid4().hex[:10]}{p.suffix}"
            shutil.copy2(p, backup)
            self._add({"action": "modify", "path": str(p), "backup": str(backup)})
        else:
            self._add({"action": "create", "path": str(p)})

    def to_trash(self, p):
        target = self.trash / f"{uuid.uuid4().hex[:8]}_{p.name}"
        shutil.move(str(p), str(target))
        return target

    def moved(self, src, dst):
        self._add({"action": "move", "src": str(src), "dst": str(dst)})

    def deleted(self, original, trashed):
        self._add({"action": "delete", "path": str(original), "trash": str(trashed)})

    def undo(self, count=1):
        with self._lock:
            try:
                lines = self.path.read_text().splitlines()
            except OSError:
                lines = []
            done = []
            for _ in range(max(1, count)):
                if not lines:
                    break
                e = json.loads(lines.pop())
                a = e["action"]
                if a == "modify":
                    shutil.copy2(e["backup"], e["path"])
                    done.append(f"restored the previous version of {Path(e['path']).name}")
                elif a == "create":
                    p = Path(e["path"])
                    if p.exists():
                        self.to_trash(p)
                    done.append(f"removed {p.name}, which I had created")
                elif a == "move":
                    if Path(e["dst"]).exists():
                        Path(e["src"]).parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(e["dst"], e["src"])
                    done.append(f"moved {Path(e['src']).name} back")
                elif a == "delete":
                    Path(e["path"]).parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(e["trash"], e["path"])
                    done.append(f"brought back {Path(e['path']).name}")
            self.path.write_text("\n".join(lines) + ("\n" if lines else ""))
        if not done:
            return "There is nothing to undo."
        return "Undone: " + "; ".join(done)


# ------------------------------------------------------------------ meaning-based file index
class Index:
    """Finds files by what they are about, using a small embedding model on the processor."""
    MAX_FILES = 3000

    def __init__(self):
        self.path = DATA / "index.json"
        try:
            self.entries = json.loads(self.path.read_text())
        except (OSError, ValueError):
            self.entries = {}
        self.embed_ok = True
        self.nomic = "nomic" in CFG["embed_model"]

    def _embed(self, texts, query=False):
        if not self.embed_ok:
            return None
        if self.nomic:
            prefix = "search_query: " if query else "search_document: "
            texts = [prefix + t for t in texts]
        try:
            r = requests.post(CFG["ollama_url"] + "/api/embed", timeout=300,
                              json={"model": CFG["embed_model"], "input": texts,
                                    "options": {"num_gpu": 0}, "keep_alive": CFG["keep_alive_large"]})
            r.raise_for_status()
            return r.json()["embeddings"]
        except (requests.RequestException, KeyError, ValueError):
            self.embed_ok = False
            return None

    def _files(self):
        root = CFG["workspace"]
        found = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for name in filenames:
                if not name.startswith("."):
                    found.append(Path(dirpath) / name)
                    if len(found) >= self.MAX_FILES:
                        return found
        return found

    def refresh(self):
        files = self._files()
        alive = {str(p) for p in files}
        for key in list(self.entries):
            if key not in alive:
                del self.entries[key]
        todo = []
        for p in files:
            try:
                mtime = p.stat().st_mtime
            except OSError:
                continue
            e = self.entries.get(str(p))
            if e and e["mtime"] == mtime and (e.get("vec") or not self.embed_ok):
                continue
            snippet = ""
            if p.suffix.lower() in TEXT_EXT and p.stat().st_size < 20_000_000:
                try:
                    snippet = extract_text(p, 1500)
                except Exception:
                    snippet = ""
            self.entries[str(p)] = {"mtime": mtime, "snippet": snippet[:400], "vec": None}
            todo.append((str(p), f"{p.name}\n{snippet}"))
        for i in range(0, len(todo), 16):
            batch = todo[i:i + 16]
            vecs = self._embed([t for _, t in batch])
            if vecs is None:
                break
            for (key, _), v in zip(batch, vecs):
                self.entries[key]["vec"] = [round(x, 4) for x in v]
        self.path.write_text(json.dumps(self.entries))

    def search(self, query, k=5):
        self.refresh()
        words = [w for w in re.findall(r"\w{3,}", query.lower())]
        qv = self._embed([query], query=True)
        q = np.array(qv[0]) if qv else None
        scored = []
        for key, e in self.entries.items():
            name = Path(key).name.lower()
            text = (name + " " + e.get("snippet", "")).lower()
            keyword = sum(1 for w in words if w in text) / max(1, len(words))
            score = 0.6 * keyword
            if q is not None and e.get("vec"):
                v = np.array(e["vec"])
                score = float(q @ v / (np.linalg.norm(q) * np.linalg.norm(v) + 1e-9)) + 0.25 * keyword
            if all(w in name for w in words) and words:
                score += 0.2
            scored.append((score, key))
        scored.sort(reverse=True)
        return [(round(s, 3), k_) for s, k_ in scored[:k] if s > 0.15]


# ------------------------------------------------------------------ scheduler
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def _parse_time(text):
    m = re.match(r"^\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*$", str(text).lower())
    if not m:
        raise RuntimeError("time must look like 09:00 or 9pm")
    h, mnt = int(m.group(1)), int(m.group(2) or 0)
    if m.group(3) == "pm" and h < 12:
        h += 12
    if m.group(3) == "am" and h == 12:
        h = 0
    if not (0 <= h < 24 and 0 <= mnt < 60):
        raise RuntimeError("time is out of range")
    return h, mnt


def next_occurrence(job, after):
    """When a job should run next, strictly after `after`. None if it never runs again."""
    repeat = job["repeat"]
    if repeat == "once":
        at = datetime.fromisoformat(job["at"])
        return at if at > after else None
    h, m = _parse_time(job["time"])
    cand = after.replace(hour=h, minute=m, second=0, microsecond=0)
    if cand <= after:
        cand += timedelta(days=1)
    if repeat == "weekdays":
        while cand.weekday() >= 5:
            cand += timedelta(days=1)
    elif repeat == "weekly":
        target = WEEKDAYS.index(job["weekday"])
        while cand.weekday() != target:
            cand += timedelta(days=1)
    return cand


class Scheduler:
    """Routines the OS runs by itself at set times."""

    def __init__(self):
        self.path = DATA / "schedule.json"
        try:
            self.jobs = json.loads(self.path.read_text())
        except (OSError, ValueError):
            self.jobs = []
        self._lock = threading.Lock()

    def _save(self):
        self.path.write_text(json.dumps(self.jobs, indent=1, ensure_ascii=False))

    def add(self, request, repeat="once", time="", weekday="", in_minutes=0, now=None):
        now = now or datetime.now()
        repeat = (repeat or "once").lower()
        if repeat not in ("once", "daily", "weekdays", "weekly"):
            raise RuntimeError("repeat must be once, daily, weekdays or weekly")
        job = {"id": uuid.uuid4().hex[:6], "request": request.strip(), "repeat": repeat,
               "time": time, "weekday": (weekday or "").lower()}
        if CTX.untrusted:   # 4.2: a routine set up while outside material was in play runs under suspicion
            job["origin"] = CTX.untrusted
        if not job["request"]:
            raise RuntimeError("request is empty")
        if repeat == "once":
            if in_minutes and int(in_minutes) > 0:
                at = now + timedelta(minutes=int(in_minutes))
            elif time:
                h, m = _parse_time(time)
                at = now.replace(hour=h, minute=m, second=0, microsecond=0)
                if at <= now:
                    at += timedelta(days=1)
            else:
                raise RuntimeError("give in_minutes or time")
            job["at"] = at.isoformat(timespec="seconds")
        else:
            if not time:
                raise RuntimeError("recurring tasks need a time like 09:00")
            if repeat == "weekly" and job["weekday"] not in WEEKDAYS:
                raise RuntimeError("weekly tasks need a weekday like monday")
        nxt = next_occurrence(job, now)
        job["next"] = nxt.isoformat(timespec="seconds")
        with self._lock:
            self.jobs.append(job)
            self._save()
        return job

    def describe(self, job):
        when = datetime.fromisoformat(job["next"]).strftime("%a %d %b %H:%M")
        rep = "" if job["repeat"] == "once" else f", repeats {job['repeat']}" + (f" on {job['weekday']}" if job["weekday"] else "")
        return f"[{job['id']}] {job['request']} (next: {when}{rep})"

    def cancel(self, match):
        with self._lock:
            before = len(self.jobs)
            self.jobs = [j for j in self.jobs if match.lower() not in (j["request"] + j["id"]).lower()]
            self._save()
        return f"Cancelled {before - len(self.jobs)} task(s)"

    def due(self, now=None):
        now = now or datetime.now()
        return [j for j in self.jobs if datetime.fromisoformat(j["next"]) <= now]

    def finished(self, job, now=None):
        now = now or datetime.now()
        with self._lock:
            nxt = None if job["repeat"] == "once" else next_occurrence(job, now)
            if nxt is None:
                self.jobs = [j for j in self.jobs if j["id"] != job["id"]]
            else:
                job["next"] = nxt.isoformat(timespec="seconds")
            self._save()

    def start(self, run_job):
        """run_job(job) -> True when the job was handled; otherwise it is retried shortly."""
        def loop():
            while True:
                for job in self.due():
                    try:
                        if run_job(job):
                            self.finished(job)
                    except Exception:
                        self.finished(job)
                threading.Event().wait(15)
        threading.Thread(target=loop, daemon=True).start()


# ------------------------------------------------------------------ tools
RISKY = re.compile(r"\b(rm|mkfs|dd|shutdown|reboot|poweroff|chmod|chown|kill|pkill|apt|apt-get|snap|systemctl|mv|sudo)\b")

# Commands that only read and never change anything run without asking. Everything else is confirmed first:
# on ActOS, admin commands need no password, so a guessing list of "dangerous" commands is not enough.
SAFE_COMMANDS = {
    "ls", "cat", "head", "tail", "grep", "egrep", "fgrep", "rg", "wc", "sort", "uniq", "cut", "tr", "find", "du",
    "df", "free", "uptime", "whoami", "id", "date", "cal", "echo", "printf", "pwd", "which", "file", "stat",
    "uname", "hostname", "lsblk", "lscpu", "lsusb", "lspci", "ip", "ps", "pgrep", "printenv", "nproc", "journalctl",
    "basename", "dirname", "realpath", "readlink", "md5sum", "sha256sum", "diff", "cmp", "tree", "column", "nl",
    "cd", "jq", "sed", "tac", "rev", "fold", "true", "false", "test", "seq", "ping", "ss", "lsof", "sensors", "locale",
}
# Programs that are read-only with these first words (version 30): "ollama list" doesn't need asking
SAFE_SUBCOMMANDS = {
    "ollama": {"list", "ls", "ps", "show", "--version", "-v"}, "git": {"status", "log", "diff", "show", "branch"},
    "apt": {"list", "show", "search", "policy"}, "apt-cache": None, "dpkg": {"-l", "-L", "-s", "--list"},
    "systemctl": {"status", "is-active", "is-enabled", "list-units"}, "pactl": {"info", "list"},
    "wpctl": {"status", "inspect", "get-volume"}, "amixer": {"get", "sget", "scontrols", "info", "-c"},
    "nvidia-smi": None, "flatpak": {"list", "info"}, "snap": {"list", "info"}, "arecord": {"-l", "-L"},
    "aplay": {"-l", "-L"}, "xdg-user-dir": None, "lsmod": None, "python3": {"--version"}, "pip": {"list", "show"},
}
UNSAFE_OPTIONS = {
    "find": ("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls"),
    "sed": ("-i", "--in-place"),
    "sort": ("-o", "--output"),
}


def needs_confirmation(command):
    """True unless the command is plainly read-only: known read-only programs, no writing to files,
    no command substitution."""
    if RISKY.search(command) or re.search(r"`|\$\(|<\(|>\(", command):
        return True
    if ">" in re.sub(r"\d?>&\d|\d?>\s*/dev/null", "", command):
        return True  # writes into a file
    for segment in re.split(r"\|\|?|&&|;|&|\n", command):
        try:
            words = shlex.split(segment)
        except ValueError:
            return True
        if not words:
            continue
        program = os.path.basename(words[0])
        if program in SAFE_SUBCOMMANDS and "=" not in words[0]:
            allowed = SAFE_SUBCOMMANDS[program]
            if allowed is None or (len(words) > 1 and words[1] in allowed) or (program == "amixer" and
                                                                                 set(words[1:]) & {"get", "sget", "scontrols"}):
                if not (program == "amixer" and set(words[1:]) & {"set", "sset"}):
                    continue
            return True
        if "=" in words[0] or program not in SAFE_COMMANDS:
            return True
        bad = UNSAFE_OPTIONS.get(program, ())
        if any(w == b or (b.startswith("-") and len(b) == 2 and w.startswith(b)) for w in words[1:] for b in bad):
            return True
    return False

# Each name maps to apps to try, in order: the Ubuntu desktop's own apps first, then light alternatives.
APP_ALIASES = {
    "browser": ["firefox"], "web": ["firefox"], "internet": ["firefox"], "firefox": ["firefox"],
    "terminal": ["ptyxis", "gnome-terminal", "foot"],
    "files": ["nautilus", "pcmanfm"], "file manager": ["nautilus", "pcmanfm"],
    "editor": ["gnome-text-editor", "mousepad"], "text editor": ["gnome-text-editor", "mousepad"],
    "notepad": ["gnome-text-editor", "mousepad"],
    "office": ["libreoffice"], "writer": ["libreoffice --writer"], "word": ["libreoffice --writer"],
    "spreadsheet": ["libreoffice --calc"], "excel": ["libreoffice --calc"],
    "calculator": ["gnome-calculator", "galculator"], "music": ["mpv"], "video": ["totem", "mpv"],
    "images": ["loupe", "eog", "imv"], "photos": ["loupe", "eog", "imv"],
    "settings": ["gnome-control-center"], "calendar": ["gnome-calendar"],
}
PROTECTED = re.compile(r"actos|console|panel|gnome-shell|gdm|python", re.I)


def sway(*args):
    if not (os.environ.get("SWAYSOCK") and shutil.which("swaymsg")):
        return ""
    return subprocess.run(["swaymsg", *args], capture_output=True, text=True).stdout


def app_command(name):
    """The command for an app name ('files', 'browser', a program name, or the name in the app list like
    "Falcon Studio" or "Visual Studio Code"), if it is installed."""
    key = name.lower().strip()
    if key in APP_ALIASES or re.fullmatch(r"[a-z0-9][\w.+-]*", key):
        for cmd in APP_ALIASES.get(key, [key]):
            if shutil.which(cmd.split()[0]):
                return cmd
        own = Path.home() / ".local" / "bin" / key       # programs ActOS installed (3.6)
        if own.is_file() and os.access(own, os.X_OK):
            return shlex.quote(str(own))
    entry = find_app_entry(name)
    if entry is not None and shutil.which("gio"):
        return shlex.join(["gio", "launch", str(entry)])
    return None   # never built from the name itself: it could smuggle in a shell command


APP_ENTRY_DIRS = [Path.home() / ".local/share/applications", Path("/usr/share/applications"),
                  Path("/var/lib/snapd/desktop/applications"), Path("/var/lib/flatpak/exports/share/applications"),
                  Path.home() / ".local/share/flatpak/exports/share/applications"]


def find_app_entry(name):
    """The app list entry whose name fits (3.6): every word you said appears in it, spelling slips allowed."""
    want = [w for w in re.split(r"[^a-z0-9]+", name.lower()) if w and w not in ("app", "the", "program")]
    if not want:
        return None
    best, best_score = None, 0.0
    for folder in APP_ENTRY_DIRS:
        if not folder.is_dir():
            continue
        for entry in folder.glob("*.desktop"):
            try:
                text = entry.read_text(errors="replace")
            except OSError:
                continue
            m = re.search(r"^Name=(.+)$", text, re.M)
            if not m or re.search(r"^NoDisplay=true", text, re.M):
                continue
            have = re.sub(r"[^a-z0-9]", "", m.group(1).lower()) + " " + re.sub(r"[^a-z0-9]", "", entry.stem.lower())
            score = sum(1.0 if w in have else max(
                (difflib.SequenceMatcher(None, w, have[i:i + len(w)]).ratio() for i in range(max(1, len(have) - len(w) + 1))),
                default=0) for w in want) / len(want)
            if score > best_score:
                best, best_score = entry, score
    return best if best_score >= 0.85 else None


@tool("open_app", "Open an application on screen (browser, files, editor, office, terminal, calculator, settings, or a program name).",
      {"name": S("app name")}, ["name"])
def t_open_app(name):
    cmd = app_command(name)
    if not cmd:
        raise RuntimeError(f"'{name}' is not installed")
    launch(shlex.split(cmd), cmd)
    if bring_forward(cmd):
        return f"Opened {cmd}; it is in front"
    return f"Opened {cmd}"


def dbus_app_id(cmd):
    """7.2: the app list id of an app that can be asked to come forward ("DBusActivatable=true"), e.g.
    org.gnome.TextEditor for gnome-text-editor; None for other apps."""
    parts = shlex.split(cmd)
    if not parts:
        return None
    if parts[0] == "gio" and len(parts) >= 3 and parts[-1].endswith(".desktop"):
        entry = Path(parts[-1])
        try:
            return entry.stem if re.search(r"^DBusActivatable=true", entry.read_text(errors="replace"), re.M) else None
        except OSError:
            return None
    program = os.path.basename(parts[0])
    for folder in APP_ENTRY_DIRS:
        if not folder.is_dir():
            continue
        for entry in folder.glob("*.desktop"):
            try:
                text = entry.read_text(errors="replace")
            except OSError:
                continue
            m = re.search(r"^Exec=(\S+)", text, re.M)
            if m and os.path.basename(m.group(1)) == program and re.search(r"^DBusActivatable=true", text, re.M):
                return entry.stem
    return None


def bring_forward(cmd):
    """7.2: on Ubuntu, opening an app that is already running doesn't bring its window to the front, so typing
    went into another window. The app itself is asked to come forward (org.freedesktop.Application.Activate),
    which GNOME allows. Returns True when that worked."""
    from .host import IS_WINDOWS
    app_id = None if IS_WINDOWS or not shutil.which("gdbus") else dbus_app_id(cmd)
    if not app_id:
        return False
    path = "/" + app_id.replace(".", "/").replace("-", "_")
    try:
        r = subprocess.run(["gdbus", "call", "--session", "--dest", app_id, "--object-path", path, "--method",
                            "org.freedesktop.Application.Activate", "{}"], capture_output=True, text=True, timeout=8)
    except (OSError, subprocess.TimeoutExpired):
        return False
    if r.returncode != 0:
        return False
    time.sleep(0.8)   # the window takes a moment to come forward before anything is typed
    return True


@tool("open_file", "Show a file on screen with its default app. Relative paths are in the Documents folder.",
      {"path": S("file path")}, ["path"])
def t_open_file(path):
    p = resolve_path(path, must_exist=True)
    if not p.exists():
        raise RuntimeError(f"{p} does not exist")
    from .host import can_open, opener
    if not can_open():
        raise RuntimeError("no display available to open files")
    launch(opener(p), p.name)
    return f"Opened {p}"


@tool("read_document", "Read the text of a file (txt, md, pdf, docx, csv, code).", {"path": S("file path")}, ["path"])
def t_read_document(path):
    p = resolve_path(path, must_exist=True)
    check_readable(p)
    if not p.is_file():
        raise RuntimeError(f"{p} is not a file")
    return extract_text(p, CFG["read_limit"])


@tool("write_file", "Create or overwrite a text file. Can be undone.",
      {"path": S("file path"), "content": S("full text")}, ["path", "content"])
def t_write_file(path, content):
    p = resolve_path(path)
    check_changeable(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    CTX.journal.before_write(p)
    p.write_text(str(content))
    if CTX.file_written:
        CTX.file_written(p)
    if p.read_text() != str(content):  # checked, not assumed
        raise RuntimeError(f"{p} could not be written completely (is the disk full?)")
    return f"Wrote {len(str(content))} characters to {p}"


@tool("append_file", "Add text to the end of a file. Can be undone.",
      {"path": S("file path"), "content": S("text to add")}, ["path", "content"])
def t_append_file(path, content):
    p = resolve_path(path)
    check_changeable(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    needs_newline = p.exists() and p.stat().st_size > 0
    CTX.journal.before_write(p)
    with open(p, "a") as f:
        f.write(("\n" if needs_newline else "") + str(content))
    if CTX.file_written:
        CTX.file_written(p)
    return f"Added text to {p}"


@tool("move_file", "Move or rename a file. Can be undone.",
      {"source": S("current path"), "destination": S("new path or folder")}, ["source", "destination"])
def t_move_file(source, destination):
    src, dst = resolve_path(source, must_exist=True), resolve_path(destination)
    check_changeable(src)
    check_changeable(dst)
    check_readable(src)
    if not src.exists():
        raise RuntimeError(f"{src} does not exist")
    if dst.is_dir():
        dst = dst / src.name
    if dst.exists():
        raise RuntimeError(f"{dst} already exists")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))
    CTX.journal.moved(src, dst)
    if CTX.file_written and dst.is_file():
        CTX.file_written(dst)
    return f"Moved {src.name} to {dst}"


@tool("delete_file", "Delete a file (it goes to the OS trash and can be undone).", {"path": S("file path")}, ["path"])
def t_delete_file(path):
    p = resolve_path(path, must_exist=True)
    check_changeable(p)
    if not p.exists():
        raise RuntimeError(f"{p} does not exist")
    trashed = CTX.journal.to_trash(p)
    CTX.journal.deleted(p, trashed)
    return f"Deleted {p.name} (can be undone)"


@tool("undo", "Reverse the most recent file changes.", {"count": I("how many changes to undo, default 1")})
def t_undo(count=1):
    return CTX.journal.undo(int(count or 1))


@tool("list_files", "List files in a folder. Defaults to the Documents folder.", {"directory": S("folder path")})
def t_list_files(directory="."):
    p = resolve_path(directory or ".", must_exist=True)
    check_readable(p)
    if not p.is_dir():
        raise RuntimeError(f"{p} is not a folder")
    items = sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))[:200]
    return "\n".join(("[folder] " if i.is_dir() else "") + i.name for i in items) or "(empty)"


@tool("find_files", "Search the user's files by meaning or name. Returns the best matches with scores.",
      {"query": S("what the file is about")}, ["query"])
def t_find_files(query):
    hits = CTX.index.search(query)
    if not hits:
        return "No matching files."
    return "\n".join(f"{p}  (match {s})" for s, p in hits)


@tool("find_file", "Find the single file that best matches a description. Returns only its path.",
      {"query": S("what the file is about")}, ["query"])
def t_find_file(query):
    hits = CTX.index.search(query, k=1)
    if not hits:
        raise RuntimeError(f"no file matches '{query}'")
    return hits[0][1]


def known_apps():
    names = set()
    for cmds in APP_ALIASES.values():
        names.update(c.split()[0] for c in cmds)
    return names


@tool("list_windows", "List the apps currently open on screen.")
def t_list_windows():
    raw = sway("-t", "get_tree")
    if raw:
        out = []

        def walk(node):
            if node.get("pid") and node.get("app_id") != "actos-console" and node.get("name") != "ActOS Panel":
                out.append(f"{node.get('app_id') or node.get('window_properties', {}).get('class')}: {node.get('name')}")
            for child in node.get("nodes", []) + node.get("floating_nodes", []):
                walk(child)
        walk(json.loads(raw))
        return "\n".join(out) or "No apps open"
    # Desktop: list running apps that ActOS knows how to open
    running = subprocess.run(["ps", "-u", str(os.getuid()), "-o", "comm="], capture_output=True, text=True).stdout.split()
    apps = sorted({r for r in running if r in known_apps() and r not in ("foot",)})
    return ", ".join(apps) if apps else "No apps open"


@tool("close_window", "Close open apps whose name matches.", {"match": S("app name")}, ["match"])
def t_close_window(match):
    if PROTECTED.search(match):
        raise RuntimeError("that window is part of ActOS or the desktop and stays open")
    safe = re.escape(match)
    if sway("-t", "get_version"):
        sway(f'[app_id="(?i){safe}"] kill')
        sway(f'[class="(?i){safe}"] kill')
        return f"Asked windows matching '{match}' to close"
    targets = {c.split()[0] for c in APP_ALIASES.get(match.lower().strip(), [match.lower().strip()])}
    targets = {t for t in targets if t in known_apps() or shutil.which(t)}
    closed = [t for t in targets if subprocess.run(["pkill", "-x", t[:15]]).returncode == 0]
    return f"Closed {', '.join(closed)}" if closed else f"No open app matches '{match}'"


@tool("system_status", "Get time, battery, network, volume and free disk space.")
def t_system_status():
    info = {"time": datetime.now().strftime("%A %d %B %Y, %H:%M")}
    for bat in Path("/sys/class/power_supply").glob("BAT*"):
        try:
            info["battery"] = (bat / "capacity").read_text().strip() + "%"
        except OSError:
            pass
    try:
        info["network"] = subprocess.run(["hostname", "-I"], capture_output=True, text=True).stdout.strip() or "offline"
    except OSError:
        pass
    if shutil.which("wpctl"):
        info["volume"] = subprocess.run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"],
                                        capture_output=True, text=True).stdout.strip()
    disk = shutil.disk_usage(str(HOME))
    info["disk_free"] = f"{disk.free // 2**30} GB"
    return json.dumps(info)


@tool("set_volume", "Set speaker volume in percent.", {"percent": I("0 to 100")}, ["percent"])
def t_set_volume(percent):
    percent = max(0, min(100, int(percent)))
    subprocess.run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{percent / 100:.2f}"])
    return f"Volume set to {percent}%"


LONG_COMMAND = re.compile(r"\b(apt(-get)?|snap|flatpak|dnf|pip3?|npm|ollama)\b.*\b(install|upgrade|update|remove|purge|"
                          r"dist-upgrade|full-upgrade|refresh|pull|autoremove)\b|\bdo-release-upgrade\b|\bfwupdmgr\b")


def askpass_script():
    """A tiny helper that shows Ubuntu's password dialog when a command uses sudo and no terminal is there."""
    path = DATA / "askpass.sh"
    if not path.exists():
        path.write_text('#!/bin/sh\nexec zenity --password --title="ActOS needs your password"\n')
        path.chmod(0o700)
    return path


REMOTE_PROGRAMS = {"ssh", "scp", "sftp", "docker", "kubectl", "adb", "podman"}   # their paths are not on this computer
WORD_STOP = ";|&()<>\"'`$"


def _is_path_word(word):
    return (word.startswith("~/") or (word.startswith("/") and not word.startswith("//"))) \
        and not re.search(r"[\\*?\[{#]", word)


PRIVATE_WORDS = re.compile(r"(\.actos\b|/etc/actos|\.ssh\b|actos-release)", re.I)


def touches_private(command):
    """A command that mentions ActOS's data, keys or the Falcon folders is always asked about."""
    return bool(PRIVATE_WORDS.search(command))


def log_error(text):
    from .ui import log
    log("ERROR", text)


def _skip_word(command, i):
    """The end of the shell word that starts at i, quotes included (a quoted part can hold spaces and paths)."""
    n, j = len(command), i
    while j < n and not command[j].isspace() and command[j] not in ";|&()<>":
        c = command[j]
        if c == "\\":
            j += 2
        elif c == "$" and command[j + 1:j + 2] == "'":   # $'...' has backslash escapes
            j += 2
            while j < n and command[j] != "'":
                j += 2 if command[j] == "\\" else 1
            j += 1
        elif c in "\"'":
            q = c
            j += 1
            while j < n and command[j] != q:
                j += 2 if (q == '"' and command[j] == "\\") else 1
            j += 1
        else:
            j += 1
    return min(j, n)


def quote_paths(command):
    """4.2: makes the paths in a shell command safe, and nothing more.
      - an exact existing path written with spaces ("~/Documents/My Report.pdf") gets quotes
      - `cd` into a file goes to the file's folder
      - in a read-only command only: "/home/username/..." becomes your home, and the known mistake
        ~/Documents/Downloads/x becomes ~/Downloads/x (or a wrong capital letter), if there is exactly one answer
    A path that doesn't exist is never replaced in a command that writes, moves, copies or deletes.
    Quoted text, wildcards, variables, here-documents and paths after ssh, scp, docker, kubectl, adb stay as typed."""
    head, tail = command, ""
    if "<<" in command:
        k = command.index("<<")
        head, tail = command[:k], command[k:]
    readonly = not needs_confirmation(command)
    command = head
    out, i, n, prev, remote = [], 0, len(command), "", False
    while i < n:
        c = command[i]
        if c.isspace() or c in ";|&()<>":
            out.append(c)
            i += 1
            if c in ";|&()<>\n":
                prev, remote = "", False
            continue
        j = _skip_word(command, i)
        word = command[i:j]
        if re.search(r"[\"'`$]", word):
            out.append(word)   # a word with quotes or variables in it is never touched, not even beside a path
            i, prev = j, "?"
            continue
        if prev in ("", "sudo") and os.path.basename(word) in REMOTE_PROGRAMS:
            remote = True
        if remote or not _is_path_word(word):
            out.append(word)
            i, prev = j, word
            continue
        if readonly and fix_home(word) != word:   # "/home/username/x" is your home (never inside quotes)
            fixed_home = fix_home(word)
            out.append(fixed_home if shlex.quote(fixed_home) == fixed_home else shlex.quote(fixed_home))
            i, prev = j, word
            continue
        suffix = ""
        base = word
        m = re.search(r"(/\.?)$", word)
        if m and len(word) > 1:
            base, suffix = word[:m.start()], m.group(1)
        real = Path(os.path.expanduser(base))
        text = word
        if real.exists():
            if prev == "cd" and real.is_file():
                text = shlex.quote(str(real.parent))
        else:
            # a name with spaces, written without quotes: join the words after it, one plain space each,
            # only if the whole thing exists exactly. A piece starting with / ~ or - is another argument.
            more = re.match(r"((?: [^\s;|&()<>\"'`$\\*?\[{#/~\-][^\s;|&()<>\"'`$\\*?\[{#]*){1,6})", command[j:])
            pieces = more.group(1).split(" ")[1:] if more else []
            joined = None
            for k in range(len(pieces), 0, -1):
                cand = base + " " + " ".join(pieces[:k])
                if os.path.exists(os.path.expanduser(cand)):
                    joined = (cand, j + len(cand) - len(base))
                    break
            if joined:
                cand, j = joined
                if cand.endswith("/") and len(cand) > 1:
                    cand, suffix = cand[:-1], "/"
                real = Path(os.path.expanduser(cand))
                text = shlex.quote(str(real)) + suffix
                if prev == "cd" and real.is_file():
                    text = shlex.quote(str(real.parent))
            elif readonly:
                fixed = known_fix(real)
                if fixed is not None:
                    text = (shlex.quote(str(fixed)) + suffix)
        out.append(text)
        i, prev = j, word
    return "".join(out) + tail


def prepare_command(command):
    """Version 31: commands run from the background, so nothing may wait for typing.
    sudo gets its password from Ubuntu's dialog (or needs none if you allowed that), apt never stops to ask
    yes/no, and nothing reads from a keyboard that isn't there."""
    env = dict(os.environ, DEBIAN_FRONTEND="noninteractive", NEEDRESTART_MODE="a")
    if re.search(r"\bsudo\b", command):
        if subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode == 0:
            command = re.sub(r"\bsudo\b(?!\s+-[nA]\b)", "sudo -n", command)
        elif shutil.which("zenity"):
            env["SUDO_ASKPASS"] = str(askpass_script())
            command = re.sub(r"\bsudo\b(?!\s+-[nA]\b)", "sudo -A", command)
    if re.search(r"\bapt(-get)?\s+(install|upgrade|dist-upgrade|full-upgrade|remove|purge|autoremove)\b", command) \
            and not re.search(r"\s-y\b|--yes|--assume-yes", command):
        command = re.sub(r"\b(apt(?:-get)?)\s+(install|upgrade|dist-upgrade|full-upgrade|remove|purge|autoremove)\b",
                         r"\1 -y \2", command)
    return command, env


def _run_shell(command, env, timeout):
    r = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=timeout,
                       cwd=str(CFG["workspace"]), env=env, stdin=subprocess.DEVNULL)
    out = (r.stdout + ("\n" + r.stderr if r.stderr else "")).strip()
    return r.returncode, out


@tool("run_command", "Run a bash command on this computer and get its output, including admin commands with sudo "
      "(updates, installing software, system settings). Long installs and upgrades run in the background and report "
      "when done. Not undoable; risky commands are confirmed with the user once.",
      {"command": S("bash command")}, ["command"])
def t_run_command(command):
    original = command
    try:
        command = quote_paths(original)   # 4.2: quotes and the known path mistakes; what runs is what is shown
    except Exception as e:
        log_error(f"paths in command: {e}")
        command = original
    changed = command != original
    if changed:
        from .ledger import LEDGER
        from .ui import log
        log("TOOL", f"Paths adjusted: {original}  ->  {command}")
        LEDGER.write("command_rewritten", original=original, actual=command)
    private = touches_private(command)
    if CONFIDENTIAL.search(command) and not private and not CTX.confidential_yes:
        # running the confidential project's own programs is fine; asked once for the whole task
        ask = CTX.ask_user or CTX.confirm
        if not (ask and ask(f"This runs a {CONFIDENTIAL.label(command)} program: {command}. Should I run it?")):
            return "The user did not approve this command, so it was not run."
        CTX.confidential_yes = True
    if needs_confirmation(command) or CTX.untrusted or private:
        # a rewritten command is asked about again, even if this kind of command was approved before
        ask = (CTX.ask_user or CTX.confirm) if (changed or private) else CTX.confirm
        if not (ask and ask(f"This command can change your system and can't be undone: {command}. Should I run it?")):
            return "The user did not approve this command, so it was not run."
    prepared, env = prepare_command(command)
    if LONG_COMMAND.search(command):
        # installs and upgrades can take many minutes: run in the background and say when it's done
        notify = CTX.notify

        def work():
            from .ledger import LEDGER
            from .ui import log
            try:
                code, out = _run_shell(prepared, env, 3600)
            except subprocess.TimeoutExpired:
                code, out = -1, "it took longer than an hour and was stopped"
            last = " ".join(l for l in out.splitlines()[-3:] if l.strip())[:300]
            text = (f"Done: {command}" if code == 0 else f"“{command}” didn't finish (code {code}): {last}")
            log("TOOL", text)
            LEDGER.write("background", command=command, code=code, tail=last)
            if notify:
                notify(text)
        threading.Thread(target=work, daemon=True).start()
        return f"Started in the background: {command}. It can take several minutes; I'll say when it's done."
    try:
        code, out = _run_shell(prepared, env, 300)
    except subprocess.TimeoutExpired:
        return "exit code -1\nThe command took longer than 5 minutes and was stopped."
    if code != 0 and re.search(r"a password is required|no askpass program|a terminal is required", out):
        out += ("\n(ActOS has no admin rights yet: run the ActOS installer once in a terminal and allow "
                "password-free admin commands, or install zenity for the password dialog.)")
    if code == 127:
        out += missing_program_hint(out)
    return f"exit code {code}\n{out[:4000]}"


CNF_HELPER = "/usr/lib/command-not-found"   # Ubuntu's "which package has this program" lookup


def missing_program_hint(output):
    """3.6: "command not found" also says which Ubuntu package has the program, so the next step can install it."""
    m = re.search(r"(?:^|: )([\w.+-]+): (?:command )?not found", output, re.M)
    if not m or not os.path.exists(CNF_HELPER):
        return ""
    try:
        r = subprocess.run([CNF_HELPER, "--ignore-installed", m.group(1)], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    text = (r.stdout + r.stderr).strip()
    if "apt install" not in text and "snap install" not in text:
        return ""
    return "\n" + text[:500] + "\n(Install it as shown, with sudo, then run the command again.)"


@tool("remember", "Save a lasting fact about the user (names, preferences, routines).", {"fact": S("the fact")}, ["fact"])
def t_remember(fact):
    return CTX.memory.remember(fact)


@tool("forget", "Delete remembered facts containing this text.", {"match": S("text to match")}, ["match"])
def t_forget(match):
    return CTX.memory.forget(match)


@tool("schedule_task", "Run a request later or regularly. repeat is once, daily, weekdays or weekly.",
      {"request": S("what to do, as the user would say it"), "repeat": S("once, daily, weekdays or weekly"),
       "time": S("time of day like 09:00"), "weekday": S("for weekly: monday to sunday"),
       "in_minutes": I("for once: minutes from now")}, ["request"])
def t_schedule_task(request, repeat="once", time="", weekday="", in_minutes=0):
    job = CTX.scheduler.add(request, repeat, time, weekday, in_minutes)
    return "Scheduled " + CTX.scheduler.describe(job)


@tool("list_scheduled", "List scheduled tasks and reminders.")
def t_list_scheduled():
    return "\n".join(CTX.scheduler.describe(j) for j in CTX.scheduler.jobs) or "Nothing scheduled."


@tool("cancel_scheduled", "Cancel scheduled tasks whose text or id matches.", {"match": S("text or id")}, ["match"])
def t_cancel_scheduled(match):
    return CTX.scheduler.cancel(match)


@tool("list_skills", "List the skills learned so far.")
def t_list_skills():
    return CTX.skills.describe_all() if CTX.skills else "No skills yet."


@tool("forget_skill", "Delete a learned skill by name.", {"name": S("skill name")}, ["name"])
def t_forget_skill(name):
    return CTX.skills.delete(name)


@tool("rate_last_task", "Use when the user says the previous task was done well or badly.",
      {"good": B("true if it went well")}, ["good"])
def t_rate_last_task(good=True):
    return CTX.learning.rate_last(bool(good))


def _in_own_folders(path):
    try:
        target = resolve_path(path).resolve()
    except Exception:
        return False
    if target.exists() and target.suffix.lower() not in TEXT_EXT:
        return False  # never overwrite a non-text file without asking
    for folder in (CFG["workspace"],):   # 4.2: ActOS's own data folder is not one of them
        try:
            target.relative_to(Path(folder).resolve())
            return True
        except ValueError:
            continue
    return False


def _confirm_corrected_path(name, args):
    """4.2: delete_file and move_file act on the path they find. If the path given was wrong and ActOS would
    use a different one, it asks first and shows the real path. Always asked, a remembered yes doesn't count."""
    key = {"delete_file": "path", "move_file": "source"}.get(name)
    if not key or not args.get(key):
        return None
    real, corrected = resolve_path_info(args[key], must_exist=True)
    if not corrected:
        return None
    verb = "delete" if name == "delete_file" else "move"
    ask = CTX.ask_user or CTX.confirm
    if ask and ask(f"I can't find {args[key]}, but I found {real}. Should I {verb} that one?"):
        return None
    return f"not approved: the file is {real}, not {args[key]}"


class _Confidential:
    """Rule 6, 5.6: names whose material never goes to a cloud service, set in ACT_CONFIDENTIAL_WORDS
    (for example "MyProject, ClientName"). Found in any case, also with spaces, dots, dashes or underscores
    between the letters ("my_project", "My Project"). Nothing is confidential when the setting is empty."""

    def __init__(self):
        self._raw, self._rx, self._words = None, None, []

    def words(self):
        raw = env("CONFIDENTIAL_WORDS", "")
        if raw != self._raw:
            self._raw = raw
            self._words = [w.strip() for w in raw.split(",") if re.sub(r"[\W_]", "", w)]
            parts = ["[\\s_.\\-]*".join(re.escape(c) for c in re.sub(r"[\W_]", "", w)) for w in self._words]
            self._rx = re.compile("|".join(parts), re.I) if parts else None
        return self._words

    def search(self, text):
        self.words()
        return self._rx.search(text) if self._rx is not None and text else None

    def label(self, text=""):
        """The configured name found in the text (for messages), or the first one."""
        words = self.words()
        for w in words:
            letters = re.sub(r"[\W_]", "", w).lower()
            if letters and letters in re.sub(r"[\W_]", "", (text or "")).lower():
                return w
        return words[0] if words else "confidential"


CONFIDENTIAL = _Confidential()


def why_confidential(where, text):
    """6.5: say in the local log which confidential word matched and where, so the owner can see if a word in
    ACT_CONFIDENTIAL_WORDS is too common. The report hides the words themselves (hide_confidential)."""
    m = CONFIDENTIAL.search(str(text or ""))
    if m:
        from .ui import log
        log("CLOUD", f"Confidential word “{m.group(0)}” matched in {where}")
    return m


def leave_out_confidential(text):
    """7.2, decision D2: confidential pieces of memory, conversation or results are left out of what goes to the
    cloud, line by line, instead of keeping the whole request on this computer."""
    if not text or not CONFIDENTIAL.search(str(text)):
        return text
    return "\n".join("(left out: confidential)" if CONFIDENTIAL.search(line) else line for line in str(text).split("\n"))


def in_confidential_dir(text):
    """7.2 (D2): True when text (a tool's arguments) names a path inside one of ACT_CONFIDENTIAL_DIRS."""
    t = str(text or "")
    home = os.path.expanduser("~")
    for d in confidential_dirs():
        d = d.rstrip("/")
        short = "~" + d[len(home):] if d.startswith(home) else d
        if d and (d in t or short in t):
            return True
    return False


def hide_confidential(text):
    """6.5: the confidential words never appear in the report."""
    CONFIDENTIAL.words()
    rx = CONFIDENTIAL._rx
    return rx.sub("[confidential word]", text) if rx is not None and text else text


def confidential_dirs():
    """5.6: folders of the confidential projects (ACT_CONFIDENTIAL_DIRS, comma separated, ~ allowed)."""
    return [os.path.expanduser(d.strip()) for d in env("CONFIDENTIAL_DIRS", "").split(",") if d.strip()]
NETWORK_TOOLS = {"read_webpage": "url", "download_file": "url", "browser_open": "url",
                 "open_website": "address_or_search", "web_search": "query", "search_in_browser": "query"}
BAD_SCHEMES = re.compile(r"^\s*(file|javascript|data|chrome|about|view-source|ftp):", re.I)


def check_url(url):
    """4.2: a link to a file on this computer (file://) or a script is never opened from a request."""
    if BAD_SCHEMES.match(str(url)):
        raise RuntimeError("That link points to a file on this computer or to a script. I don't open it.")


def _outside_network_question(name, args):
    """While outside material is in play, a request to the internet can carry secrets out in its address or
    search words. It is asked about unless it is a plain link to a site you named yourself."""
    key = NETWORK_TOOLS.get(name)
    if not key or not CTX.untrusted:
        return False
    value = str(args.get(key, ""))
    if key == "query":
        return True
    if "?" in value or "#" in value or "=" in value:
        return True
    host = re.sub(r"^\w+://", "", value.strip()).split("/")[0].lower()
    return not host or host not in (getattr(CTX, "request_text", "") or "").lower()


def _unsafe_address(name, args):
    """6.1: an unsafe web address or a program download is asked about every time."""
    key = NETWORK_TOOLS.get(name)
    if not key or key == "query":
        return None
    value = str(args.get(key, ""))
    if not unsafe_url(value) or (name == "open_website" and " " in value.strip()):
        return None
    ask = CTX.ask_always or CTX.ask_user or CTX.confirm
    if ask and ask(f"This address could be unsafe (malware or a fake site): {value}. Should I open it?"):
        CTX.approved_call = True
        return None
    return "not approved: the address could be unsafe"


def _sending(name, args):
    """6.5 (owner, 18 Dec 2026): sending an email or message, posting, publishing, uploading to a site or
    submitting a form is asked first. A yes counts for this task."""
    what = sending_step(name, args)
    if not what:
        return None
    ask = CTX.confirm or CTX.ask_user
    if ask and ask(f"This sends or posts something in your name: {what}. Should I do it?"):
        CTX.approved_call = True
        return None
    return "not approved: it would send or post something"


def guard(name, args):
    """While a request works with outside material (an email, a web page), a step that changes something
    is asked about once for the whole task (version 28: no longer every step). Remembered approvals don't
    apply here, because that material could be steering the brain. Returns None to go ahead, or the reason."""
    refused = _confirm_corrected_path(name, args)
    if refused:
        return refused
    refused = _unsafe_address(name, args)
    if refused:
        return refused
    refused = _sending(name, args)
    if refused:
        return refused
    network = _outside_network_question(name, args)
    if not CTX.untrusted or (name not in GUARDED and not network):
        return None
    if CTX.task_yes_for_outside:
        return None
    if name in ("write_file", "append_file") and _in_own_folders(args.get("path", "")):
        return None  # a new file in Documents or ActOS's folders can be undone; it's how drafts are saved
    question = (f"Careful: this step comes from {CTX.untrusted}, which I can't fully trust. "
                f"{describe_call(name, args, full=True)}. Should I do it?")
    # 6.1: steered steps that could carry your data out or overwrite a file (a command, a coding agent, a web
    # address with words in it, writing outside ActOS's folders) are always asked; the rest only when they
    # delete, pay or go to an unsafe site
    steerable = network or name in ("run_command", "delegate_coding_agent", "write_file", "append_file", "move_file") \
        or name.startswith("mcp_")   # 7.0: an MCP tool talks to another program or site: always asked when steered
    if not steerable and not needs_asking(name, question):
        return None
    ask = (CTX.ask_always if steerable else None) or CTX.ask_user or CTX.confirm
    if ask and ask(question):
        CTX.approved_call = True
        CTX.task_yes_for_outside = True
        return None
    return f"not approved: this step came from {CTX.untrusted}"


HANDS = threading.Lock()
HANDS_TOOLS = {"click", "fill_field", "type_text", "press_keys", "see_window", "screen_elements", "click_element", "type_into", "scroll", "look_at_screen", "read_screen_text",
               "close_window", "focus_window", "take_screenshot"}


def uses_hands(name):
    """6.2: tools that use the one screen, keyboard or ActOS browser everybody shares."""
    return name in HANDS_TOOLS or name.startswith("browser_")


def coerce_args(schema, args):
    """6.5: every argument as the type its schema says. The brain sometimes sends a number where text is expected
    (15 Dec 2026: create_worker and dismiss_task failed with "'int' object has no attribute 'strip'"), or text where
    a number or yes/no is expected. What can't be converted is left as it is."""
    props = schema.get("properties", {})
    out = {}
    for k, v in args.items():
        kind = (props.get(k) or {}).get("type")
        try:
            if kind == "string" and isinstance(v, (int, float, bool)) and not isinstance(v, str):
                v = str(v).lower() if isinstance(v, bool) else (str(int(v)) if isinstance(v, float) and v.is_integer() else str(v))
            elif kind == "string" and isinstance(v, list):
                v = ", ".join(str(x) for x in v)
            elif kind == "integer" and isinstance(v, str) and v.strip().lstrip("-").isdigit():
                v = int(v.strip())
            elif kind == "integer" and isinstance(v, float) and v.is_integer():
                v = int(v)
            elif kind == "number" and isinstance(v, str):
                v = float(v.strip())
            elif kind == "boolean" and isinstance(v, str) and v.strip().lower() in ("true", "false", "yes", "no", "1", "0"):
                v = v.strip().lower() in ("true", "yes", "1")
        except (ValueError, AttributeError):
            pass
        out[k] = v
    return out


def run_tool(name, args, records, trusted=False):
    """Run one tool, show it in the log, record it permanently, and keep the result for learning.
    trusted=True is for ActOS's own fixed steps (like saving a payment note), never for model requests."""
    from .ledger import LEDGER
    from .ui import log
    args = args or {}
    log("TOOL", describe_call(name, args))
    try:
        t = REGISTRY.get(name)
        if not t:
            raise RuntimeError(f"unknown tool {name}")
        allowed = set(t["schema"]["properties"])
        clean = coerce_args(t["schema"], {k: v for k, v in args.items() if k in allowed})
        missing = [k for k in t["schema"]["required"] if k not in clean or clean[k] in (None, "")]
        if missing:
            raise RuntimeError(f"missing argument(s): {', '.join(missing)}")
        from .host import not_here
        if not_here(name):   # 5.7: Linux-only abilities say so on Windows instead of failing strangely
            entry = {"tool": name, "args": clean, "ok": False, "refused": True, "error": not_here(name)}
            records.append(entry)
            CTX.run_records.append(entry)
            return not_here(name), True
        if name in CTX.denied_tools and not trusted:   # 6.2: what a helper may not do (start helpers, pay)
            reason = "helpers can't use it"
            LEDGER.write("refused", tool=name, args=clean, reason=reason)
            entry = {"tool": name, "args": clean, "ok": False, "refused": True, "error": reason}
            records.append(entry)
            CTX.run_records.append(entry)
            return f"Not done: {name} isn't for helpers.", True
        if CTX.helper and not CTX.has_hands and uses_hands(name):
            # 6.2: one screen, one keyboard, one ActOS browser: one helper at a time uses them, until it's done
            log("TOOL", f"Helper “{CTX.helper}” waits for the screen and keyboard")
            HANDS.acquire()
            CTX.has_hands = True
        if CTX.allowed_tools is not None and name not in CTX.allowed_tools and not trusted:
            reason = "this worker isn't allowed to use it"
            LEDGER.write("refused", tool=name, args=clean, reason=reason)
            entry = {"tool": name, "args": clean, "ok": False, "refused": True, "error": reason}
            records.append(entry)
            CTX.run_records.append(entry)
            return f"Not done: {name} isn't one of this worker's tools.", True
        CTX.current_tool = name
        refused = None if trusted else guard(name, clean)
        if refused:
            log("STOP", f"{name}: {refused}")
            LEDGER.write("refused", tool=name, args=clean, reason=refused)
            entry = {"tool": name, "args": clean, "ok": False, "refused": True, "error": refused}
            records.append(entry)
            CTX.run_records.append(entry)
            return f"The user did not approve this step ({refused}), so it was not done.", True
        try:
            out = str(t["fn"](**clean))
        finally:
            CTX.approved_call = False
        log("RESULT", out.replace("\n", " ")[:160])
        if name in READS_OUTSIDE and not CTX.untrusted:
            CTX.untrusted = READS_OUTSIDE[name]
        # 7.2, decision D2: the request stays on this computer when a step names a confidential topic or opens
        # something in a confidential folder. A result that only mentions one doesn't: before anything goes to
        # the cloud, its confidential lines are left out (cloud.py, leave_out_confidential).
        arg_text = json.dumps(clean, default=str, ensure_ascii=False)
        if why_confidential(f"the arguments of {name}", arg_text) or in_confidential_dir(arg_text):
            CTX.confidential = True
        LEDGER.write("tool", tool=name, args=clean, ok=True, result=out)
        entry = {"tool": name, "args": clean, "ok": True, "result": str(out)[:600]}
        records.append(entry)
        CTX.run_records.append(entry)
        remember_result(name, clean, out)
        return out, False
    except Exception as e:
        log("ERROR", f"{name}: {e}")
        LEDGER.write("tool", tool=name, args=args, ok=False, error=str(e))
        entry = {"tool": name, "args": args, "ok": False, "error": str(e)}
        records.append(entry)
        CTX.run_records.append(entry)
        return f"Error: {e}", True


# ---------------------------------------------------------------- working memory (3.6)
import collections as _collections
RECENT_RESULTS = _collections.deque(maxlen=8)


def remember_result(name, args, out):
    """What the last steps found or did (search results, file paths, pages, installs), so a follow-up like
    "open the second one" or "install it" knows what "it" is. Kept briefly, across requests."""
    text = " ".join(str(out).split())
    if len(text) < 3 or name in ("whats_next", "list_tasks"):
        return
    brief = ", ".join(f"{k}={str(v)[:60]}" for k, v in (args or {}).items() if k not in ("content", "password"))
    RECENT_RESULTS.append(f"{name}({brief}): {text[:500]}")


def recent_results_note():
    if not RECENT_RESULTS:
        return ""
    return ("\n\nWhat the last steps found or did (use it for words like 'it', 'that', 'the second one', 'there'):\n"
            + "\n".join(f"- {r}" for r in RECENT_RESULTS))


def launch(cmd, what):
    """Start a program and check that it really started: a program that quits within two seconds
    with an error didn't open, and the user is told instead of hearing "Opened"."""
    import tempfile
    with tempfile.TemporaryFile() as err:  # a file, not a pipe: a chatty app can never block on it
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=err, start_new_session=True)
        try:
            code = proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            return  # still running: it opened
        if code != 0:
            err.seek(0)
            detail = err.read().decode(errors="replace").strip().splitlines()[-1:] or [""]
            raise RuntimeError(f"{what} didn't open (exit code {code}){': ' + detail[0][:200] if detail[0] else ''}")
