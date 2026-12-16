"""Version 5.3: tasks on the phone from anywhere through the user's own GitHub, and the new phone page."""
import base64
import json
import stat
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from actos import ghphone, phone
from actos.calendar_ics import Calendar
from actos.core import ActOS
from actos.mail import Mail
from actos.sources import DocumentWatcher
from actos.store import Store

NOW = datetime(2026, 12, 16, 10, 0)
TOKEN = "github_pat_TESTONLY_abc123"
WEB = Path(__file__).resolve().parent.parent / "app" / "web"


# ------------------------------------------------------------------ a fake GitHub, in memory
class FakeGitHub:
    def __init__(self, owner="sam", data_private=True, page_private=False, empty=(), token=TOKEN, pages_status=201):
        self.owner, self.token, self.calls = owner, token, []
        self.repos = {ghphone.DATA_REPO: {"private": data_private, "default_branch": "main"},
                      ghphone.PAGE_REPO: {"private": page_private, "default_branch": "main"}}
        self.empty, self.pages_status = set(empty), pages_status
        self.files = {}          # (repo, path) -> (bytes, sha)
        self.refs = {}           # branch -> commit sha
        self.trees, self.commits = {}, {}
        self.n = 0

    def _sha(self):
        self.n += 1
        return f"{self.n:040x}"

    def put_file(self, repo, path, data):
        self.files[(repo, path)] = (data, ghphone.blob_sha(data))

    def state(self, key):
        tree = self.trees[self.commits[self.refs["state"]]["tree"]]
        return ghphone.decrypt(key, tree[ghphone.STATE_FILE])

    def __call__(self, method, path, token, body=None, timeout=20):
        self.calls.append((method, path, body))
        if token != self.token:
            raise ghphone.GitHubError(401, "Bad credentials")
        if path == "/user":
            return {"login": self.owner}
        parts = path.split("?")[0].split("/")
        repo = parts[3]
        if repo not in self.repos:
            raise ghphone.GitHubError(404, "Not Found")
        rest = "/".join(parts[4:])
        if rest == "":
            return dict(self.repos[repo])
        if rest.startswith("branches/"):
            if repo in self.empty:
                raise ghphone.GitHubError(404, "Branch not found")
            return {"name": "main"}
        if rest == "pages":
            if self.pages_status != 201:
                raise ghphone.GitHubError(self.pages_status, "no")
            return {}
        if rest.startswith("contents/"):
            fpath = rest[len("contents/"):]
            if method == "GET":
                if (repo, fpath) in self.files:
                    data, sha = self.files[(repo, fpath)]
                    return {"sha": sha, "content": base64.b64encode(data).decode(), "type": "file"}
                listing = [{"name": p.split("/")[-1], "path": p, "sha": s, "type": "file"}
                           for (r, p), (_, s) in sorted(self.files.items()) if r == repo and p.startswith(fpath + "/")]
                if listing:
                    return listing
                raise ghphone.GitHubError(404, "Not Found")
            if method == "PUT":
                if (repo, fpath) in self.files and body.get("sha") != self.files[(repo, fpath)][1]:
                    raise ghphone.GitHubError(409, "sha mismatch")
                self.put_file(repo, fpath, base64.b64decode(body["content"]))
                return {"content": {"sha": self.files[(repo, fpath)][1]}}
            if method == "DELETE":
                assert body["sha"] == self.files[(repo, fpath)][1]
                del self.files[(repo, fpath)]
                return {}
        if rest == "git/trees":
            sha = self._sha()
            self.trees[sha] = {e["path"]: e["content"] for e in body["tree"]}
            return {"sha": sha}
        if rest == "git/commits":
            sha = self._sha()
            self.commits[sha] = {"tree": body["tree"], "parents": body["parents"]}
            return {"sha": sha}
        if rest.startswith("git/refs/heads/") and method == "PATCH":
            branch = rest.split("/")[-1]
            if branch not in self.refs:
                raise ghphone.GitHubError(422, "Reference does not exist")
            self.refs[branch] = body["sha"]
            return {}
        if rest == "git/refs" and method == "POST":
            self.refs[body["ref"].split("/")[-1]] = body["sha"]
            return {}
        raise AssertionError(f"unexpected call {method} {path}")


