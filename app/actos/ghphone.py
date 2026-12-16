"""5.3: your tasks on the phone from anywhere, through your own GitHub account. No app, no Tailscale.

How it works
- Two repositories in your GitHub account: "actos-phone" (public, only the phone page's code, served by GitHub Pages)
  and "actos-phone-data" (private, your data).
- Every half minute ActOS writes your task list to actos-phone-data, locked with AES-256-GCM. GitHub only ever sees
  scrambled text. The state lives on its own branch that is replaced each time, so no history piles up.
- The phone page reads it and unlocks it in the phone's browser. What you type or tick on the phone goes the
  other way, also locked, into the inbox folder; ActOS reads it, acts and deletes it.
- The key and the access pass reach the phone only through the QR code on this computer's screen.

Safety limits
- Messages from the phone may only add a task, tick one off, put one back, or ask about your tasks. They never run
  a program or control this computer, whatever they say, so a lost phone or a copied QR code can't do more.
- The access pass works only for those two repositories. "New QR code" makes a new key; old phones stop working.
- Each hour ActOS checks that the phone page on GitHub is still exactly its own and puts it back if not.
"""
import base64
import hashlib
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from engine.config import DATA
from engine.ui import log

API = "https://api.github.com"
DATA_REPO, PAGE_REPO = "actos-phone-data", "actos-phone"
STATE_BRANCH, STATE_FILE, INBOX = "state", "state.enc", "inbox"
PAGE = Path(__file__).resolve().parent.parent / "web" / "phone.html"
EVERY = 30            # seconds between checks
HEARTBEAT = 300       # the state is written at least this often, so the phone knows the laptop is on
PAGE_CHECK = 3600     # the phone page is checked this often
MAX_MESSAGES = 10     # phone messages handled per check
MESSAGE_DAYS = 7      # older phone messages are thrown away unread
CHAT_KEEP = 40

_lock = threading.Lock()
_mem = {"at": 0.0, "pushed": "", "pushed_at": 0.0, "page_at": 0.0, "error": "", "synced": "", "running": False}


def _file():
    return DATA / "github-phone.json"


def load():
    try:
        return json.loads(_file().read_text())
    except (OSError, ValueError):
        return {}


def save(cfg):
    path = _file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)   # holds the access pass and the key
    with os.fdopen(fd, "w") as f:
        json.dump(cfg, f)
    os.replace(tmp, path)


def enabled():
    cfg = load()
    return bool(cfg.get("on") and cfg.get("token") and cfg.get("key") and cfg.get("owner"))


# ------------------------------------------------------------------ the lock (AES-256-GCM, same as the phone page)
def new_key():
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode()


def _key_bytes(key):
    return base64.urlsafe_b64decode(key + "=" * (-len(key) % 4))


def encrypt(key, obj):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce = secrets.token_bytes(12)
    data = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()
    return base64.b64encode(nonce + AESGCM(_key_bytes(key)).encrypt(nonce, data, None)).decode()


def decrypt(key, text):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    raw = base64.b64decode(text.strip())
    return json.loads(AESGCM(_key_bytes(key)).decrypt(raw[:12], raw[12:], None).decode())


# ------------------------------------------------------------------ GitHub
class GitHubError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _api(method, path, token, body=None, timeout=20):
    """One GitHub API call. Returns the answer as JSON ({} when empty). Raises GitHubError."""
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                                          "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "ActOS"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as e:
        try:
            message = json.loads(e.read() or b"{}").get("message", "")
        except ValueError:
            message = ""
        raise GitHubError(e.code, message or e.reason) from None
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        raise GitHubError(0, f"GitHub can't be reached ({getattr(e, 'reason', e)})") from None


def _page_live(url, timeout=10):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method="HEAD", headers={"User-Agent": "ActOS"}),
                                    timeout=timeout) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError, TimeoutError):
        return False


