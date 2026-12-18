"""7.0 (task 6): MCP. ActOS as a client (servers from ~/.actos/mcp.json, every rule applies) and as a server
(`actos mcp`, only the seven tools). A small fake stdio server in tests/fake_mcp_server.py; nothing outside starts."""
import json
import sys
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("mcp")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from actos import mcp_client as M  # noqa: E402
from actos import mcp_server as SRV  # noqa: E402
from engine import tools as T  # noqa: E402
from engine.tools import CTX, REGISTRY, run_tool  # noqa: E402

FAKE = {"command": sys.executable, "args": [str(ROOT / "tests" / "fake_mcp_server.py")]}


@pytest.fixture
def mcp(tmp_path, monkeypatch):
    monkeypatch.setattr(M, "CONFIG", tmp_path / "mcp.json")
    monkeypatch.setattr(M, "STATE", {})
    monkeypatch.setattr(CTX, "untrusted", "")
    monkeypatch.setattr(CTX, "confidential", False)
    monkeypatch.setattr(CTX, "allowed_tools", None)
    yield
    for name in list(M._LIVE):
        M.disconnect(name)


def test_a_server_s_tools_join_the_registry_and_answer(mcp):
    assert M.connect("fake", dict(FAKE))
    assert {"mcp_fake_echo", "mcp_fake_send_message", "mcp_fake_delete_note"} <= set(REGISTRY)
    assert REGISTRY["mcp_fake_echo"]["schema"]["required"] == ["text"]
    out, failed = run_tool("mcp_fake_echo", {"text": "ab", "times": 2}, [])
    assert (out, failed) == ("abab", False)
    out, failed = run_tool("mcp_fake_fail", {}, [])
    assert failed and "fake" in out


def test_a_paying_tool_is_never_registered(mcp):
    M.connect("fake", dict(FAKE))
    assert "mcp_fake_pay_invoice" not in REGISTRY
    assert M.STATE["fake"]["refused"] == ["pay_invoice"]


def test_sending_and_deleting_ask_first(mcp, monkeypatch):
    M.connect("fake", dict(FAKE))
    asked = []
    monkeypatch.setattr(CTX, "confirm", lambda q: asked.append(q) or False)
    out, _ = run_tool("mcp_fake_send_message", {"channel": "general", "text": "hi"}, [])
    assert "did not approve" in out and asked[0].startswith("This sends or posts something in your name")
    CTX.untrusted = ""                                  # a new request (the answer above was outside material)
    out, _ = run_tool("mcp_fake_delete_note", {"note_id": "7"}, [])
    assert "did not approve" in out and asked[1].startswith("Delete with fake")
    monkeypatch.setattr(CTX, "confirm", lambda q: True)
    CTX.untrusted = ""
    assert run_tool("mcp_fake_send_message", {"channel": "general", "text": "hi"}, [])[0] == "sent to general"


def test_what_a_server_returns_is_outside_material(mcp):
    M.connect("fake", dict(FAKE))
    assert T.READS_OUTSIDE["mcp_fake_echo"] == "the fake connection (MCP)"
    run_tool("mcp_fake_echo", {"text": "x"}, [])
    assert CTX.untrusted == "the fake connection (MCP)"


def test_confidential_material_only_reaches_local_servers(mcp):
    M.connect("fake", dict(FAKE))
    out, _ = run_tool("mcp_fake_echo", {"text": "Falcon channel sizes"}, [])
    assert out.startswith("Not done: confidential material stays on this computer")
    M.disconnect("fake")
    M.connect("fake", dict(FAKE, local=True))
    CTX.untrusted = ""                                  # a new request
    assert run_tool("mcp_fake_echo", {"text": "Falcon"}, [])[0] == "Falcon"


def test_a_failing_server_is_logged_once_and_never_blocks(mcp, monkeypatch):
    from engine import ui
    lines = []
    monkeypatch.setattr(ui, "LISTENERS", ui.LISTENERS + [lambda k, m: lines.append(m)])
    t = time.time()
    assert not M.connect("broken", {"command": "/nonexistent/mcp-server", "args": [], "env": {"API_TOKEN": "s3cret-value"}})
    assert not M.connect("broken", {"command": "/nonexistent/mcp-server", "args": [], "env": {"API_TOKEN": "s3cret-value"}})
    assert time.time() - t < 30
    said = [l for l in lines if "broken" in l]
    assert len(said) == 1 and "s3cret" not in said[0] and "every 5 minutes" in said[0]   # rule 6: no env values
    assert M.STATE["broken"]["state"] == "failed"


