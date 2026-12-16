"""Reads your email over IMAP, read-only, and saves reply drafts. ActOS never sends email.

Works with providers that allow IMAP with an app password: Gmail (with 2-step verification),
Yahoo, iCloud, GMX, web.de, T-Online, Posteo and most others. Outlook.com and Microsoft 365
need OAuth sign-in, which is not supported yet.
"""
import email
import html
import imaplib
import re
import time
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.policy import default as default_policy
from email.utils import getaddresses, make_msgid, parseaddr

from engine.config import env

DRAFT_NAMES = ["Drafts", "[Gmail]/Drafts", "[Google Mail]/Drafts", "INBOX.Drafts", "Entw&APw-rfe", "INBOX/Drafts"]


def html_to_text(raw):
    raw = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</tr>", "\n", raw)
    raw = re.sub(r"<[^>]+>", " ", raw)
    raw = html.unescape(raw)
    raw = re.sub(r"[ \t\r\f\v]+", " ", raw)
    return re.sub(r"\n\s*\n+", "\n\n", raw).strip()


def message_text(msg, limit=4000):
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        text = part.get_content()
    except (LookupError, ValueError):
        payload = part.get_payload(decode=True) or b""
        text = payload.decode("utf-8", errors="replace")
    if part.get_content_type() == "text/html":
        text = html_to_text(text)
    # drop quoted earlier messages, which only repeat old content
    text = re.split(r"\n(?:On .{5,80} wrote:|Am .{5,80} schrieb .{0,80}:|-----Original Message-----)", text)[0]
    text = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith(">"))
    return text.strip()[:limit]


MARKETING = re.compile(r"\b(newsletter|marketing|promo|offers?|deals|angebote|news)@", re.I)


def is_bulk(msg):
    """Newsletters, adverts and mass mailings almost never contain personal tasks."""
    if msg.get("List-Unsubscribe") or msg.get("List-Id") or msg.get("X-Campaign") or msg.get("X-Mailchimp-Campaign"):
        return True
    if MARKETING.search(str(msg.get("From", ""))):
        return True
    return str(msg.get("Precedence", "")).lower() in ("bulk", "list", "junk")


# 5.2: Gmail's Promotions, Social and Forums tabs are read only for mail with these words
OTHER_TABS = "(category:promotions OR category:social OR category:forums)"
# single plain words only: the search is sent as one quoted IMAP string, so no inner quotes and no umlauts
ACT_WORDS = ("{invoice bill overdue rechnung factura mahnung zahlungserinnerung deadline frist appointment termin "
             "contract vertrag signature unterschrift}")
EXTRA_LIMIT = 15


