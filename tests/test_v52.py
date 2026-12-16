"""Version 5.2: Gmail's other tabs (Promotions, Social, Forums) are read for mail you may have to act on."""
from actos import mail


class GmailTabs:
    """Gmail: the main search finds 101 and 102; the other-tabs search finds 102 (already listed) and 205."""
    capabilities = ("IMAP4REV1", "X-GM-EXT-1")

    def __init__(self):
        self.searches, self.full_fetches = [], []

    def select(self, *a, **k):
        return "OK", [b"3"]

    def uid(self, command, *args):
        if command == "search":
            self.searches.append(args[-1])
            return "OK", [b"101 102" if len(self.searches) == 1 else b"102 205"]
        what = args[-1]
        if "HEADER.FIELDS" in what:
            return "OK", [(f"{i} (UID {u} BODY[HEADER.FIELDS (MESSAGE-ID)] {{20}}".encode(), f"Message-ID: <{u}@x>\r\n\r\n".encode())
                          for i, u in enumerate((101, 102, 205), 1)]
        uid = args[0].decode() if isinstance(args[0], bytes) else args[0]
        self.full_fetches.append(uid)
        raw = f"Message-ID: <{uid}@x>\r\nFrom: Stadtwerke <service@stadtwerke.example>\r\nSubject: Rechnung {uid}\r\n\r\nText\r\n"
        return "OK", [(b"1 (UID " + uid.encode() + b" BODY[] {100}", raw.encode())]

    def logout(self):
        pass


def fetch(monkeypatch, seen=lambda key: False):
    box, server = mail.Mail(), GmailTabs()
    monkeypatch.setattr(box, "_connect", lambda: server)
    return box.fetch_recent(seen), server


def test_main_tabs_search_is_unchanged(monkeypatch):
    _, server = fetch(monkeypatch)
    assert "-category:promotions" in server.searches[0] and "-category:social" in server.searches[0]


def test_other_tabs_are_searched_only_for_act_words(monkeypatch):
    _, server = fetch(monkeypatch)
    extra = server.searches[1]
    assert "category:promotions OR category:social OR category:forums" in extra
    for word in ("invoice", "rechnung", "mahnung", "deadline", "appointment", "contract"):
        assert word in extra
    # sent as one quoted IMAP string: no quotes inside, plain ASCII only
    assert extra.startswith('"') and extra.endswith('"') and '"' not in extra[1:-1]
    assert extra.isascii()


def test_other_tab_mail_is_marked_and_not_fetched_twice(monkeypatch):
    messages, server = fetch(monkeypatch)
    by_id = {m["message_id"]: m for m in messages}
    assert set(by_id) == {"<101@x>", "<102@x>", "<205@x>"}
    assert by_id["<205@x>"]["other_tab"] is True
    assert by_id["<102@x>"]["other_tab"] is False and by_id["<101@x>"]["other_tab"] is False
    assert sorted(server.full_fetches) == ["101", "102", "205"]


def test_seen_other_tab_mail_is_skipped(monkeypatch):
    messages, server = fetch(monkeypatch, seen=lambda key: key == "mail:<205@x>")
    assert "<205@x>" not in {m["message_id"] for m in messages}
    assert "205" not in server.full_fetches


def test_other_mail_servers_search_once(monkeypatch):
    class Plain(GmailTabs):
        capabilities = ("IMAP4REV1",)
    box, server = mail.Mail(), Plain()
    monkeypatch.setattr(box, "_connect", lambda: server)
    messages = box.fetch_recent(lambda key: False)
    assert len(server.searches) == 1 and all(m["other_tab"] is False for m in messages)