def blob_sha(data):
    """Git's own name for a file's content, to compare the phone page on GitHub with ours without downloading it."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def page_url(owner):
    return f"https://{owner.lower()}.github.io/{PAGE_REPO}/"


def links(owner=""):
    """The setup links (GitHub fills in the names when opened)."""
    return {"signup": "https://github.com/signup",
            "data_repo": f"https://github.com/new?name={DATA_REPO}&visibility=private",
            "page_repo": f"https://github.com/new?name={PAGE_REPO}&visibility=public",
            "token": "https://github.com/settings/personal-access-tokens/new",
            "tokens": "https://github.com/settings/personal-access-tokens",
            "pages": f"https://github.com/{owner}/{PAGE_REPO}/settings/pages" if owner else ""}


def _push_page(cfg, branch=None):
    """Put ActOS's phone page into the public repository as index.html (only when it differs)."""
    o, tok = cfg["owner"], cfg["token"]
    data = PAGE.read_bytes()
    branch = branch or cfg.get("page_branch") or "main"
    try:
        current = _api("GET", f"/repos/{o}/{PAGE_REPO}/contents/index.html?ref={branch}", tok)
        sha = current.get("sha", "")
    except GitHubError as e:
        if e.status != 404:
            raise
        sha = ""
    if sha == blob_sha(data):
        return False
    body = {"message": "ActOS phone page", "content": base64.b64encode(data).decode(), "branch": branch}
    if sha:
        body["sha"] = sha
    _api("PUT", f"/repos/{o}/{PAGE_REPO}/contents/index.html", tok, body)
    return True


def connect(token):
    """Check the access pass and both repositories, put the phone page on GitHub, switch on GitHub Pages, make a key.
    Returns (ok, message)."""
    token = (token or "").strip()
    if not token:
        return False, "Paste the access pass from GitHub first."
    try:
        owner = _api("GET", "/user", token).get("login", "")
    except GitHubError as e:
        return False, ("GitHub didn't accept this access pass. Copy it again, it starts with github_pat_."
                       if e.status in (401, 403) else str(e))
    if not owner:
        return False, "GitHub didn't say whose access pass this is."
    try:
        data_repo = _api("GET", f"/repos/{owner}/{DATA_REPO}", token)
    except GitHubError as e:
        return False, (f"I can't see the repository {DATA_REPO}. Create it (private) and give the access pass "
                       "access to it." if e.status == 404 else str(e))
    if not data_repo.get("private"):
        return False, f"{DATA_REPO} must be private. Change it in its Settings on GitHub, then try again."
    try:
        page_repo = _api("GET", f"/repos/{owner}/{PAGE_REPO}", token)
    except GitHubError as e:
        return False, (f"I can't see the repository {PAGE_REPO}. Create it (public) and give the access pass "
                       "access to it." if e.status == 404 else str(e))
    if page_repo.get("private"):
        return False, f"{PAGE_REPO} must be public: GitHub's free plan shows pages only from public repositories."
    for repo, info in ((DATA_REPO, data_repo), (PAGE_REPO, page_repo)):
        try:
            _api("GET", f"/repos/{owner}/{repo}/branches/{info.get('default_branch') or 'main'}", token)
        except GitHubError as e:
            if e.status == 404:
                return False, (f"{repo} is still empty. On GitHub open it and add a README file (\"Add a README\"), "
                               "then press Connect again.")
            return False, str(e)
    old = load()
    cfg = {"on": True, "owner": owner, "token": token, "key": old.get("key") if old.get("owner") == owner else "",
           "page_branch": page_repo.get("default_branch") or "main",
           "data_branch": data_repo.get("default_branch") or "main", "since": datetime.now().isoformat(timespec="seconds")}
    cfg["key"] = cfg["key"] or new_key()
    try:
        _push_page(cfg)
    except GitHubError as e:
        return False, (f"I can't write to {PAGE_REPO}. Give the access pass \"Contents: Read and write\" for it."
                       if e.status in (403, 404) else str(e))
    try:
        _api("POST", f"/repos/{owner}/{PAGE_REPO}/pages", token,
             {"source": {"branch": cfg["page_branch"], "path": "/"}})
        cfg["pages_note"] = ""
    except GitHubError as e:
        # 409: Pages is on already. Otherwise the pass may lack the Pages permission: the user switches it on once.
        cfg["pages_note"] = "" if e.status == 409 else "pages"
    save(cfg)
    _mem.update({"pushed": "", "pushed_at": 0.0, "page_at": time.time(), "error": ""})
    log("PHONE", f"GitHub phone link on for {owner}")
    if cfg["pages_note"]:
        return True, ("Connected. One step left on GitHub: open the actos-phone repository, Settings, Pages, and "
                      f"choose the branch {cfg['page_branch']}. Then scan the QR code.")
    return True, "Connected. Scan the QR code with your phone. The page can take a minute to appear the first time."


