"""Version 5.4: several mailboxes, and Outlook, Hotmail, Live and Microsoft 365 with Microsoft sign-in."""
import stat
import threading
import time
from pathlib import Path

import pytest

from actos import mail as mail_mod
from actos import microsoft, settings
from actos.calendar_ics import Calendar
from actos.core import ActOS
from actos.mail import Mail, Mailboxes
from actos.sources import DocumentWatcher
from actos.store import Store

CID = "1a2b3c4d-1234-5678-9abc-1234567890ab"


@pytest.fixture
def ms(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "FILE", tmp_path / "settings.json")
    monkeypatch.setattr(microsoft, "_file", lambda: tmp_path / "ms-tokens.json")
    monkeypatch.setattr(microsoft, "_flows", {})
    calls = []

    def post(url, fields, timeout=30):
        calls.append((url, dict(fields)))
        return answers.pop(0) if answers else (500, {})
    answers = []
    monkeypatch.setattr(microsoft, "_post", post)
    return calls, answers


class Brain:
    lock = threading.Lock()
    llm = object()


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "FILE", tmp_path / "settings.json")
    store = Store(tmp_path / "t.db")
    return ActOS(store, Calendar(""), Mailboxes(Mail("me@gmail.com", "pw", "imap.gmail.com")), DocumentWatcher(store, ""), Brain())


# ------------------------------------------------------------------ Microsoft sign-in
def test_microsoft_addresses_are_recognised():
    for a in ("a@outlook.com", "b@hotmail.de", "c@live.com", "d@msn.com", "e@outlook.de"):
        assert microsoft.is_microsoft(a)
    for a in ("a@gmail.com", "b@company.com", "c@gmx.de"):
        assert not microsoft.is_microsoft(a)


def test_no_app_id_no_sign_in(ms):
    calls, _ = ms
    ok, msg, code, url = microsoft.start("me@outlook.com")
    assert not ok and "app ID" in msg and calls == []


def test_device_code_sign_in_waits_then_keeps_the_pass_private(ms):
    calls, answers = ms
    settings.save(ms_client_id=CID)
    answers.append((200, {"device_code": "DEV", "user_code": "ABCD-1234", "verification_uri": "https://microsoft.com/devicelogin",
                          "expires_in": 900, "interval": 0}))
    done = []
    real_thread = threading.Thread
    microsoft.threading.Thread = lambda target, args, **k: type("T", (), {"start": lambda self: None})()   # run by hand
    try:
        ok, msg, code, url = microsoft.start("Me@Outlook.com", on_done=done.append)
    finally:
        microsoft.threading.Thread = real_thread
    assert ok and code == "ABCD-1234" and "microsoft.com/devicelogin" in msg
    assert calls[0][1] == {"client_id": CID, "scope": microsoft.SCOPE}
    assert "IMAP.AccessAsUser.All" in microsoft.SCOPE and "offline_access" in microsoft.SCOPE
    answers += [(400, {"error": "authorization_pending"}), (400, {"error": "slow_down"}), (0, {"error": "network"}),
                (200, {"access_token": "AT1", "refresh_token": "RT1", "expires_in": 3600})]
    microsoft._wait("me@outlook.com", CID, "DEV", 0, done.append, sleep=lambda s: None)
    assert done == ["me@outlook.com"] and microsoft.signed_in("me@outlook.com")
    assert microsoft.flow("me@outlook.com")["status"] == "done"
    assert stat.S_IMODE(microsoft._file().stat().st_mode) == 0o600
    assert calls[-1][1]["grant_type"] == "urn:ietf:params:oauth:grant-type:device_code"


@pytest.mark.parametrize("answer,words", [
    ({"error": "authorization_declined"}, "declined"),
    ({"error": "expired_token"}, "expired"),
    ({"error": "invalid_client", "error_description": "AADSTS7000218: The request body must contain client_secret"}, "public client flows"),
    ({"error": "unauthorized_client", "error_description": "AADSTS700016: Application not found"}, "app ID"),
    ({"error": "invalid_grant", "error_description": "AADSTS65001: The user or administrator has not consented"}, "administrator"),
])
def test_sign_in_problems_are_explained(ms, answer, words):
    _, answers = ms
    microsoft._flows["me@outlook.com"] = {"code": "X", "url": "u", "until": time.time() + 60, "status": "waiting", "message": ""}
    answers.append((400, answer))
    microsoft._wait("me@outlook.com", CID, "DEV", 0, None, sleep=lambda s: None)
    f = microsoft.flow("me@outlook.com")
    assert f["status"] == "failed" and words in f["message"]
    assert not microsoft.signed_in("me@outlook.com")