def test_the_start_creates_an_empty_list_and_starts_nothing(mcp):
    M.start()
    assert json.loads(M.CONFIG.read_text()) == {"mcpServers": {}}
    assert oct(M.CONFIG.stat().st_mode & 0o777) == "0o600"
    assert M.servers() == []


def test_settings_add_switch_and_remove(mcp, monkeypatch):
    monkeypatch.setattr(M, "connect", lambda name, cfg: None)
    ok, _ = M.add("My Files", command="npx -y files-server ~/Documents", local=True)
    assert ok and M.load()["my_files"] == {"command": "npx", "args": ["-y", "files-server", "~/Documents"],
                                            "local": True, "enabled": True}
    assert M.add("x", url="ftp://nope")[0] is False
    assert M.switch("my_files", False)[0] and M.load()["my_files"]["enabled"] is False
    view = M.servers()[0]
    assert view["state"] == "off" and view["how"] == "my_files (npx)" and "env" not in view
    assert M.remove("my_files")[0] and M.load() == {}


def test_tools_are_classified_by_name():
    assert M.kind_of("send_message") == "send" and M.kind_of("chat_postMessage") == "send"
    assert M.kind_of("delete_event") == "delete" and M.kind_of("list_messages") == ""
    assert M.pays("create_checkout_session") and M.pays("x", "Buy the item now") and not M.pays("list_events", "Events")


# ---------------------------------------------------------------- ActOS as an MCP server
def test_the_actos_server_offers_exactly_the_seven_tools():
    import anyio
    from mcp import Client
    srv = SRV.build()

    async def names():
        async with Client(srv) as c:
            return sorted(t.name for t in (await c.list_tools()).tools)
    assert anyio.run(names) == sorted(SRV.TOOLS)


class App:
    def __init__(self):
        self.said = []

    def deliver(self, item):
        self.said.append(item)


def test_calls_are_written_to_the_ledger_as_mcp_and_never_pay(monkeypatch):
    from engine import ledger
    rows = []
    monkeypatch.setattr(ledger.LEDGER, "write", lambda kind, **kw: rows.append((kind, kw)))
    app = App()
    assert SRV.handle_call(app, "say", {"text": "Build finished."}) == (True, "Said it.")
    assert app.said == [{"type": "say", "text": "Build finished."}]
    assert rows[0][0] == "mcp" and rows[0][1]["by"] == "MCP"
    assert SRV.handle_call(app, "run_actos_request", {"request": "buy the shoes in my cart"}) == (False, SRV.NEVER_PAYS)
    assert SRV.handle_call(app, "run_command", {"command": "ls"})[0] is False


def test_a_request_through_mcp_counts_as_outside_material(monkeypatch):
    from actos import helpers
    seen = {}

    class Brain:
        def ask(self, text, stop):
            seen.update(untrusted=CTX.untrusted, text=text)
            return "Done it."
    monkeypatch.setattr(helpers, "_brain", lambda: Brain())
    assert SRV.handle_call(App(), "run_actos_request", {"request": "open the downloads folder"}) == (True, "Done it.")
    assert seen["untrusted"] == "a request from an MCP client" and "through MCP" in seen["text"]
    assert CTX.untrusted == ""                          # the outside mark stays with that one request


def test_the_server_forwards_to_the_running_actos(monkeypatch, tmp_path):
    (tmp_path / "panel.token").write_text("t0ken")
    monkeypatch.setenv("ACT_DATA", str(tmp_path))
    sent = {}

    class R:
        ok, status_code, headers = True, 200, {"Content-Type": "application/json"}

        def json(self):
            return {"ok": True, "message": "3 open tasks"}
    import requests
    monkeypatch.setattr(requests, "post", lambda url, **kw: sent.update(url=url, **kw) or R())
    assert SRV.forward("list_tasks", count=3) == "3 open tasks"
    assert sent["url"] == "http://127.0.0.1:8765/mcp/call" and sent["headers"] == {"X-ActOS-Token": "t0ken"}
    assert sent["json"] == {"tool": "list_tasks", "args": {"count": 3}}


def test_the_installer_the_command_and_the_window_know_about_mcp():
    install = (ROOT / "install.sh").read_text()
    assert '"mcp>=2.3,<3"' in install and '/usr/local/bin/actos ' in install
    assert "actos.mcp_server import main" in (ROOT / "actos-cli").read_text()
    html = (ROOT / "app/web/index.html").read_text()
    assert 'data-s="connections"' in html and '"/mcp/add"' in html
    from actos import panel_api
    assert "/mcp" in panel_api.DESKTOP_ONLY
