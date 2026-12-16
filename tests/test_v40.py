"""Version 4.0: long installs carry on in the background, with progress, no time limit, and Stop.

Fake install scripts in a home folder of their own play each case; nothing real is installed.
"""
import threading
import time
import zipfile

import pytest

from engine.tools import CTX, REGISTRY
from test_v36 import home  # noqa: F401  (the home-folder fixture)


def wait_for(check, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        time.sleep(0.05)
    return False


def project(home, name="falcon-studio", script="echo done\n"):
    folder = home.dl / name
    folder.mkdir()
    (folder / "install.sh").write_text("#!/bin/bash\n" + script)
    return folder


@pytest.fixture
def said(home, monkeypatch):
    messages = []
    monkeypatch.setattr(CTX, "notify", messages.append)
    monkeypatch.setattr(home.SW, "GRACE", 0.5)
    yield messages
    for cancel in list(home.SW.RUNNING.values()):
        cancel.set()
    wait_for(lambda: not home.SW.RUNNING, 10)


def test_a_quick_install_still_answers_right_away(home, said):
    project(home)
    out = home.SW.t_install_software("Falcon Studio")
    assert out.startswith("Installed Falcon Studio with its own install script") and said == []


def test_a_long_install_moves_to_the_background_and_says_when_done(home, said):
    folder = project(home, script="echo step one\nsleep 2\necho step two\ntouch installed\n")
    started = time.time()
    out = home.SW.t_install_software("Falcon Studio")
    assert time.time() - started < 2 and "continues in the background" in out and "stop the installation" in out
    assert not (folder / "installed").exists()
    assert wait_for(lambda: said, 15)
    assert said[0].startswith("Installed Falcon Studio") and (folder / "installed").exists()
    assert not home.SW.RUNNING


def test_asking_again_while_it_runs_does_not_start_a_second_install(home, said):
    project(home, script="sleep 3\n")
    home.SW.t_install_software("Falcon Studio")
    assert "already being installed" in home.SW.t_install_software("Falcon Studio")


def test_progress_is_reported_now_and_then(home, said, monkeypatch):
    monkeypatch.setattr(home.SW, "PROGRESS_EVERY", 0.5)
    project(home, script="for i in 1 2 3 4 5 6; do echo building part $i; sleep 0.4; done\n")
    home.SW.t_install_software("Falcon Studio")
    assert wait_for(lambda: any(m.startswith("Installed") for m in said), 15)
    progress = [m for m in said if m.startswith("Still installing")]
    assert progress and "building part" in progress[0]


def test_a_failed_background_install_says_why(home, said):
    project(home, script="sleep 1\necho 'E: Unable to locate package libfoo' >&2\nexit 3\n")
    home.SW.t_install_software("Falcon Studio")
    assert wait_for(lambda: said, 15)
    assert "didn't work" in said[0] and "libfoo" in said[0]


def test_there_is_no_one_hour_limit_any_more(home, said, monkeypatch):
    real_time = time.time
    monkeypatch.setattr(home.SW.time, "time", lambda: real_time() + 7200 if threading.current_thread().name.startswith("install") else real_time())
    project(home, script="sleep 1\n")
    home.SW.t_install_software("Falcon Studio")
    assert wait_for(lambda: said, 15) and said[0].startswith("Installed")


def test_stop_the_installation_ends_it_and_what_it_started(home, said):
    folder = project(home, script="sleep 30 && touch never\n")
    home.SW.t_install_software("Falcon Studio")
    assert "stop_install" in REGISTRY
    out = home.SW.t_stop_install("falcon")
    assert "Stopping the installation of Falcon Studio" in out
    assert wait_for(lambda: said, 15) and said[0] == "Stopped the installation of Falcon Studio."
    time.sleep(0.3)
    assert not (folder / "never").exists()
    assert home.SW.t_stop_install() == "No installation is running."


def test_the_stop_button_of_the_request_also_ends_it(home, said, monkeypatch):
    stop = threading.Event()
    monkeypatch.setattr(CTX, "stop", stop)
    project(home, script="sleep 30\n")
    home.SW.t_install_software("Falcon Studio")
    monkeypatch.setattr(CTX, "stop", threading.Event())     # a later request has its own Stop
    stop.set()
    assert wait_for(lambda: said, 15) and said[0].startswith("Stopped the installation")


def test_the_unpacked_folder_is_preferred_over_its_zip(home, said):
    with zipfile.ZipFile(home.dl / "falcon-studio.zip", "w") as z:
        z.writestr("falcon-studio/install.sh", "#!/bin/bash\ntouch from-zip\n")
    folder = project(home, script="touch from-folder\n")
    found = home.SW.find_local("Falcon Studio")
    assert found[0] == folder and (home.dl / "falcon-studio.zip") not in found
    out = home.SW.t_install_software("Falcon Studio")
    assert out.startswith("Installed") and (folder / "from-folder").exists()
    assert not (home.path / "Applications" / "falcon-studio").exists()      # the zip wasn't unpacked again


def test_a_zip_without_its_folder_is_still_found(home):
    with zipfile.ZipFile(home.dl / "falcon-studio.zip", "w") as z:
        z.writestr("falcon-studio/install.sh", "#!/bin/bash\n")
    assert home.SW.find_local("Falcon Studio") == [home.dl / "falcon-studio.zip"]