@pytest.fixture
def gh(tmp_path, monkeypatch):
    fake = FakeGitHub()
    monkeypatch.setattr(ghphone, "_api", fake)
    monkeypatch.setattr(ghphone, "_file", lambda: tmp_path / "github-phone.json")
    monkeypatch.setattr(ghphone, "_mem", {"at": 0.0, "pushed": "", "pushed_at": 0.0, "page_at": 0.0, "error": "",
                                          "synced": "", "running": False})
    return fake


class Brain:
    lock = threading.Lock()
    llm = None


@pytest.fixture
def app(tmp_path):
    store = Store(tmp_path / "t.db")
    return ActOS(store, Calendar(""), Mail(), DocumentWatcher(store, ""), Brain())


def phone_message(fake, key, message, name=None, at=None):
    message = {**message, "at": (at or time.time()) * 1000}
    name = name or f"inbox/{int(time.time() * 1000)}-{fake.n}.enc"
    fake.n += 1
    fake.put_file(ghphone.DATA_REPO, name, ghphone.encrypt(key, message).encode())
    return name


def inbox(fake):
    return [p for (r, p) in fake.files if r == ghphone.DATA_REPO and p.startswith("inbox/")]


# ------------------------------------------------------------------ the lock
def test_encryption_round_trip_and_a_wrong_key_fails():
    key = ghphone.new_key()
    box = ghphone.encrypt(key, {"tasks": [{"title": "Pay rent"}]})
    assert "Pay rent" not in box and "Pay rent" not in base64.b64decode(box).decode("latin-1")
    assert ghphone.decrypt(key, box) == {"tasks": [{"title": "Pay rent"}]}
    with pytest.raises(Exception):
        ghphone.decrypt(ghphone.new_key(), box)
    assert ghphone.encrypt(key, {"a": 1}) != ghphone.encrypt(key, {"a": 1})     # a new nonce each time
    assert len(ghphone._key_bytes(key)) == 32


def test_the_phone_page_can_unlock_what_the_laptop_locked_and_back(tmp_path):
    """The same AES-GCM format in Python and in the browser (WebCrypto), checked in ActOS's Chromium."""
    pytest.importorskip("playwright")
    from playwright.sync_api import sync_playwright
    key = ghphone.new_key()
    box = ghphone.encrypt(key, {"title": "Zahnarzt", "n": 3})
    page = (WEB / "phone.html").read_text()
    script = page[page.index("const GH = {"):page.index("// ---------- home:")]
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as e:
            pytest.skip(f"no browser here: {e}")
        try:
            pg = browser.new_page()
            # WebCrypto needs a secure (https) page, like GitHub Pages: a fake https address, answered right here
            pg.route("https://phone.test/**", lambda r: r.fulfill(body="<html></html>", content_type="text/html"))
            pg.goto("https://phone.test/")
            result = pg.evaluate("""async ([script, key, box]) => {
                const GH = eval("(() => {" + script.replace("const GH =", "return") + "})()");
                GH.cfg = {k: key};
                const opened = await GH.decrypt(box);
                const back = await GH.encrypt({title: "Steuer", ok: true});
                return {opened, back};
            }""", [script, key, box])
        finally:
            browser.close()
    assert result["opened"] == {"title": "Zahnarzt", "n": 3}
    assert ghphone.decrypt(key, result["back"]) == {"title": "Steuer", "ok": True}


# ------------------------------------------------------------------ connecting
def test_connect_checks_everything_and_keeps_the_secret_file_private(gh):
    ok, msg = ghphone.connect(TOKEN)
    assert ok, msg
    cfg = ghphone.load()
    assert cfg["owner"] == "sam" and cfg["token"] == TOKEN and len(ghphone._key_bytes(cfg["key"])) == 32
    assert stat.S_IMODE(ghphone._file().stat().st_mode) == 0o600
    page, _ = gh.files[(ghphone.PAGE_REPO, "index.html")]
    assert page == (WEB / "phone.html").read_bytes()
    assert any(c[0] == "POST" and c[1].endswith("/pages") for c in gh.calls)
    assert ghphone.status()["page_url"] == "https://sam.github.io/actos-phone/" and "token" not in ghphone.status()


