"""Version 22: dropped stays dropped, the whole story of a task, follow-ups, Gmail tabs, no repeated requests."""
import threading
from datetime import datetime

import pytest

from actos import mail as mail_mod
from actos import tools as actos_tools
from actos.calendar_ics import Calendar
from actos.core import ActOS
from actos.mail import Mail
from actos.sources import DocumentWatcher
from actos.store import Store, similar
from engine.tools import CTX

EMAIL = ("From: Agentur <noreply@agency.example>\nTo: me@gmail.com\nSubject: Upload your dossier\n"
         "Date: Tue, 4 Nov 2026 09:12:00 +0100\nMessage-ID: <abc@aa.de>\nReferences: \n\n"
         "Please upload your dossier by 14 November: https://www.agency.example/upload?id=7.\n"
         "Unsubscribe: https://news.example/unsubscribe")


class Brain:
    lock = threading.Lock()
    llm = object()


@pytest.fixture
def app(tmp_path, monkeypatch):
    store = Store(tmp_path / "t.db")
    box = Mail()
    box.host, box.user, box.password = "imap.gmail.com", "me@gmail.com", "x"
    a = ActOS(store, Calendar(""), box, DocumentWatcher(store, ""), Brain())
    monkeypatch.setattr(actos_tools, "APP", a)
    CTX.untrusted, CTX.run_records = "", []
    return a


def add_email_task(app, **extra):
    fields = dict(source="email", source_ref="<abc@aa.de>", context=EMAIL, who="user", importance=4,
                  deadline="2026-11-14T23:59", consequence="your case is paused")
    fields.update(extra)
    return app.store.add_task("Upload the job search dossier", **fields)[0]


# ------------------------------------------------------------------ dropped stays dropped
def test_dropped_task_from_the_same_email_never_comes_back(app):
    tid = add_email_task(app)
    app.store.update(tid, status="dismissed")
    same, created = app.store.add_task("Upload job search dossier documents", source="email", source_ref="<abc@aa.de>")
    assert not created and same == tid
    _, created = app.store.add_task("Upload the job search dossier", source="email", source_ref="<new@aa.de>")
    assert not created  # 4.3: no repeats: within 14 days a new email doesn't bring it back either
    app.store.db.execute("update tasks set updated='2000-01-01T00:00:00' where id=?", (tid,))
    _, created = app.store.add_task("Upload the job search dossier", source="email", source_ref="<new@aa.de>")
    assert created  # later, a new email may bring it back


def test_similar_titles():
    assert similar("Upload the job search dossier", "Upload job search dossier documents")
    assert not similar("Pay the Stadtwerke bill", "Upload the job search dossier")


def test_answer_button_works_after_actos_stopped_listening(app):
    tid = add_email_task(app)
    app.offer_task(tid)
    app.no_answer()  # nine seconds of silence
    assert app.pending and app.pending["task_id"] == tid  # still on screen
    other = app.store.add_task("Renew passport", source="voice", who="user")[0]
    app.offer_task(other)  # the question moved on, but the card's button belongs to the first task
    assert app.focus_task(tid)
    reply = app.handle_answer("drop it", lambda r: "")
    assert app.store.get(tid)["status"] == "dismissed"
    assert "won't come back" in reply and "Renew passport" in reply  # and what's next


def test_drop_it_by_voice_means_the_task_just_discussed(app):
    tid = add_email_task(app)
    app.offer_task(tid)
    app.pending = None  # the question was put away
    assert "won't come back" in actos_tools.t_dismiss_task("it")
    assert app.store.get(tid)["status"] == "dismissed"


def test_tasks_are_found_by_the_email_subject_too(app):
    tid = app.store.add_task("Send the documents", source="email", source_ref="<x@y>",
                             context="From: a@b\nSubject: Docker Desktop licence renewal\n\nText")[0]
    assert app.store.find("docker")["id"] == tid


def test_unknown_task_lists_what_is_there(app):
    add_email_task(app)
    with pytest.raises(RuntimeError, match="Open tasks: #1 Upload"):
        actos_tools.t_dismiss_task("gym membership")


def test_files_actos_writes_are_not_read_as_new_letters(app, tmp_path):
    import actos_main  # noqa: F401  (build() sets the hook the same way)
    doc = tmp_path / "Notes.txt"
    doc.write_text("Plan")

    def own(p):
        app.store.mark_seen(DocumentWatcher.key(p), "own")
    own(doc)
    watcher = DocumentWatcher(app.store, str(tmp_path))
    assert watcher.new_files() == []


