"""3.5: the connection watchdog, and a Wi-Fi fix."""
import subprocess
from pathlib import Path

from engine import network as N


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def watchdog(states):
    clock, told, back, fixed = Clock(), [], [], []
    seq = iter(states)
    w = N.Watchdog(notify=told.append, on_back=back.append, checker=lambda: next(seq), fixer=fixed.append, clock=clock)
    return w, clock, told, back, fixed


def step(w, clock, seconds):
    clock.t += seconds
    w.next_check = 0
    return w.tick()


def test_a_short_blip_stays_quiet():
    w, clock, told, back, fixed = watchdog(["no_dns", "online"])
    step(w, clock, 1)
    step(w, clock, 20)
    assert told == [] and fixed == [] and back == [20]


def test_a_longer_break_is_repaired_then_explained_then_reported_back():
    w, clock, told, back, fixed = watchdog(["no_dns"] * 6 + ["online"])
    step(w, clock, 1)                      # break starts
    step(w, clock, 50)                     # after 45 s: repair
    assert fixed == ["no_dns"]
    step(w, clock, 30)
    step(w, clock, 50)                     # after 2 minutes: you're told, once
    step(w, clock, 50)
    assert len(told) == 1 and "name lookup" in told[0]
    step(w, clock, 10)
    step(w, clock, 10)                     # back
    assert back and "back after" in told[-1] and fixed == ["no_dns"]


def test_the_three_kinds_of_break_are_told_apart(monkeypatch):
    monkeypatch.setattr(N, "wifi_connected", lambda: False)
    assert N.check() == "no_wifi"
    monkeypatch.setattr(N, "wifi_connected", lambda: True)
    monkeypatch.setattr(N, "names_found", lambda timeout=5: False)
    monkeypatch.setattr(N, "internet_answers", lambda timeout=4: True)
    assert N.check() == "no_dns"
    monkeypatch.setattr(N, "internet_answers", lambda timeout=4: False)
    assert N.check() == "no_internet"
    monkeypatch.setattr(N, "names_found", lambda timeout=5: True)
    assert N.check() == "online"


def test_repairs_reconnect_wifi_and_reset_the_name_lookup(monkeypatch):
    calls = []

    def run(cmd, timeout=15):
        calls.append(" ".join(cmd))
        out = "netplan-wlo1-HomeWiFi:802-11-wireless:yes\n" if "AUTOCONNECT" in cmd[-2] or "AUTOCONNECT" in " ".join(cmd) else ""
        return subprocess.CompletedProcess(cmd, 0, out, "")
    monkeypatch.setattr(N, "_run", run)
    monkeypatch.setattr(N.shutil, "which", lambda name: "/usr/bin/" + name)
    assert N.repair("no_wifi") == ["reconnected to netplan-wlo1-HomeWiFi"]
    assert "nmcli connection up netplan-wlo1-HomeWiFi" in calls
    assert N.repair("no_dns") == ["cleared the name cache", "restarted the name lookup"]


def test_downloads_wait_for_the_connection_and_restart_when_it_is_back(tmp_path, monkeypatch):
    import threading
    from datetime import datetime, timedelta
    from actos import settings
    from actos.calendar_ics import Calendar
    from actos.core import ActOS
    from actos.mail import Mail
    from actos.sources import DocumentWatcher
    from actos.store import Store

    class Brain:
        lock = threading.RLock()
    store = Store(tmp_path / "t.db")
    app = ActOS(store, Calendar(""), Mail(), DocumentWatcher(store, ""), Brain())
    app.deliver = lambda x: None
    started = []
    monkeypatch.setattr(settings, "set_brain", lambda a, m=None, mode=None, mix=None: started.append(m) or (True, "Downloading"))
    monkeypatch.setattr(settings, "two_brains", lambda a: None)
    store.set_state("big_brain_pending", "qwen3.5:9b")
    store.set_state("big_brain_retry_at", (datetime.now() + timedelta(minutes=30)).isoformat())
    app.network.state = "no_dns"
    assert settings.retry_download(app) is None and not started          # offline: the retry isn't used up
    app.back_online(300)                                                  # the connection is back
    app.network.state = "online"
    settings.retry_download(app)
    assert started == ["qwen3.5:9b"]                                      # right away, not in 30 minutes


def test_the_wifi_fix_script_is_valid_and_installed():
    root = Path(__file__).resolve().parents[1]
    assert subprocess.run(["bash", "-n", str(root / "tools/wifi-fix.sh")]).returncode == 0
    assert "wifi-fix.sh" in (root / "install.sh").read_text()
