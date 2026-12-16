"""Version 23: a new version found while ActOS runs is offered right away (before, it only became a silent task)."""
import threading
import zipfile
from datetime import datetime, timedelta

import pytest

from actos import core
from actos import tools as actos_tools
from actos import updates
from actos.calendar_ics import Calendar
from actos.core import ActOS
from actos.mail import Mail
from actos.sources import DocumentWatcher
from actos.store import Store
from engine.tools import CTX


class Brain:
    lock = threading.Lock()
    llm = object()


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
    monkeypatch.setattr(updates, "installed_version", lambda: 22)
    return a


def new_zip(app, version, name="actos.zip"):
    path = app.downloads / name
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("actos-os/VERSION", f"{version}\n")
    return path


def questions(app):
    return [x for x in app.said if x.get("type") == "ask" and "version" in x["text"]]


def test_a_version_found_while_running_is_offered_right_away(app):
    app.check_update(datetime.now())                  # nothing yet
    assert not questions(app) and app.update_available is None
    new_zip(app, 23)                                  # you download it while ActOS runs
    app.check_update(datetime.now())                  # the background check (every 20 seconds), no restart
    assert len(questions(app)) == 1 and "version 2.3" in questions(app)[0]["text"]
    assert app.panel_state()["update"]["build"] == 23   # the banner on the home screen


def test_asked_only_once_per_version(app):
    new_zip(app, 23)
    app.check_update(datetime.now())
    app.pending = None                                # you answered "later"
    app.check_update(datetime.now() + timedelta(minutes=1))
    assert len(questions(app)) == 1
    new_zip(app, 24, "actos (1).zip")                 # an even newer one: asked again
    app.check_update(datetime.now() + timedelta(minutes=2))
    assert len(questions(app)) == 2 and "version 2.4" in questions(app)[-1]["text"]


def test_quiet_time_keeps_the_banner_but_no_question(app):
    app.focus_until = datetime.now() + timedelta(hours=1)
    new_zip(app, 23)
    app.check_update(datetime.now())
    assert not questions(app) and app.panel_state()["update"]["build"] == 23


def test_install_now_starts_the_installer(app, monkeypatch):
    started = []
    monkeypatch.setattr(core, "start_installer", lambda path, finished=None, status=None: started.append(path) or True)
    new_zip(app, 23)
    app.check_update(datetime.now())
    ok, msg = app.install_update()
    assert ok and started and started[0].endswith("actos.zip") and "Installing" in msg


def test_install_now_without_a_new_version(app):
    ok, msg = app.install_update()
    assert not ok and "no new version" in msg


def test_older_or_same_version_is_never_offered(app):
    new_zip(app, 22)
    new_zip(app, 19, "actos-old.zip")
    app.check_update(datetime.now())
    assert not questions(app) and app.update_available is None


# ------------------------------------------------------------------ stop listening
import time

import numpy as np

from engine import audio


class FakeSource:
    """A microphone that delivers a quiet tone until it is closed."""
    opened = 0

    def __init__(self):
        self.name, self.alive = "Test microphone", False

    def open(self, feed):
        FakeSource.opened += 1
        self.alive = True

        def run():
            while self.alive:
                feed((np.sin(np.arange(1280) / 8) * 800).astype(np.int16))
                time.sleep(0.08)
        threading.Thread(target=run, daemon=True).start()

    def close(self):
        self.alive = False


def test_stop_listening_closes_the_microphone_and_keeps_it_closed(monkeypatch):
    src = FakeSource()
    monkeypatch.setattr(audio.Mic, "_sources", lambda self: iter([src]))
    monkeypatch.setattr(audio, "_unmute_default_input", lambda: None)
    FakeSource.opened = 0
    mic = audio.Mic()
    assert mic.ok and FakeSource.opened == 1
    mic.pause()
    assert not src.alive and mic.paused and not mic.ok      # really closed, not just ignored
    time.sleep(4.5)                                          # longer than the watchdog's 3 seconds
    assert FakeSource.opened == 1 and not src.alive          # the watchdog left it closed
    mic.resume()
    time.sleep(0.5)
    assert src.alive and FakeSource.opened == 2 and mic.get(1) is not None
    mic.stop()


