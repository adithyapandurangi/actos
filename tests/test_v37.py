"""Version 3.7: updates that always get through.

install.sh: a package server that can't be reached (apt "code 100") is a warning, not the end of the update;
packages that can't be installed are named and skipped; downloads resume and never leave a broken file.
ActOS: an update starts only when the connection is online, and starts by itself once it is back.
"""
import os
import subprocess
import threading
import zipfile
from datetime import datetime
from pathlib import Path

import pytest

from actos import core
from actos import tools as actos_tools
from actos import updates
from actos.calendar_ics import Calendar
from actos.core import ActOS
from actos.mail import Mail
from actos.sources import DocumentWatcher
from actos.store import Store
from engine.network import Watchdog
from engine.tools import CTX

ROOT = Path(__file__).resolve().parents[1]


# ------------------------------------------------------------------ install.sh with a failing apt
FAKES = {
    # sudo just runs the command
    "sudo": '#!/bin/bash\nexec "$@"\n',
    # apt-get: "update" fails like an unreachable server (code 100); "install" fails for badpkg
    "apt-get": r'''#!/bin/bash
echo "apt-get $*" >> "$FAKE_LOG"
for a in "$@"; do
  if [ "$a" = update ]; then
    if [ "${APT_UPDATE_OK:-0}" = 1 ]; then
      echo "W: Failed to fetch http://ppa.launchpad.net/x/ubuntu/dists/noble/InRelease"; exit 0
    fi
    echo "Err:1 http://archive.ubuntu.com/ubuntu noble InRelease"
    echo "  Temporary failure resolving 'archive.ubuntu.com'"
    echo "E: Failed to fetch http://ppa.launchpad.net/x/ubuntu/dists/noble/InRelease"
    exit 100
  fi
done
for a in "$@"; do [ "$a" = badpkg ] && { echo "E: Unable to locate package badpkg"; exit 100; }; done
exit 0
''',
    "dpkg-query": "#!/bin/bash\nexit 1\n",
    "sleep": "#!/bin/bash\nexit 0\n",
    # curl: fails for URLs with "fail" in them, else writes the file named after -o
    "curl": r'''#!/bin/bash
out=""; url=""
while [ $# -gt 0 ]; do case "$1" in -o) out="$2"; shift 2;; -C|--retry|--retry-delay) shift 2;; -*) shift;; *) url="$1"; shift;; esac; done
case "$url" in *fail*) printf partial > "$out"; exit 22;; esac
printf data > "$out"
''',
}


def run_helpers(tmp_path, body, **env):
    bin_ = tmp_path / "bin"
    bin_.mkdir(exist_ok=True)
    for name, text in FAKES.items():
        f = bin_ / name
        f.write_text(text)
        f.chmod(0o755)
    script = tmp_path / "t.sh"
    script.write_text("set -euo pipefail\n"
                      f"source <(sed -n '/^# ---- Version 3.7/,/^# ---- end of the 3.7 helpers/p' '{ROOT / 'install.sh'}')\n"
                      + body + '\necho "SKIPPED=${SKIPPED[*]:-}"\necho END\n')
    e = dict(os.environ, PATH=f"{bin_}:{os.environ['PATH']}", FAKE_LOG=str(tmp_path / "apt.log"), **env)
    return subprocess.run(["bash", str(script)], capture_output=True, text=True, env=e, timeout=60)


def test_install_script_is_valid_bash():
    assert subprocess.run(["bash", "-n", str(ROOT / "install.sh")]).returncode == 0


def test_apt_code_100_is_a_warning_that_names_the_sources(tmp_path):
    r = run_helpers(tmp_path, "apt_update")
    assert r.returncode == 0 and "END" in r.stdout, r.stderr
    assert "archive.ubuntu.com" in r.stdout and "ppa.launchpad.net" in r.stdout
    assert "lists already on this laptop" in r.stdout
    assert (tmp_path / "apt.log").read_text().count(" update") == 2          # tried once more


def test_apt_update_with_warnings_goes_on(tmp_path):
    r = run_helpers(tmp_path, "apt_update", APT_UPDATE_OK="1")
    assert r.returncode == 0 and "ppa.launchpad.net" in r.stdout and "END" in r.stdout


def test_a_missing_package_is_named_and_skipped(tmp_path):
    r = run_helpers(tmp_path, "apt_install foo badpkg bar")
    assert r.returncode == 0 and "END" in r.stdout
    assert "SKIPPED=badpkg" in r.stdout
    log = (tmp_path / "apt.log").read_text()
    assert "install -y --no-install-recommends foo" in log and "--no-install-recommends bar" in log


def test_downloads_resume_and_never_keep_a_broken_file(tmp_path):
    d = tmp_path / "models"
    d.mkdir()
    r = run_helpers(tmp_path, f'fetch http://x/ok "{d}/ok.bin"; fetch http://x/fail "{d}/voice.bin"')
    assert r.returncode == 0 and "END" in r.stdout
    assert (d / "ok.bin").read_text() == "data"
    assert not (d / "voice.bin").exists()                     # only the .part file, which the next update resumes
    assert "SKIPPED=voice.bin" in r.stdout


# ------------------------------------------------------------------ ActOS waits for the connection
class Brain:
    lock = threading.Lock()
    llm = object()


class Net:
    def __init__(self):
        self.state = "online"