def new_qr():
    """A new key: phones with the old QR code can't read or send anything any more."""
    cfg = load()
    if not cfg.get("owner"):
        return False, "The GitHub phone link isn't set up."
    cfg["key"] = new_key()
    save(cfg)
    _mem["pushed"] = ""
    return True, ("New QR code made. Scan it on your phone. If a phone was lost, also delete the access pass on "
                  "GitHub and make a new one.")


def switch_off(forget=False):
    cfg = load()
    if forget:
        try:
            _file().unlink()
        except OSError:
            pass
    else:
        cfg["on"] = False
        save(cfg)
    log("PHONE", "GitHub phone link off")
    return True, "The GitHub phone link is off."


def qr_text():
    """What the QR code holds: the page address, and after # the owner, data repository, access pass and key.
    The part after # never leaves the phone: browsers don't send it to any server."""
    cfg = load()
    if not enabled():
        return ""
    secret = json.dumps({"o": cfg["owner"], "r": DATA_REPO, "b": cfg.get("data_branch", "main"),
                         "t": cfg["token"], "k": cfg["key"]}, separators=(",", ":"))
    return page_url(cfg["owner"]) + "#g=" + base64.urlsafe_b64encode(secret.encode()).rstrip(b"=").decode()


def status():
    cfg = load()
    owner = cfg.get("owner", "")
    return {"on": enabled(), "owner": owner, "page_url": page_url(owner) if owner else "",
            "pages_note": cfg.get("pages_note", ""), "synced": _mem["synced"], "error": _mem["error"],
            "links": links(owner)}


# ------------------------------------------------------------------ what the phone sees
def snapshot(app, now):
    """The phone's view: Today, the task list with sections and groups, and the phone chat."""
    tasks = []
    for task in app.task_sections(now) if hasattr(app, "task_sections") else []:
        tasks.append({k: task.get(k) for k in ("id", "title", "due", "overdue", "section", "group", "area", "minutes")})
    today = []
    try:
        today = [{"time": "" if e["all_day"] else e["start"].strftime("%H:%M"), "title": e["title"]}
                 for e in app.calendar.on_day(now) if e["all_day"] or e["end"] > now][:6]
    except Exception:
        today = []
    return {"tasks": tasks, "today": today, "chat": chat(app)[-CHAT_KEEP:]}


def chat(app):
    try:
        return json.loads(app.store.get_state("gh_chat") or "[]")
    except ValueError:
        return []


def _say(app, who, text):
    log_ = chat(app)
    log_.append({"who": who, "text": text[:1000], "time": datetime.now().strftime("%d.%m %H:%M")})
    app.store.set_state("gh_chat", json.dumps(log_[-CHAT_KEEP:], ensure_ascii=False))