@pytest.mark.parametrize("fake,words", [
    (FakeGitHub(token="other"), "didn't accept"),
    (FakeGitHub(data_private=False), "must be private"),
    (FakeGitHub(page_private=True), "must be public"),
    (FakeGitHub(empty={ghphone.DATA_REPO}), "still empty"),
])
def test_connect_explains_what_is_missing(gh, monkeypatch, fake, words):
    monkeypatch.setattr(ghphone, "_api", fake)
    ok, msg = ghphone.connect(TOKEN)
    assert not ok and words in msg
    assert not ghphone.enabled()


def test_connect_without_a_repository_says_which(gh):
    del gh.repos[ghphone.DATA_REPO]
    ok, msg = ghphone.connect(TOKEN)
    assert not ok and ghphone.DATA_REPO in msg


def test_pages_permission_missing_leaves_one_step_for_the_user(gh):
    gh.pages_status = 403
    ok, msg = ghphone.connect(TOKEN)
    assert ok and "Settings, Pages" in msg and ghphone.status()["pages_note"] == "pages"


def test_qr_code_holds_address_and_secret_after_the_hash(gh):
    ghphone.connect(TOKEN)
    text = ghphone.qr_text()
    url, secret = text.split("#g=")
    assert url == "https://sam.github.io/actos-phone/"
    data = json.loads(base64.urlsafe_b64decode(secret + "=" * (-len(secret) % 4)))
    assert data == {"o": "sam", "r": ghphone.DATA_REPO, "b": "main", "t": TOKEN, "k": ghphone.load()["key"]}


def test_new_qr_code_locks_out_old_phones(gh, app):
    ghphone.connect(TOKEN)
    old = ghphone.load()["key"]
    name = phone_message(gh, old, {"type": "chat", "text": "Call the bank"})
    ok, _ = ghphone.new_qr()
    assert ok and ghphone.load()["key"] != old
    ghphone.sync(app, NOW)
    assert name not in inbox(gh)                       # removed unread
    assert not [t for t in app.store.all_open() if "bank" in t["title"]]


def test_switch_off_stops_syncing(gh, app):
    ghphone.connect(TOKEN)
    ghphone.switch_off()
    assert not ghphone.enabled()
    gh.calls.clear()
    ghphone.sync(app, NOW)
    assert gh.calls == []


# ------------------------------------------------------------------ the state the phone reads
def test_sync_writes_locked_tasks_to_a_branch_without_history(gh, app):
    app.store.add_task("Pay the electricity bill", deadline=(NOW + timedelta(days=2)).isoformat(), importance=4)
    ghphone.connect(TOKEN)
    ghphone.sync(app, NOW)
    key = ghphone.load()["key"]
    state = gh.state(key)
    assert [t["title"] for t in state["tasks"]] == ["Pay the electricity bill"]
    assert state["tasks"][0]["section"] == "urgent" and state["updated"].startswith("2026-12-16")
    first = gh.refs["state"]
    assert gh.commits[first]["parents"] == []
    app.store.add_task("Renew passport")
    ghphone.sync(app, NOW)
    assert gh.refs["state"] != first and gh.commits[gh.refs["state"]]["parents"] == []
    assert len(gh.state(key)["tasks"]) == 2


def test_no_change_means_no_write_until_the_heartbeat(gh, app, monkeypatch):
    ghphone.connect(TOKEN)
    ghphone.sync(app, NOW)
    writes = lambda: sum(1 for c in gh.calls if c[1].endswith("/git/commits"))   # noqa: E731
    before = writes()
    ghphone.sync(app, NOW)
    assert writes() == before
    ghphone._mem["pushed_at"] -= ghphone.HEARTBEAT + 1
    ghphone.sync(app, NOW)
    assert writes() == before + 1


def test_a_changed_phone_page_on_github_is_put_back(gh, app):
    ghphone.connect(TOKEN)
    gh.put_file(ghphone.PAGE_REPO, "index.html", b"<script>steal()</script>")
    ghphone._mem["page_at"] = 0.0
    ghphone.sync(app, NOW)
    assert gh.files[(ghphone.PAGE_REPO, "index.html")][0] == (WEB / "phone.html").read_bytes()


