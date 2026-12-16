"""Version 31: updates and admin commands work from the background, without a terminal window."""
import subprocess
import threading
import time
import zipfile
from datetime import datetime

import pytest

from actos import updates
from engine import tools as T


def fake_sudo_script(tmp_path, exit_code=0):
    script = tmp_path / "fake-update.sh"
    script.write_text("#!/bin/bash\nprintf '[sudo] password for sam: '\nread -rs pw\necho\n"
                      "[ \"$pw\" = secret ] || { echo 'Sorry, try again.'; exit 1; }\n"
                      "echo '==> Copying ActOS'\necho '==> Installing the browser'\n"
                      f"echo \"noninteractive=$ACTOS_NONINTERACTIVE\"\nexit {exit_code}\n")
    script.chmod(0o755)
    return script


def test_the_password_dialog_answers_sudo_without_a_terminal(tmp_path):
    asked, steps = [], []
    code = updates.run_with_password([str(fake_sudo_script(tmp_path))], tmp_path / "update.log", steps.append,
                                     ask=lambda title: asked.append(title) or "secret")
    log = (tmp_path / "update.log").read_text()
    assert code == 0 and len(asked) == 1
    assert steps == ["Copying ActOS", "Installing the browser"]
    assert "noninteractive=1" in log            # the installer won't ask its own questions during an update
    assert "secret" not in log                  # the password is never written down


def test_closing_the_password_dialog_stops_the_update(tmp_path):
    code = updates.run_with_password([str(fake_sudo_script(tmp_path))], tmp_path / "update.log", None, ask=lambda t: None)
    assert code != 0


def test_install_now_runs_in_the_background_and_reports(tmp_path, monkeypatch):
    monkeypatch.setattr(updates.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0))   # sudo -n true: allowed
    monkeypatch.setattr(updates, "run_with_password", lambda cmd, log, status=None, ask=None: (status("Copying ActOS"), 0)[1])
    from engine import config
    monkeypatch.setattr(config, "DATA", tmp_path)
    done, steps = threading.Event(), []
    assert updates.start_installer("/x/actos.zip", lambda ok: done.set(), steps.append)
    assert done.wait(5)
    assert steps[0] == "Starting the update…" and "Copying ActOS" in steps and steps[-1].startswith("Update installed")


def test_a_failed_update_says_why(tmp_path, monkeypatch):
    monkeypatch.setattr(updates.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0))
    from engine import config
    monkeypatch.setattr(config, "DATA", tmp_path)

    def failing(cmd, log, status=None, ask=None):
        log.write_text("==> Installing packages\nE: Unable to locate package foo\n")
        return 100
    monkeypatch.setattr(updates, "run_with_password", failing)
    done, steps = threading.Event(), []
    updates.start_installer("/x/actos.zip", lambda ok: done.set(), steps.append)
    assert done.wait(5) and "Unable to locate package foo" in steps[-1]


# ------------------------------------------------------------------ commands from the background
def test_sudo_needs_no_terminal(monkeypatch):
    monkeypatch.setattr(T.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0))
    cmd, env = T.prepare_command("sudo apt install vlc")
    assert cmd == "sudo -n apt -y install vlc" and env["DEBIAN_FRONTEND"] == "noninteractive"
    monkeypatch.setattr(T.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1))   # no password-free rights
    monkeypatch.setattr(T.shutil, "which", lambda name: "/usr/bin/zenity")
    cmd, env = T.prepare_command("sudo apt-get upgrade")
    assert cmd == "sudo -A apt-get -y upgrade" and env["SUDO_ASKPASS"].endswith("askpass.sh")


def test_long_installs_run_in_the_background_and_report_back(monkeypatch):
    monkeypatch.setattr(T, "_run_shell", lambda cmd, env, timeout: (time.sleep(0.2), (0, "Setting up vlc ... done"))[1])
    monkeypatch.setattr(T.CTX, "confirm", lambda q: True)
    told = []
    monkeypatch.setattr(T.CTX, "notify", told.append)
    reply = T.REGISTRY["run_command"]["fn"](command="sudo apt install vlc")
    assert reply.startswith("Started in the background")
    for _ in range(40):
        if told:
            break
        time.sleep(0.05)
    assert told == ["Done: sudo apt install vlc"]


def test_short_commands_still_answer_right_away(monkeypatch):
    monkeypatch.setattr(T.CTX, "confirm", lambda q: True)
    assert T.REGISTRY["run_command"]["fn"](command="echo hello").startswith("exit code 0\nhello")


def test_a_clear_message_when_admin_rights_are_missing(monkeypatch):
    monkeypatch.setattr(T.CTX, "confirm", lambda q: True)
    monkeypatch.setattr(T, "_run_shell", lambda c, e, t: (1, "sudo: a password is required"))
    assert "run the ActOS installer once" in T.REGISTRY["run_command"]["fn"](command="sudo systemctl restart bluetooth")


# ------------------------------------------------------------------ updates install by themselves after one yes
def test_after_one_yes_updates_are_still_asked_about(tmp_path, monkeypatch):
    import actos.core as core
    from actos.calendar_ics import Calendar
    from actos.mail import Mail
    from actos.sources import DocumentWatcher
    from actos.store import Store

    class Brain:
        lock = threading.RLock()
    store = Store(tmp_path / "t.db")
    app = core.ActOS(store, Calendar(""), Mail(), DocumentWatcher(store, ""), Brain())
    app.deliver = lambda x: None
    started = []
    monkeypatch.setattr(core, "start_installer", lambda path, finished=None, status=None: started.append(path) or True)
    (tmp_path / "Downloads").mkdir()
    with zipfile.ZipFile(tmp_path / "Downloads" / "actos.zip", "w") as z:
        z.writestr("actos-os/VERSION", "31\n")
    monkeypatch.setattr(updates, "HOME", tmp_path)
    monkeypatch.setattr(updates, "installed_version", lambda: 30)
    monkeypatch.setattr(updates, "search_folders", lambda: [tmp_path / "Downloads"])
    app.check_update(datetime.now())
    assert not started and app.pending                       # the first time: asked
    ok, msg = app.install_update()                           # you tap Install now
    assert ok and len(started) == 1 and app.panel_state()["update"]["running"]
    assert "already being installed" in app.install_update()[1]   # tapping again doesn't start a second one
    app.update_running = False
    with zipfile.ZipFile(tmp_path / "Downloads" / "actos (1).zip", "w") as z:
        z.writestr("actos-os/VERSION", "32\n")
    app.pending = None
    app.check_update(datetime.now())
    # 4.2: no more silent installs after one yes: a newer version is asked about again
    assert len(started) == 1 and app.pending
