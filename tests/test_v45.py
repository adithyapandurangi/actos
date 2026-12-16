"""Version 4.5: the phone from anywhere, through Tailscale. No real tailscale command runs: its answers are fakes."""
import threading
import urllib.error
import urllib.request

import pytest

from actos import phone

NAME = "actos.tail1234.ts.net"


def fake_tailscale(monkeypatch, state="Running", https=True):
    calls = []

    def answer(*args, timeout=4):
        calls.append(args)
        if args == ("status",):
            return {"BackendState": state, "Self": {"TailscaleIPs": ["100.101.102.103", "fd7a::1"],
                                                    "DNSName": NAME + ".", "Online": True}}
        if args == ("serve", "status"):
            target = f"http://127.0.0.1:{phone.remote_port()}"
            return {"Web": {f"{NAME}:443": {"Handlers": {"/": {"Proxy": target}}}}} if https else {}
        return {}
    monkeypatch.setattr(phone, "_tailscale_json", answer)
    phone._ts.update(at=0.0, info={})
    return calls


def test_the_tailscale_address_is_found_and_https_preferred(monkeypatch):
    fake_tailscale(monkeypatch)
    assert phone.tailscale() == {"ip": "100.101.102.103", "name": NAME, "https": True}
    assert phone.anywhere_url() == f"https://{NAME}/"


def test_without_https_the_plain_tailscale_address_is_used(monkeypatch):
    monkeypatch.setenv("ACT_PANEL_PORT", "8765")
    fake_tailscale(monkeypatch, https=False)
    assert phone.anywhere_url() == "http://100.101.102.103:8765/"


@pytest.mark.parametrize("state", ["NeedsLogin", "Stopped"])
def test_signed_out_tailscale_offers_nothing(monkeypatch, state):
    fake_tailscale(monkeypatch, state=state)
    assert phone.tailscale() == {} and phone.anywhere_url() == ""


def test_no_tailscale_installed_offers_nothing(monkeypatch):
    import shutil
    monkeypatch.setattr(shutil, "which", lambda name: None)
    phone._ts.update(at=0.0, info={})
    assert phone.tailscale() == {}


def test_the_answer_is_kept_for_30_seconds(monkeypatch):
    calls = fake_tailscale(monkeypatch)
    phone.tailscale()
    phone.tailscale()
    assert calls.count(("status",)) == 1


def test_the_phone_page_shows_the_address_only_while_phone_access_is_on(monkeypatch, tmp_path):
    fake_tailscale(monkeypatch)
    monkeypatch.setattr(phone, "enabled", lambda: False)
    assert phone.status()["anywhere"] == ""
    monkeypatch.setattr(phone, "enabled", lambda: True)
    st = phone.status()
    assert st["anywhere"] == f"https://{NAME}/" and st["tailscale"] and st["https"]


# ------------------------------------------------------------------ the listeners
def http(port, path, headers=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


@pytest.fixture
def panel(tmp_path, monkeypatch):
    from actos import panel_api
    monkeypatch.setenv("ACT_PANEL_PORT", "0")
    monkeypatch.setattr(panel_api, "_CURRENT", {"app": panel_api.Starting(), "server": None})
    monkeypatch.setattr(panel_api, "TOKEN_FILE", tmp_path / "panel.token")
    monkeypatch.setattr(phone, "enabled", lambda: False)
    monkeypatch.setattr(phone, "remote_port", lambda: 0)
    monkeypatch.setattr(phone, "lan_ip", lambda: "127.0.0.1")
    return panel_api


def make_app(tmp_path):
    from actos.calendar_ics import Calendar
    from actos.core import ActOS
    from actos.mail import Mail
    from actos.sources import DocumentWatcher
    from actos.store import Store

    class Brain:
        lock = threading.RLock()
        llm = object()
    store = Store(tmp_path / "t.db")
    return ActOS(store, Calendar(""), Mail(), DocumentWatcher(store, ""), Brain())


def test_the_https_listener_counts_as_a_phone_even_from_this_laptop(panel, monkeypatch, tmp_path):
    """Tailscale's https address forwards from 127.0.0.1: the laptop's secret must not make it the desktop there."""
    fake_tailscale(monkeypatch)
    monkeypatch.setattr(phone, "tailscale", lambda fresh=False: {"ip": "", "name": NAME, "https": True})
    server = panel.start(make_app(tmp_path))
    try:
        assert panel._CURRENT.get("tailscale-https") is None          # phone access off: nothing extra
        monkeypatch.setattr(phone, "enabled", lambda: True)
        monkeypatch.setattr(phone, "valid", lambda tok: tok == "phonetoken")
        panel.sync_lan()
        remote = panel._CURRENT["tailscale-https"]
        assert remote is not None and remote.remote
        rport, lport = remote.server_address[1], server.server_address[1]
        desktop = {"X-ActOS-Token": panel.token()}
        assert http(lport, "/cloud", desktop) == 200                  # the real window on this laptop
        assert http(rport, "/cloud", desktop) == 403                  # the same secret through the proxy: refused
        assert http(rport, "/state", {"X-ActOS-Token": "phonetoken"}) == 200     # a paired phone checks its tasks
        assert http(rport, "/cloud", {"X-ActOS-Token": "phonetoken"}) == 403     # but changes no settings
        assert http(rport, "/state") == 403                           # and nobody without a key gets in
        monkeypatch.setattr(phone, "enabled", lambda: False)
        panel.sync_lan()
        assert panel._CURRENT.get("tailscale-https") is None          # off again: the listener is gone
    finally:
        server.shutdown()
        server.server_close()


def test_switching_phone_access_sets_up_and_removes_the_https_address(monkeypatch):
    import subprocess
    import shutil
    from actos import settings
    ran = []
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: ran.append(cmd) or subprocess.CompletedProcess(cmd, 0, "", ""))
    state = {"https": False}
    monkeypatch.setattr(phone, "tailscale", lambda fresh=False: {"ip": "100.1.2.3", "name": NAME, "https": state["https"]})
    phone.set_enabled(True)
    assert ran[-1][:3] == ["tailscale", "serve", "--bg"] and ran[-1][-1].startswith("http://127.0.0.1:")
    state["https"] = True
    phone.set_enabled(False)
    assert ran[-1] == ["tailscale", "serve", "--https=443", "off"]
    assert settings.load().get("phones") == []


def test_the_phone_settings_explain_away_from_home():
    from pathlib import Path
    html = (Path(__file__).resolve().parents[1] / "app" / "web" / "index.html").read_text()
    assert "Away from home" in html and "Tailscale app on your phone" in html and "w=anywhere" in html