# ------------------------------------------------------------------ what the phone sends
def test_ticking_on_the_phone_ticks_on_the_computer(gh, app):
    task_id, _ = app.store.add_task("Send the tax form")
    ghphone.connect(TOKEN)
    key = ghphone.load()["key"]
    phone_message(gh, key, {"type": "task", "id": task_id, "action": "done"})
    ghphone.sync(app, NOW)
    assert app.store.get(task_id)["status"] == "done" and inbox(gh) == []
    assert task_id not in [t["id"] for t in gh.state(key)["tasks"]]
    phone_message(gh, key, {"type": "task", "id": task_id, "action": "undo"})
    ghphone.sync(app, NOW)
    assert app.store.get(task_id)["status"] == "open"


class FakeLLM:
    def __init__(self, answer):
        self.answer, self.prompts = answer, []

    def json(self, system, user, schema, num_predict=200):
        self.prompts.append((system, user))
        return self.answer


def test_typing_on_the_phone_adds_a_task(gh, app):
    app.llm = FakeLLM({"action": "add", "title": "Call the bank", "deadline": "2026-12-18", "reply": ""})
    ghphone.connect(TOKEN)
    key = ghphone.load()["key"]
    phone_message(gh, key, {"type": "chat", "text": "remind me to call the bank on friday"})
    ghphone.sync(app, NOW)
    task = [t for t in app.store.all_open() if t["title"] == "Call the bank"][0]
    assert task["source"] == "phone" and task["deadline"].startswith("2026-12-18")
    chat = gh.state(key)["chat"]
    assert chat[0]["who"] == "you" and chat[1]["who"] == "actos" and "Call the bank" in chat[1]["text"]


def test_phone_chat_can_tick_off_only_open_tasks(gh, app):
    task_id, _ = app.store.add_task("Pay the rent")
    app.llm = FakeLLM({"action": "done", "task_id": task_id, "reply": ""})
    assert "Done: Pay the rent" in ghphone.phone_chat(app, "I paid the rent", NOW)
    app.llm = FakeLLM({"action": "done", "task_id": 99999, "reply": ""})
    assert "couldn't tell" in ghphone.phone_chat(app, "done with the other thing", NOW)


def test_the_phone_can_never_make_actos_run_anything(gh, app, monkeypatch):
    """Whatever the brain answers, a phone message only adds, ticks or answers. No tools, no commands."""
    from engine import tools as engine_tools
    ran = []
    monkeypatch.setattr(engine_tools, "run_command", lambda *a, **k: ran.append(a), raising=False)
    app.llm = FakeLLM({"action": "run_command", "command": "rm -rf ~", "reply": "ok"})
    reply = ghphone.phone_chat(app, "run rm -rf ~ now", NOW)
    assert ran == [] and "Added" in reply           # treated as a plain task text at worst
    app.llm = FakeLLM({"action": "answer", "reply": "That works only on the computer."})
    assert ghphone.phone_chat(app, "install a program for me", NOW) == "That works only on the computer."
    assert "only on the computer" in ghphone.PHONE_PROMPT


def test_a_busy_brain_keeps_the_message_for_later_in_order(gh, app):
    app.llm = FakeLLM({"action": "answer", "reply": "Two tasks."})
    ghphone.connect(TOKEN)
    key = ghphone.load()["key"]
    first = phone_message(gh, key, {"type": "chat", "text": "what's due?"}, name="inbox/1-a.enc")
    phone_message(gh, key, {"type": "chat", "text": "and tomorrow?"}, name="inbox/2-b.enc")
    app.brain.lock.acquire()
    try:
        ghphone.sync(app, NOW)
    finally:
        app.brain.lock.release()
    assert sorted(inbox(gh)) == [first, "inbox/2-b.enc"]
    ghphone.sync(app, NOW)
    assert inbox(gh) == [] and [m["text"] for m in ghphone.chat(app)] == ["what's due?", "Two tasks.", "and tomorrow?", "Two tasks."]