# ------------------------------------------------------------------ the whole story, and what "yes" does
def test_task_detail_shows_source_text_links_and_plan(app):
    tid = add_email_task(app)
    d = app.task_detail(app.store.get(tid), datetime(2026, 11, 6, 10))
    assert d["origin"]["subject"] == "Upload your dossier" and "noreply@agency.example" in d["origin"]["from"]
    assert "upload your dossier" in d["excerpt"]
    assert d["links"] == ["https://www.agency.example/upload?id=7"]  # no unsubscribe link
    assert "Only you can do this" in d["plan"] and "paused" in d["why"] and d["can_open"]


def test_panel_state_carries_the_detail(app):
    app.offer_task(add_email_task(app))
    state = app.panel_state()
    assert state["mode"] == "task" and state["detail"]["origin"]["label"] == "Email"


def test_yes_opens_the_email_and_checks_back_with_did_you_finish(app, monkeypatch):
    opened = []
    monkeypatch.setattr(app, "open_source", lambda task: opened.append(task["id"]) or "I've opened the email.")
    tid = add_email_task(app)
    app.offer_task(tid)
    reply = app.handle_answer("yes", lambda r: "")
    assert opened == [tid] and "opened the email" in reply and "link from it is on screen" in reply
    assert app.store.get(tid)["status"] == "snoozed"
    task = app.store.get(tid)
    assert app.proposal_text(task, {"deadline": None, "effort": 30}, datetime.now()).startswith("Did you finish")
    app.store.update(tid, status="open")
    app.offer_task(tid)
    app.handle_answer("yes", lambda r: "")  # "yes" to "did you finish it?"
    assert app.store.get(tid)["status"] == "done"


def test_open_source_uses_gmail_search_for_the_message(app, monkeypatch):
    from engine import tools as T
    calls = []
    monkeypatch.setattr(T, "launch", lambda cmd, what: calls.append(cmd))
    tid = add_email_task(app)
    assert app.open_source(app.store.get(tid)) == "I've opened the email."
    assert "mail.google.com" in calls[0][1] and "rfc822msgid%3Aabc%40aa.de" in calls[0][1]


# ------------------------------------------------------------------ Gmail tabs and adverts
class GmailServer:
    capabilities = ("IMAP4REV1", "X-GM-EXT-1")

    def __init__(self):
        self.searches = []

    def select(self, *a, **k):
        return "OK", [b"0"]

    def uid(self, command, *args):
        self.searches.append(args)
        return "OK", [b""]

    def logout(self):
        pass


def test_gmail_skips_promotions_social_and_forums(monkeypatch):
    box, server = Mail(), GmailServer()
    monkeypatch.setattr(box, "_connect", lambda: server)
    box.fetch_recent(lambda key: False)
    query = server.searches[0]
    assert query[1] == "X-GM-RAW" and "-category:promotions" in query[2] and "-category:social" in query[2]


def test_marketing_senders_are_bulk():
    from email.message import EmailMessage
    msg = EmailMessage()
    msg["From"] = "Shop <newsletter@shop.example>"
    assert mail_mod.is_bulk(msg)
    msg2 = EmailMessage()
    msg2["From"] = "Stadtwerke <noreply@stadtwerke.example>"  # bills often come from noreply: kept
    assert not mail_mod.is_bulk(msg2)


# ------------------------------------------------------------------ no repeated old requests, no cloud while offline
def test_earlier_requests_are_notes_not_open_requests(monkeypatch):
    from engine import brain as B
    seen = {}

    class LLM:
        num_ctx = 4096
        model = "test"

        def chat(self, messages, **k):
            seen["messages"] = messages
            return {"content": "Okay."}
    local = B.LocalBrain.__new__(B.LocalBrain)
    local.llm, local.turns, local.lock = LLM(), [], threading.RLock()
    monkeypatch.setattr(CTX, "conversation", lambda: [
        {"who": "you", "text": "install docker desktop"}, {"who": "actos", "text": "I couldn't install it."},
        {"who": "you", "text": "what's the weather"}])
    monkeypatch.setattr(B, "gather", lambda text: "")
    local.act("what's the weather")
    roles = [m["role"] for m in seen["messages"]]
    assert roles == ["system", "user"] and seen["messages"][1]["content"] == "what's the weather"
    assert "ALREADY HANDLED" in seen["messages"][0]["content"] and "install docker desktop" in seen["messages"][0]["content"]


def test_no_cloud_while_offline(monkeypatch):
    from engine import cloud
    monkeypatch.setitem(cloud._ONLINE, "at", 0.0)
    monkeypatch.setattr(cloud.socket, "getaddrinfo", lambda *a: (_ for _ in ()).throw(OSError("no DNS")))
    assert cloud.online() is False
    hybrid = cloud.HybridBrain.__new__(cloud.HybridBrain)
    monkeypatch.setattr(cloud, "configured", lambda: True)
    assert hybrid._cloud_allowed("Use the cloud?") is False
