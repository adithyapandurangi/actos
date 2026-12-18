"""6.6 (task 5.1): seeing the screen through Ubuntu's screenshot portal, asked once, with gnome-screenshot and the
others as the fallback, and which way works shown in Settings and the report. No real screenshot is taken."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from actos import abilities  # noqa: E402

FAKE_PORTAL = '''import json, sys
answer = {answer!r}
if answer == "ok":
    open(sys.argv[1], "wb").write(b"\\x89PNG" + b"0" * 4000)
    print(json.dumps({{"ok": True, "path": sys.argv[1]}}))
else:
    print(json.dumps({{"ok": False, "why": answer, "error": "fake " + answer}}))
'''


@pytest.fixture
def screen(tmp_path, monkeypatch):
    monkeypatch.setattr(abilities, "SHOTS", tmp_path / "screens")
    monkeypatch.setattr(abilities, "SCREEN_WAY", tmp_path / "screen-way.json")
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.setattr(abilities.shutil, "which", lambda name: None)   # no gnome-screenshot, grim ... by default

    def portal(answer):
        script = tmp_path / f"portal-{answer}.py"
        script.write_text(FAKE_PORTAL.format(answer=answer))
        monkeypatch.setattr(abilities, "PORTAL", str(script))
    return portal


def test_the_portal_is_used_first_on_wayland_and_remembered(screen):
    screen("ok")
    path = abilities.screenshot()
    assert path.exists() and path.stat().st_size > 1000
    assert abilities.screen_way()["way"] == "portal"
    assert abilities.way_words().startswith("Works through Ubuntu's screenshot permission")


def test_no_answer_to_the_question_says_click_allow(screen):
    screen("timeout")
    with pytest.raises(RuntimeError, match="click Allow"):
        abilities.screenshot()
    assert abilities.way_words() == "Not working yet: waiting for Allow."


def test_a_no_says_how_to_allow_it_and_names_xorg(screen):
    screen("denied")
    with pytest.raises(RuntimeError, match="Ubuntu on Xorg"):
        abilities.screenshot()


def test_a_broken_portal_falls_back_to_gnome_screenshot(screen, monkeypatch):
    screen("error")
    monkeypatch.setattr(abilities.shutil, "which", lambda name: "/usr/bin/" + name if name == "gnome-screenshot" else None)
    real_run = abilities.run

    def fake_run(cmd, timeout=30, **kw):
        if cmd[0] == "gnome-screenshot":
            Path(cmd[-1]).write_bytes(b"\x89PNG" + b"0" * 4000)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return real_run(cmd, timeout=timeout, **kw)
    monkeypatch.setattr(abilities, "run", fake_run)
    assert abilities.screenshot().exists()
    assert abilities.screen_way()["way"] == "gnome-screenshot"


def test_without_wayland_the_portal_is_not_asked(screen, monkeypatch):
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(abilities, "_portal", lambda path: pytest.fail("portal asked on X11"))
    with pytest.raises(RuntimeError, match="Ubuntu on Xorg"):
        abilities.screenshot()
    assert abilities.way_words() == "Not working yet: no screenshot tool worked."


def test_the_portal_helper_answers_in_json_without_a_desktop(tmp_path):
    """The real helper, with no session bus: it must say what went wrong, not hang or crash."""
    if not Path("/usr/bin/python3").exists():
        pytest.skip("no system Python")
    env = dict(os.environ, DBUS_SESSION_BUS_ADDRESS="unix:path=" + str(tmp_path / "no-bus"))
    r = subprocess.run(["/usr/bin/python3", str(ROOT / "app" / "screen_portal.py"), str(tmp_path / "x.png"), "2"],
                       capture_output=True, text=True, timeout=30, env=env)
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["ok"] is False and out["why"] == "error"


def test_settings_the_report_and_the_installer_know_about_it():
    settings = (ROOT / "app/actos/settings.py").read_text()
    assert '"screen_way": _screen_way()' in settings and 'section("Seeing the screen"' in settings
    html = (ROOT / "app/web/index.html").read_text()
    assert 'id="scrtest"' in html and '"/screen/test"' in html
    from actos import panel_api
    assert "/screen/" in panel_api.DESKTOP_ONLY
    assert "app/screen_portal.py" in (ROOT / "install.sh").read_text()


# ---------------------------------------------------------------- 6.7 (task 5.2): the window's controls with places
FAKE_TREE = {"window": "Mail – Inbox", "app": "thunderbird", "window_size": [1200, 800], "screen_places": False,
             "items": [{"role": "push button", "name": "Write", "box": [10, 40, 80, 30], "screen": None, "kind": "control"},
                       {"role": "entry", "name": "Search", "box": [400, 40, 300, 30], "screen": None, "kind": "field"},
                       {"role": "link", "name": "Inbox", "box": None, "screen": None, "kind": "control"}]}


def test_screen_elements_lists_numbered_controls_with_their_places(monkeypatch):
    monkeypatch.setattr(abilities, "atspi", lambda *a: json.loads(json.dumps(FAKE_TREE)) if a == ("elements",) else {})
    out = abilities.t_screen_elements()
    assert out.splitlines()[0] == "Window: Mail – Inbox (thunderbird)"
    assert "1. push button “Write” at 50,55 in the window" in out
    assert "2. entry “Search” at 550,55 in the window" in out
    assert "3. link “Inbox” place unknown" in out


def test_screen_places_are_used_when_the_desktop_gives_them(monkeypatch):
    tree = json.loads(json.dumps(FAKE_TREE))
    tree["items"][0]["screen"] = [110, 140, 80, 30]
    monkeypatch.setattr(abilities, "atspi", lambda *a: tree)
    assert "at 150,155 on the screen" in abilities.t_screen_elements()


def test_an_empty_window_points_to_the_screenshot(monkeypatch):
    monkeypatch.setattr(abilities, "atspi", lambda *a: {"window": "Game", "items": []})
    assert abilities.t_screen_elements() == "Game has no readable controls. Try look_at_screen."


def test_what_the_screen_shows_counts_as_outside_material_and_needs_the_hands():
    from engine import host, tools
    assert tools.READS_OUTSIDE["screen_elements"] == "a window on screen"
    assert "screen_elements" in tools.HANDS_TOOLS and "screen_elements" in host.NOT_ON_WINDOWS


def test_the_helper_reports_places_inside_the_window():
    """Checked on the laptop (Wayland, GTK 4): SCREEN places are 0, 0 for every control, WINDOW places are right.
    The helper keeps screen places only when they differ from one control to the next."""
    text = (ROOT / "app" / "atspi_helper.py").read_text()
    assert "Atspi.CoordType.WINDOW" in text and 'screen_places=real' in text