# ------------------------------------------------------------------ what the phone sends
PHONE_PROMPT = """You help with a to-do list from the user's phone. You can do exactly one of three things:
add a task, mark one task done, or answer a question about the tasks. You can't do anything else; if the message
asks for something else (run, open, install, send, pay, change settings), answer that this works only on the computer.
Open tasks (id: title, due):
{tasks}
Today is {today}. Reply in the language of the message, in one or two short plain sentences."""
PHONE_SCHEMA = {"type": "object", "properties": {
    "action": {"type": "string", "enum": ["add", "done", "answer"]},
    "title": {"type": "string"}, "deadline": {"type": "string"},
    "task_id": {"type": "integer"}, "reply": {"type": "string"}}, "required": ["action", "reply"]}


def _open_lines(app, now):
    lines = []
    for task in app.task_sections(now):
        lines.append(f"{task['id']}: {task['title']}" + (f" (due {task['due']})" if task.get("due") else ""))
    return "\n".join(lines[:60]) or "(none)"


def phone_chat(app, text, now=None):
    """Handle a typed phone message. Only add, done or answer. Returns the reply, or None to try again later
    (the brain is busy)."""
    now = now or datetime.now()
    prompt = PHONE_PROMPT.format(tasks=_open_lines(app, now), today=now.strftime("%A %d %B %Y"))
    if getattr(app, "llm", None) is None:
        g = None
    else:
        g = app._llm_idle(lambda: app.llm.json(prompt, text[:500], PHONE_SCHEMA, num_predict=200))
        if g is None and app.brain.lock.locked():
            return None
    if not isinstance(g, dict) or g.get("action") not in ("add", "done", "answer"):
        g = {"action": "answer", "reply": ""} if text.rstrip().endswith("?") else {"action": "add", "title": text[:200]}
    action = g["action"]
    if action == "add":
        from .tools import natural_deadline
        title = (g.get("title") or text).strip()[:200]
        due = natural_deadline(g.get("deadline") or "", now) if g.get("deadline") else ""
        task_id, created = app.store.add_task(title, source="phone", deadline=due, effort_min=30, importance=3,
                                              who="user", category="personal", action=title, announced=0)
        if not created:
            return f"That's already on your list: {title}."
        return f"Added: {title}" + (f", due {due.replace('T', ' ')[:16]}" if due else "") + "."
    if action == "done":
        open_ids = {task["id"] for task in app.task_sections(now)}
        try:
            task_id = int(g.get("task_id"))
        except (TypeError, ValueError):
            task_id = 0
        if task_id not in open_ids:
            return "I couldn't tell which task you mean. Tick it in the list instead."
        ok, title = app.tick_task(task_id, "done")
        return f"Done: {title}." if ok else title
    return (g.get("reply") or "").strip()[:600] or "I can't answer that right now. Try again in a minute."


def handle(app, message, now=None):
    """One message from the phone. Returns False when it should wait (the brain is busy)."""
    now = now or datetime.now()
    kind = message.get("type")
    if kind == "task":
        action = message.get("action")
        if action in ("done", "drop", "undo"):
            try:
                ok, title = app.tick_task(int(message.get("id", 0)), action)
            except (TypeError, ValueError):
                return True
            if ok:
                log("PHONE", f"From the phone: {action} {title}")
        return True
    if kind == "chat":
        text = str(message.get("text", "")).strip()[:500]
        if not text:
            return True
        reply = phone_chat(app, text, now)
        if reply is None:
            return False
        _say(app, "you", text)
        _say(app, "actos", reply)
        log("PHONE", f"From the phone: “{text[:60]}” → {reply[:80]}")
        return True
    return True