class Mail:
    """One mailbox. Without arguments: the main account from the settings (as before 5.4).
    5.4: kind "outlook" signs in with Microsoft (XOAUTH2) instead of a password."""

    def __init__(self, user=None, password=None, host=None, kind="imap"):
        self.host = host if host is not None else env("IMAP_HOST", "")
        self.port = int(env("IMAP_PORT", "993"))
        self.user = user if user is not None else env("IMAP_USER", "")
        self.password = password if password is not None else env("IMAP_PASSWORD", "")
        self.folder = env("IMAP_FOLDER", "INBOX")
        self.days = int(env("MAIL_DAYS", "7"))
        self.kind = kind
        self.error = None

    @property
    def enabled(self):
        if self.kind == "outlook":
            from . import microsoft
            return bool(self.host and self.user and microsoft.signed_in(self.user))
        return bool(self.host and self.user and self.password)

    def _connect(self):
        m = imaplib.IMAP4_SSL(self.host, self.port, timeout=60)
        if self.kind == "outlook":
            from . import microsoft
            token = microsoft.access_token(self.user)
            m.authenticate("XOAUTH2", lambda _: f"user={self.user}\x01auth=Bearer {token}\x01\x01".encode())
        else:
            m.login(self.user, self.password)
        return m

    # 5.4: one mailbox answers like a list of one, so ActOS works the same with one account or several
    def boxes(self):
        return [self] if self.enabled else []

    def box_for(self, context=""):
        return self

    def is_gmail(self, context=""):
        return "gmail" in (self.box_for(context).host or "")

    def fetch_recent(self, is_seen, limit=40):
        """New messages from the last few days that haven't been processed. Never marks anything as read.
        Only the Message-ID header is downloaded for mail that was already read, so a check costs
        a few kilobytes instead of every message with its attachments."""
        out = []
        m = self._connect()
        try:
            m.select(self.folder, readonly=True)
            since = (datetime.now() - timedelta(days=self.days)).strftime("%d-%b-%Y")
            if "X-GM-EXT-1" in getattr(m, "capabilities", ()):
                # Gmail: only Primary and Updates (bills and letters land there), never the Promotions,
                # Social or Forums tabs, which are adverts and notifications
                query = f'"newer_than:{self.days}d -category:promotions -category:social -category:forums"'
                typ, data = m.uid("search", None, "X-GM-RAW", query)
                uids = (data[0] or b"").split()[-limit:] if typ == "OK" and data else []
                # 5.2: the exceptions. From those tabs only mail whose words say you may have to act
                # (a bill, a deadline, an appointment, a contract); the door still decides as for any mail.
                typ, data = m.uid("search", None, "X-GM-RAW", f'"newer_than:{self.days}d {OTHER_TABS} {ACT_WORDS}"')
                extra = (data[0] or b"").split()[-EXTRA_LIMIT:] if typ == "OK" and data else []
                other = {u for u in extra if u not in uids}
                uids = sorted(set(uids) | other, key=int)
            else:
                typ, data = m.uid("search", None, "SINCE", since)
                uids = (data[0] or b"").split()[-limit:] if typ == "OK" and data else []
                other = set()
            if not uids:
                return out
            ids = {}
            typ, parts = m.uid("fetch", b",".join(uids).decode(), "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])")
            for p in parts or []:
                if isinstance(p, tuple):
                    found = re.search(rb"UID (\d+)", p[0])
                    if found:
                        head = email.message_from_bytes(p[1], policy=default_policy)
                        ids[found.group(1)] = str(head.get("Message-ID", "")).strip()
            for uid in reversed(uids):
                msgid = ids.get(uid) or f"<no-id-{uid.decode()}@{self.host}>"
                if is_seen("mail:" + msgid):
                    continue
                typ, parts = m.uid("fetch", uid, "(BODY.PEEK[])")
                raw = next((p[1] for p in parts or [] if isinstance(p, tuple)), None)
                if not raw:
                    continue
                msg = email.message_from_bytes(raw, policy=default_policy)
                out.append({"key": "mail:" + msgid, "message_id": msgid, "from": str(msg.get("From", "")),
                            "reply_to": str(msg.get("Reply-To", "")),
                            "to": str(msg.get("To", "")), "subject": str(msg.get("Subject", "")),
                            "date": str(msg.get("Date", "")), "references": str(msg.get("References", "")),
                            "bulk": is_bulk(msg), "body": message_text(msg), "other_tab": uid in other,
                            "account": self.user})
        finally:
            try:
                m.logout()
            except Exception:
                pass
        return out

    def _drafts_folder(self, m):
        typ, data = m.list()
        for line in data or []:
            text = line.decode(errors="replace") if isinstance(line, bytes) else str(line)
            if "\\Drafts" in text:
                name = text.rsplit(' "/" ', 1)[-1] if ' "/" ' in text else text.rsplit(" ", 1)[-1]
                return name.strip()
        names = [(l.decode(errors="replace") if isinstance(l, bytes) else str(l)) for l in data or []]
        for candidate in DRAFT_NAMES:
            if any(n.rstrip().endswith((f'"{candidate}"', f" {candidate}")) for n in names):
                return f'"{candidate}"'
        return '"Drafts"'

    @staticmethod
    def _draft_found(m, folder, message_id):
        """Look the draft up again by its Message-ID: checked, not assumed. A server that can't
        search counts as found, since it already said OK to the draft."""
        for attempt in range(3):
            try:
                typ, _ = m.select(folder, readonly=True)
                if typ != "OK":
                    return True
                typ, data = m.search(None, "HEADER", "Message-ID", message_id)
            except imaplib.IMAP4.error:
                return True
            if typ != "OK":
                return True
            if data and data[0] and data[0].split():
                return True
            time.sleep(1)  # some servers need a moment before a new message can be found
        return False

    def save_draft(self, to, subject, body, in_reply_to="", references=""):
        """Put a reply into your Drafts folder so you can review and send it yourself."""
        msg = EmailMessage()
        msg["From"] = self.user
        msg["To"] = to
        msg["Subject"] = subject if subject.lower().startswith(("re:", "aw:")) else f"Re: {subject}"
        msg["Message-ID"] = make_msgid()
        if in_reply_to:
            msg["In-Reply-To"] = in_reply_to
            msg["References"] = (references + " " + in_reply_to).strip()
        msg.set_content(body)
        m = self._connect()
        try:
            folder = self._drafts_folder(m)
            typ, _ = m.append(folder, r"(\Draft)", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
            if typ != "OK":
                raise RuntimeError(f"the mail server refused the draft ({typ})")
            if not self._draft_found(m, folder, msg["Message-ID"]):
                raise RuntimeError("the mail server accepted the draft, but it isn't in Drafts")
            return folder.strip('"')
        finally:
            try:
                m.logout()
            except Exception:
                pass


class Mailboxes:
    """5.4: every mailbox ActOS reads. The main account (Settings > Email, as before) answers to .user, .host and
    .password; the other accounts (Gmail, GMX, Outlook, Microsoft 365 ...) are read in the same round."""

    def __init__(self, main=None):
        self.main = main or Mail()
        self.others = []
        self.error = None
        self.errors = {}

    def __getattr__(self, name):            # .user, .host, .password, .days ... are the main account's
        return getattr(self.__dict__["main"], name)

    def __setattr__(self, name, value):
        if name in ("user", "password", "host", "port", "folder", "days", "kind"):
            setattr(self.main, name, value)
        else:
            super().__setattr__(name, value)

    @property
    def enabled(self):
        return bool(self.boxes())

    def boxes(self):
        return [b for b in [self.main, *self.others] if b.enabled]

    def addresses(self):
        return [b.user for b in self.boxes()]

    def box_for(self, context=""):
        """The mailbox an email was sent to (its To, Cc or Delivered-To line), otherwise the main one."""
        heads = " ".join(l for l in _header_lines(context or "") if l.split(":", 1)[0].lower() in ("to", "cc", "delivered-to")).lower()
        for box in self.boxes():
            if box.user and box.user.lower() in heads:
                return box
        return self.main if self.main.enabled else (self.boxes() or [self.main])[0]

    def is_gmail(self, context=""):
        return "gmail" in (self.box_for(context).host or "")

    def fetch_recent(self, is_seen, limit=40):
        """New mail from every mailbox. One mailbox failing doesn't stop the others; only when all fail it raises."""
        out, errors, boxes = [], {}, self.boxes()
        for box in boxes:
            try:
                out.extend(box.fetch_recent(is_seen, limit))
                box.error = None
            except Exception as e:
                box.error = e
                errors[box.user] = str(e)
        self.errors = errors
        if boxes and len(errors) == len(boxes):
            raise RuntimeError("; ".join(f"{a}: {e}" for a, e in errors.items()))
        return out

    def save_draft(self, to, subject, body, in_reply_to="", references="", context=""):
        return self.box_for(context).save_draft(to, subject, body, in_reply_to=in_reply_to, references=references)


def _header_lines(context):
    """The header lines ActOS stored above the email text. The text itself is never read as headers,
    so a line like "Reply-To: someone@else" inside a message can't redirect a draft."""
    return context.split("\n\n", 1)[0].splitlines()


def reply_address(context):
    """The address to reply to, taken from the stored email header lines."""
    lines = _header_lines(context)
    for header in ("Reply-To:", "From:"):
        for line in lines:
            if line.startswith(header):
                name, addr = parseaddr(line[len(header):].strip())
                if addr:
                    return addr
    return ""


def header_value(context, name):
    for line in _header_lines(context):
        if line.startswith(name + ":"):
            return line[len(name) + 1:].strip()
    return ""


__all__ = ["Mail", "reply_address", "header_value", "getaddresses"]