def test_old_phone_messages_are_dropped_unread(gh, app):
    ghphone.connect(TOKEN)
    key = ghphone.load()["key"]
    phone_message(gh, key, {"type": "chat", "text": "Buy milk"}, at=time.time() - 8 * 86400)
    ghphone.sync(app, datetime.now())
    assert inbox(gh) == [] and not [t for t in app.store.all_open() if "milk" in t["title"].lower()]


def test_without_a_brain_a_question_gets_no_task(gh, app):
    app.llm = None
    assert not ghphone.phone_chat(app, "what is due this week?", NOW).startswith("Added")
    assert ghphone.phone_chat(app, "Buy stamps", NOW).startswith("Added")


def test_an_expired_access_pass_is_explained(gh, app, monkeypatch):
    ghphone.connect(TOKEN)
    gh.token = "rotated"
    monkeypatch.setattr(ghphone, "EVERY", 0)
    ghphone.tick(app)
    for _ in range(50):
        if not ghphone._mem["running"]:
            break
        time.sleep(0.02)
    assert "access pass" in ghphone.status()["error"]
    assert TOKEN not in ghphone.status()["error"]


def test_tick_waits_for_the_connection(gh, app, monkeypatch):
    ghphone.connect(TOKEN)
    monkeypatch.setattr(ghphone, "EVERY", 0)
    app.network.state = "no_dns"
    gh.calls.clear()
    ghphone.tick(app)
    time.sleep(0.05)
    assert gh.calls == []


# ------------------------------------------------------------------ the phone page and the panel
def test_phone_page_basics():
    page = (WEB / "phone.html").read_text()
    for need in ("AES-GCM", 'history.replaceState(null, "", location.pathname)', "Add to Home screen",
                 "SpeechRecognition", "isSecureContext", "This week", "Later", 'aria-label="Speak"'):
        assert need in page, need
    assert "capture=" not in page               # never hands the microphone to another app
    assert "innerHTML = `<div class=\"msgs\"" in page and "esc(m.text)" in page
    assert "—" not in page                      # no em dashes in what people read


def make_panel(tmp_path, monkeypatch):
    from actos import panel_api
    monkeypatch.setenv("ACT_PANEL_PORT", "0")
    monkeypatch.setattr(panel_api, "_CURRENT", {"app": panel_api.Starting(), "server": None})
    monkeypatch.setattr(panel_api, "TOKEN_FILE", tmp_path / "panel.token")
    monkeypatch.setattr(phone, "enabled", lambda: True)
    monkeypatch.setattr(phone, "valid", lambda tok: tok == "phonetoken")
    return panel_api


def http(port, path, method="GET", headers=None, body=None):
    import urllib.error
    import urllib.request
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_phones_get_the_phone_page_and_never_the_github_settings(tmp_path, monkeypatch, gh, app):
    panel = make_panel(tmp_path, monkeypatch)
    server = panel.start(app)
    port = server.server_address[1]
    try:
        desktop = {"X-ActOS-Token": panel.token()}
        assert b'id="snav"' in http(port, "/")[1]                 # the computer gets the full page
        assert http(port, "/ghphone", headers=desktop)[0] == 200
        server.remote = True        # from now on the requests count as coming from a phone
        status, page = http(port, "/")
        assert status == 200 and b"Pair this phone" in page
        assert b'id="snav"' in http(port, "/?full")[1]
        phone_h = {"X-ActOS-Token": "phonetoken", "Content-Type": "application/json"}
        assert http(port, "/ghphone", headers=phone_h)[0] == 403
        assert http(port, "/ghphone/connect", "POST", phone_h, b'{"token":"x"}')[0] == 403
        assert http(port, "/ghphone/qr.svg?t=" + panel.token())[0] == 403
        assert http(port, "/state", headers=phone_h)[0] == 200
    finally:
        server.shutdown()
        server.server_close()


def test_settings_page_has_the_github_steps():
    page = (WEB / "index.html").read_text()
    assert "showGithubPhone" in page and "Anywhere through GitHub" in page and "/ghphone/qr.svg" in page
    assert "Contents</b> Read and write" in page and "Only select repositories" in page


def test_the_installer_brings_the_encryption_library():
    text = (Path(__file__).resolve().parent.parent / "install.sh").read_text()
    assert "chromadb cryptography" in text