def _inbox(app, cfg, now):
    o, r, tok, branch = cfg["owner"], DATA_REPO, cfg["token"], cfg.get("data_branch", "main")
    try:
        files = _api("GET", f"/repos/{o}/{r}/contents/{INBOX}?ref={branch}", tok)
    except GitHubError as e:
        if e.status == 404:
            return 0
        raise
    done = 0
    for f in sorted((f for f in files if isinstance(f, dict) and f.get("type") == "file"), key=lambda f: f["name"])[:MAX_MESSAGES]:
        keep = False
        try:
            raw = _api("GET", f"/repos/{o}/{r}/contents/{f['path']}?ref={branch}", tok)
            message = decrypt(cfg["key"], base64.b64decode(raw.get("content", "")).decode())
            sent = datetime.fromtimestamp(float(message.get("at", 0)) / 1000)
            if now - sent <= timedelta(days=MESSAGE_DAYS):
                keep = not handle(app, message, now)
        except GitHubError:
            raise
        except Exception:
            log("PHONE", "A phone message couldn't be unlocked (old QR code?); removed unread")
        if keep:
            break   # the brain is busy: this one and the rest wait for the next check, in order
        _api("DELETE", f"/repos/{o}/{r}/contents/{f['path']}", tok,
             {"message": "read", "sha": f["sha"], "branch": branch})
        done += 1
    return done


def _push_state(cfg, payload):
    """Replace the state branch with one new commit that holds only state.enc (no history piles up)."""
    o, r, tok = cfg["owner"], DATA_REPO, cfg["token"]
    tree = _api("POST", f"/repos/{o}/{r}/git/trees", tok,
                {"tree": [{"path": STATE_FILE, "mode": "100644", "type": "blob", "content": payload}]})
    commit = _api("POST", f"/repos/{o}/{r}/git/commits", tok, {"message": "state", "tree": tree["sha"], "parents": []})
    try:
        _api("PATCH", f"/repos/{o}/{r}/git/refs/heads/{STATE_BRANCH}", tok, {"sha": commit["sha"], "force": True})
    except GitHubError as e:
        if e.status not in (404, 422):
            raise
        _api("POST", f"/repos/{o}/{r}/git/refs", tok, {"ref": f"refs/heads/{STATE_BRANCH}", "sha": commit["sha"]})


def sync(app, now=None):
    """One round: read the phone's messages, then write the state if it changed (or for the heartbeat)."""
    cfg = load()
    if not enabled():
        return
    now = now or datetime.now()
    handled = _inbox(app, cfg, now)
    view = snapshot(app, now)
    digest = hashlib.sha256(json.dumps(view, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    if handled or digest != _mem["pushed"] or time.time() - _mem["pushed_at"] >= HEARTBEAT:
        view["updated"] = now.isoformat(timespec="seconds")
        _push_state(cfg, encrypt(cfg["key"], view))
        _mem.update({"pushed": digest, "pushed_at": time.time()})
    if time.time() - _mem["page_at"] >= PAGE_CHECK:
        _mem["page_at"] = time.time()
        if _push_page(cfg):
            log("PHONE", "The phone page on GitHub was different from ActOS's own; I put ActOS's page back")
    _mem["synced"] = now.strftime("%H:%M")


def tick(app, now=None):
    """Called by the background loop. Runs the round in its own thread, so GitHub never slows ActOS down."""
    if not enabled() or _mem["running"] or time.time() - _mem["at"] < EVERY:
        return
    net = getattr(app, "network", None)
    if net is not None and getattr(net, "state", "online") != "online":
        return
    _mem.update({"at": time.time(), "running": True})

    def run():
        try:
            with _lock:
                sync(app, now)
            _mem["error"] = ""
        except GitHubError as e:
            text = ("GitHub doesn't accept the access pass any more (expired or deleted). Make a new one and connect "
                    "again in Settings > Phone." if e.status == 401 else str(e))
            if text != _mem["error"]:
                log("PHONE", f"GitHub phone link: {text}")
            _mem["error"] = text
        except Exception as e:
            _mem["error"] = str(e)
            log("ERROR", f"GitHub phone link: {e}")
        finally:
            _mem["running"] = False
    threading.Thread(target=run, daemon=True, name="ghphone").start()