def test_the_pass_is_renewed_and_microsoft_may_rotate_it(ms, monkeypatch):
    calls, answers = ms
    settings.save(ms_client_id=CID)
    microsoft._store("me@outlook.com", {"refresh_token": "RT1", "access_token": "AT1", "expires_in": 3600})
    assert microsoft.access_token("me@outlook.com") == "AT1" and calls == []      # still valid: no call
    tokens = microsoft._load()
    tokens["me@outlook.com"]["expires_at"] = 0
    microsoft._save(tokens)
    answers.append((200, {"access_token": "AT2", "refresh_token": "RT2", "expires_in": 3600}))
    assert microsoft.access_token("me@outlook.com") == "AT2"
    assert calls[-1][1]["grant_type"] == "refresh_token" and calls[-1][1]["refresh_token"] == "RT1"
    assert microsoft._load()["me@outlook.com"]["refresh_token"] == "RT2"


def test_a_withdrawn_sign_in_says_sign_in_again(ms):
    _, answers = ms
    settings.save(ms_client_id=CID)
    microsoft._store("me@outlook.com", {"refresh_token": "RT1", "expires_in": 0})
    answers.append((400, {"error": "invalid_grant", "error_description": "AADSTS70008: expired"}))
    with pytest.raises(RuntimeError, match="Sign in again"):
        microsoft.access_token("me@outlook.com")
    with pytest.raises(RuntimeError, match="isn't signed in"):
        microsoft.access_token("other@outlook.com")


def test_outlook_mailbox_logs_in_with_xoauth2(ms, monkeypatch):
    microsoft._store("me@outlook.com", {"refresh_token": "RT", "access_token": "TOKEN", "expires_in": 3600})
    seen = {}

    class Server:
        def __init__(self, host, port, timeout=60):
            seen["host"] = host

        def authenticate(self, mech, fn):
            seen["auth"] = (mech, fn(b""))

        def login(self, *a):
            raise AssertionError("no password login for Outlook")
    monkeypatch.setattr(mail_mod.imaplib, "IMAP4_SSL", Server)
    box = Mail("me@outlook.com", "", microsoft.IMAP_HOST, "outlook")
    assert box.enabled
    box._connect()
    assert seen["host"] == "outlook.office365.com"
    assert seen["auth"] == ("XOAUTH2", b"user=me@outlook.com\x01auth=Bearer TOKEN\x01\x01")
    assert not Mail("x@outlook.com", "", microsoft.IMAP_HOST, "outlook").enabled      # not signed in yet


# ------------------------------------------------------------------ several mailboxes
class Box(Mail):
    def __init__(self, user, messages=None, fail=None, host="imap.example.com"):
        super().__init__(user, "pw", host)
        self.messages, self.fail, self.drafts = messages or [], fail, []

    def fetch_recent(self, is_seen, limit=40):
        if self.fail:
            raise OSError(self.fail)
        return [{**m, "account": self.user} for m in self.messages]

    def save_draft(self, to, subject, body, in_reply_to="", references=""):
        self.drafts.append(to)
        return "Drafts"


def test_mail_from_every_mailbox_in_one_round():
    boxes = Mailboxes(Box("me@gmail.com", [{"key": "a"}]))
    boxes.others = [Box("me@outlook.com", [{"key": "b"}], host=microsoft.IMAP_HOST)]
    out = boxes.fetch_recent(lambda k: False)
    assert [(m["key"], m["account"]) for m in out] == [("a", "me@gmail.com"), ("b", "me@outlook.com")]
    assert boxes.addresses() == ["me@gmail.com", "me@outlook.com"]


def test_one_mailbox_failing_does_not_stop_the_others():
    boxes = Mailboxes(Box("me@gmail.com", [{"key": "a"}]))
    boxes.others = [Box("me@outlook.com", fail="Microsoft can't be reached")]
    assert [m["key"] for m in boxes.fetch_recent(lambda k: False)] == ["a"]
    assert "can't be reached" in boxes.errors["me@outlook.com"]
    boxes.main.fail = "no internet"
    with pytest.raises(RuntimeError):
        boxes.fetch_recent(lambda k: False)


def test_drafts_and_gmail_links_follow_the_mailbox_the_email_came_to():
    gmail, outlook = Box("me@gmail.com", host="imap.gmail.com"), Box("me@outlook.com", host=microsoft.IMAP_HOST)
    boxes = Mailboxes(gmail)
    boxes.others = [outlook]
    ctx = "From: Anna <anna@x.de>\nTo: Me <ME@outlook.com>\nSubject: Hi\n\nbody mentions me@gmail.com"
    assert boxes.box_for(ctx) is outlook and not boxes.is_gmail(ctx)
    boxes.save_draft("anna@x.de", "Hi", "Hello", context=ctx)
    assert outlook.drafts == ["anna@x.de"] and gmail.drafts == []
    assert boxes.box_for("From: a@b\nTo: someone@else\n\n") is gmail and boxes.is_gmail("To: me@gmail.com\n\n")