def test_listening_choice_is_remembered(app):
    assert app.listening is True and app.panel_state()["listening"] is True
    app.set_listening(False)
    assert app.listening is False and app.inputs.get_nowait() == ("listening", False)
    assert app.store.get_state("listening") == "0"           # kept across restarts


# ------------------------------------------------------------------ uploads
class Llm:
    def chat(self, messages, **kw):
        return {"content": "A bill from Stadtwerke for 84.20 euros, due on 10 November."}


@pytest.fixture
def upload_app(app, tmp_path, monkeypatch):
    monkeypatch.setattr(core.ActOS, "UPLOAD_DIR", tmp_path / "Documents" / "ActOS Uploads")
    app.llm = Llm()
    monkeypatch.setattr(core, "extract_tasks", lambda llm, material, label, extra="": [{
        "title": "Pay the Stadtwerke bill", "deadline": "2026-11-10T23:59", "effort_min": 10, "importance": 4,
        "consequence": "late fee", "category": "bills", "kind": "payment", "who": "together", "action": "Prepare the transfer"}])
    return app


def wait_for(cond, seconds=5):
    end = time.time() + seconds
    while time.time() < end and not cond():
        time.sleep(0.05)
    return cond()


def test_an_uploaded_letter_is_read_summarized_and_its_tasks_added(upload_app):
    path = upload_app.save_upload("Rechnung Oktober.txt", b"Stadtwerke Musterstadt\nRechnung Oktober\nBetrag: 84,20 EUR\nBitte bis 10.11.2026 ueberweisen.")
    assert path.parent == upload_app.UPLOAD_DIR and path.read_bytes().startswith(b"Stadtwerke")
    assert wait_for(lambda: any("I read Rechnung Oktober.txt" in m["text"] for m in upload_app.conversation))
    reply = [m["text"] for m in upload_app.conversation if "I read" in m["text"]][-1]
    assert "84.20 euros" in reply and "Pay the Stadtwerke bill" in reply
    assert any("Stadtwerke" in t["title"] for t in upload_app.store.all_open())
    assert upload_app.store.seen(upload_app.docs.key(path))   # the folder watcher won't read it a second time


def test_a_file_name_cannot_escape_the_uploads_folder(upload_app):
    path = upload_app.save_upload("../../etc/passwd", b"hello there, this is just a test file")
    assert path.parent == upload_app.UPLOAD_DIR and ".." not in path.name


def test_same_name_twice_keeps_both(upload_app):
    a = upload_app.save_upload("note.txt", b"first version of the note, long enough")
    b = upload_app.save_upload("note.txt", b"second version of the note, long enough")
    assert a != b and a.read_bytes() != b.read_bytes()


def test_a_recording_is_transcribed(upload_app, monkeypatch):
    from actos import phone
    monkeypatch.setattr(phone, "transcribe", lambda data: "Remember to call the landlord about the heating on Monday.")
    upload_app.save_upload("voice memo.m4a", b"\x00fake-audio")
    assert wait_for(lambda: any("I read voice memo.m4a" in m["text"] for m in upload_app.conversation))


def test_asking_about_the_upload_brings_its_text(upload_app):
    upload_app.save_upload("contract.txt", b"Rental contract: the deposit is 1800 euros, notice period three months.")
    assert wait_for(lambda: upload_app.last_upload.get("text"))
    assert "1800 euros" in actos_tools._last_upload("what does the document say about the deposit?")


# ------------------------------------------------------------------ version 25
def test_tick_done_drop_and_undo(app):
    tid = app.store.add_task("Renew the passport", source="voice")[0]
    ok, title = app.tick_task(tid, "done")
    assert ok and title == "Renew the passport" and app.store.get(tid)["status"] == "done"
    app.tick_task(tid, "undo")
    assert app.store.get(tid)["status"] == "open"
    app.tick_task(tid, "drop")
    assert app.store.get(tid)["status"] == "dismissed"
    assert not app.tick_task(999, "done")[0] and not app.tick_task(tid, "explode")[0]