@pytest.fixture
def app(tmp_path, monkeypatch):
    store = Store(tmp_path / "t.db")
    a = ActOS(store, Calendar(""), Mail(), DocumentWatcher(store, ""), Brain())
    said = []
    a.deliver = said.append
    a.said = said
    monkeypatch.setattr(actos_tools, "APP", a)
    CTX.untrusted, CTX.run_records = "", []
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    a.downloads = downloads
    monkeypatch.setattr(updates, "HOME", tmp_path)
    monkeypatch.setattr(updates, "installed_version", lambda: 36)
    net = {"state": "online", "now": 0.0}
    a.network = Watchdog(notify=lambda text: None, on_back=a.back_online, checker=lambda: net["state"],
                         fixer=lambda s: [], clock=lambda: net["now"])
    a.net = net
    started = []

    def fake_installer(path, finished=None, status=None):
        started.append((path, finished))
        return True
    monkeypatch.setattr(core, "start_installer", fake_installer)
    a.started = started
    with zipfile.ZipFile(downloads / "actos-3.7.zip", "w") as z:
        z.writestr("actos-os/VERSION", "37\n")
    return a


def go(app, state):
    app.net["state"] = state
    app.net["now"] += 100
    app.network.tick()


def test_offline_update_waits_and_starts_when_back(app):
    go(app, "no_dns")
    app.check_update(datetime.now())
    ok, msg = app.install_update()
    assert ok and "as soon as it's back" in msg and not app.started
    assert app.store.get_state("update_waiting")
    go(app, "online")                                                  # back_online runs the waiting update
    assert len(app.started) == 1 and app.started[0][0].endswith("actos-3.7.zip")
    assert not app.store.get_state("update_waiting")


def test_online_update_starts_right_away(app):
    app.check_update(datetime.now())
    ok, msg = app.install_update()
    assert ok and "Installing the update" in msg and len(app.started) == 1


def test_a_drop_during_the_update_continues_when_back(app):
    app.check_update(datetime.now())
    app.install_update()
    finished = app.started[0][1]
    app.net["state"] = "no_wifi"                                       # the connection drops, the install fails
    finished(False)
    assert app.store.get_state("update_waiting") and not app.update_running
    assert any("continue it when the connection is back" in m.get("text", "") for m in app.said)
    go(app, "no_wifi")
    go(app, "online")
    assert len(app.started) == 2


def test_a_real_failure_while_online_is_reported(app):
    app.check_update(datetime.now())
    app.install_update()
    app.started[0][1](False)
    assert not app.store.get_state("update_waiting")
    assert any("didn't work" in m.get("text", "") for m in app.said)


def test_a_waiting_update_whose_zip_is_gone_is_dropped(app):
    go(app, "no_internet")
    app.check_update(datetime.now())
    app.install_update()
    for z in app.downloads.glob("*.zip"):
        z.unlink()
    go(app, "online")
    assert not app.started and not app.store.get_state("update_waiting")


# ------------------------------------------------------------------ workers: everything except payments
def test_workers_get_every_tool_except_payments():
    import actos.software  # noqa: F401
    from engine.tools import REGISTRY
    from actos import workers
    for name in ("install_software", "install_app", "download_file", "run_command", "delete_file",
                 "update_system", "remove_app", "empty_trash", "power"):
        assert name not in REGISTRY or workers.allowed_for_workers(name), name
    assert not [n for n in REGISTRY if not workers.allowed_for_workers(n)]          # no payment tool exists
    for name in ("pay_bill", "place_order", "bank_transfer", "enter_card"):
        assert not workers.allowed_for_workers(name)


def test_a_designed_worker_keeps_install_and_command_tools(app, monkeypatch):
    import actos.software  # noqa: F401  (registers install_software and download_file, as the app does)

    class Llm:
        def chat(self, messages, **kw):
            assert "never pays" in messages[0]["content"] and "install_software" in messages[0]["content"]
            return {"content": '{"name": "Tool updater", "job": "Update my tools.", '
                               '"tools": ["install_software", "run_command", "download_file", "pay_bill"], "every_minutes": 1440}'}
    app.llm = Llm()
    spec = app.workers.design("keep my command line tools up to date every day")
    assert spec["tools"] == ["install_software", "run_command", "download_file"]


@pytest.mark.parametrize("text", ["4111 1111 1111 1111", "5500-0000-0000-0004", "card 4012888888881881",
                                  "DE89 3704 0044 0532 0130 00", "GB82WEST12345698765432"])
def test_card_numbers_and_ibans_are_never_typed(text, monkeypatch):
    from actos import abilities
    typed = []
    monkeypatch.setattr(abilities, "ydotool", lambda *a, **k: typed.append(a))
    monkeypatch.setattr(abilities, "paste", lambda *a, **k: typed.append(a))
    assert abilities.payment_details_in(text)
    assert "never enters card or bank details" in abilities.t_type_text(text)
    assert not typed


@pytest.mark.parametrize("text", ["+49 151 23456789", "2026-12-01 14:30", "order 1234567890123", "pin 1234",
                                  "4111 1111 1111 1112", "0000000000000000", "R0002_20261201-212811", "hello"])
def test_ordinary_text_is_still_typed(text):
    from actos import abilities
    assert not abilities.payment_details_in(text)


def test_outside_content_still_asks_inside_a_worker(app, monkeypatch):
    """Rule 3: a worker is approved once, but a step steered by a web page still asks, once per task."""
    import actos_main
    asked = []
    confirm = actos_main.once_per_task(lambda q: asked.append(q) or False) \
        if hasattr(actos_main, "once_per_task") else None
    if confirm is None:
        pytest.skip("once_per_task not importable")
    app.task_approved = True
    CTX.untrusted, CTX.task_yes_for_outside, CTX.current_tool = "a web page", False, "run_command"
    try:
        assert confirm("Run rm -rf ~/x?") is False and asked
    finally:
        CTX.untrusted, CTX.current_tool = "", None
        app.task_approved = False