def test_the_main_account_settings_still_work():
    boxes = Mailboxes(Mail("", "", ""))
    boxes.user, boxes.password, boxes.host = "me@gmail.com", "pw", "imap.gmail.com"
    assert boxes.main.user == "me@gmail.com" and boxes.enabled and boxes.host == "imap.gmail.com"
    boxes.user = boxes.password = ""
    assert not boxes.enabled


def test_a_plain_mailbox_answers_like_a_list_of_one():
    box = Mail("me@gmail.com", "pw", "imap.gmail.com")
    assert box.box_for("anything") is box and box.boxes() == [box] and box.is_gmail()


# ------------------------------------------------------------------ settings
def test_adding_an_outlook_account_starts_the_microsoft_sign_in(app, ms, monkeypatch):
    ok, msg, extra = settings.add_account(app, "me@outlook.com")
    assert not ok and "app ID" in msg
    assert settings.set_ms_client_id(app, "not-an-id")[0] is False
    assert settings.set_ms_client_id(app, CID)[0]
    monkeypatch.setattr(microsoft, "start", lambda a, on_done=None: (True, "Open it and type ABCD", "ABCD", "https://microsoft.com/devicelogin"))
    ok, msg, extra = settings.add_account(app, "Me@Outlook.com", password="ignored")
    assert ok and extra == {"code": "ABCD", "url": "https://microsoft.com/devicelogin"}
    saved = settings.load()["mail_accounts"]
    assert saved == [{"address": "me@outlook.com", "kind": "outlook", "host": "outlook.office365.com"}]   # no password kept
    assert [b.user for b in app.mail.others] == ["me@outlook.com"] and app.mail.others[0].kind == "outlook"
    assert settings.add_account(app, "me@outlook.com")[0] is False                                   # already there


def test_a_work_address_can_use_microsoft_sign_in(app, ms, monkeypatch):
    settings.set_ms_client_id(app, CID)
    monkeypatch.setattr(microsoft, "start", lambda a, on_done=None: (True, "m", "C", "u"))
    ok, _, _ = settings.add_account(app, "me@company.com", kind="outlook")
    assert ok and settings.load()["mail_accounts"][0]["kind"] == "outlook"


def test_adding_a_password_account_checks_the_login_first(app, ms, monkeypatch):
    monkeypatch.setattr(settings, "_try_login", lambda h, a, p: (None, "The server refused the login (bad)."))
    ok, msg, _ = settings.add_account(app, "me@gmx.de", password="wrong")
    assert not ok and "refused" in msg and "IMAP" in msg and "mail_accounts" not in settings.load()
    monkeypatch.setattr(settings, "_try_login", lambda h, a, p: (12, None))
    ok, msg, _ = settings.add_account(app, "me@gmx.de", password="right")
    assert ok and "12 emails" in msg
    assert settings.load()["mail_accounts"][0] == {"address": "me@gmx.de", "kind": "imap", "host": "imap.gmx.net", "password": "right"}
    view = settings.accounts_view(app)
    assert view[0]["address"] == "me@gmx.de" and "password" not in view[0]
    assert "password" not in str(settings.public(app)["mail_accounts"])


def test_the_main_address_is_not_added_twice(app, ms):
    settings.save(email_address="me@gmail.com", email_password="pw")
    ok, msg, _ = settings.add_account(app, "ME@gmail.com", password="x")
    assert not ok and "already connected" in msg


def test_removing_an_account_forgets_its_microsoft_pass(app, ms, monkeypatch):
    settings.set_ms_client_id(app, CID)
    monkeypatch.setattr(microsoft, "start", lambda a, on_done=None: (True, "m", "C", "u"))
    settings.add_account(app, "me@outlook.com")
    microsoft._store("me@outlook.com", {"refresh_token": "RT", "expires_in": 3600})
    ok, msg = settings.remove_account(app, "me@outlook.com")
    assert ok and not microsoft.signed_in("me@outlook.com") and app.mail.others == []
    assert settings.remove_account(app, "me@outlook.com")[0] is False


def test_signed_in_later_reads_mail_right_away(app, ms):
    app.flags["mail"] = False
    settings._signed_in_again(app)("me@outlook.com")
    assert app.flags["mail"] is True


# ------------------------------------------------------------------ ActOS with several mailboxes
def test_own_words_come_from_every_address(app, monkeypatch):
    app.mail = Mailboxes(Box("sam.k@gmail.com", []))
    app.mail.others = [Box("alex@outlook.com", [])]
    app.collect_mail()
    assert {"sam", "alex"} <= set(app.store.own_words)


def test_settings_page_has_other_accounts_and_the_app_id_steps():
    page = (Path(__file__).resolve().parent.parent / "app" / "web" / "index.html").read_text()
    for need in ("Other accounts", "showOtherAccounts", "drawAccounts", "/settings/mail_account_add", "Allow public client flows",
                 "IMAP.AccessAsUser.All", "Let devices and apps use IMAP", "Tap again to remove"):
        assert need in page, need
    assert "Outlook and Hotmail come in the next version" not in page