def test_ticking_the_task_being_asked_about_clears_the_question(app):
    tid = app.store.add_task("Pay the bill", source="voice")[0]
    app.pending = {"task_id": tid, "time": datetime.now(), "text": "Pay the bill?"}
    app.tick_task(tid, "done")
    assert app.pending is None


def test_stop_listening_in_keyboard_mode_is_not_treated_as_a_request():
    import ast
    src = open("app/actos_main.py").read()
    tree = ast.parse(src)
    keyboard = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "keyboard_mode")
    code = ast.get_source_segment(src, keyboard)
    # the listening signal is handled before anything reaches the request handler
    assert code.index('kind == "listening"') < code.index("session.respond(value)")
    assert 'kind not in ("text", "answer")' in code


# ------------------------------------------------------------------ version 26: updates in any downloads folder
@pytest.fixture
def spanish_home(tmp_path, monkeypatch):
    (tmp_path / ".config").mkdir()
    (tmp_path / ".config/user-dirs.dirs").write_text('XDG_DOWNLOAD_DIR="$HOME/Descargas"\nXDG_DESKTOP_DIR="$HOME/Escritorio"\n')
    (tmp_path / "Descargas").mkdir()
    (tmp_path / "Escritorio").mkdir()
    monkeypatch.setattr(updates, "HOME", tmp_path)
    monkeypatch.setattr(updates, "installed_version", lambda: 24)
    real_run = updates.subprocess.run

    def no_xdg_tool(cmd, *a, **k):  # use the settings file, like a system without the xdg-user-dir tool
        if cmd and cmd[0] == "xdg-user-dir":
            raise OSError("not installed")
        return real_run(cmd, *a, **k)
    monkeypatch.setattr(updates.subprocess, "run", no_xdg_tool)
    return tmp_path


def write_zip(path, version):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("actos-os/VERSION", f"{version}\n")


def test_found_in_a_spanish_downloads_folder(spanish_home):
    write_zip(spanish_home / "Descargas" / "actos.zip", 26)
    assert updates.find_update() == (26, str(spanish_home / "Descargas" / "actos.zip"))


def test_found_with_capitals_and_on_the_desktop(spanish_home):
    write_zip(spanish_home / "Escritorio" / "ActOS (1).zip", 27)
    assert updates.find_update()[0] == 27


def test_the_newest_of_several_wins(spanish_home):
    write_zip(spanish_home / "Descargas" / "actos.zip", 25)
    write_zip(spanish_home / "Descargas" / "actos (2).zip", 26)
    write_zip(spanish_home / "Descargas" / "actos-old.zip", 19)
    assert updates.find_update()[0] == 26


def test_check_for_updates_says_where_it_looked_and_what_it_found(spanish_home):
    write_zip(spanish_home / "Descargas" / "actos.zip", 24)
    (spanish_home / "Descargas" / "actos-broken.zip").write_bytes(b"not a zip")
    text = updates.explain_search()
    assert "Installed: version 2.4" in text and "~/Descargas" in text
    assert "actos.zip in ~/Descargas: version 2.4, not newer" in text
    assert "can't read its version" in text


def test_the_update_command_also_looks_in_a_spanish_downloads_folder(spanish_home):
    import subprocess as sp
    write_zip(spanish_home / "Descargas" / "ActOS.zip", 26)
    script = open("actos-update").read()
    snippet = script[script.index('  DL="$(xdg-user-dir'):script.index('  [ -n "$zip" ] && cp')] + '  echo "$zip"\n'
    env = {"HOME": str(spanish_home), "PATH": "/usr/bin:/bin"}
    out = sp.run(["bash", "-c", f'xdg-user-dir() {{ grep "XDG_$1_DIR" "$HOME/.config/user-dirs.dirs" | cut -d\\" -f2 | sed "s#\\$HOME#$HOME#"; }}\n{snippet}'],
                 capture_output=True, text=True, env=env).stdout.strip()
    assert out.endswith("Descargas/ActOS.zip"), out
