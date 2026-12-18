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


# ---------------------------------------------------------------- 6.8 (task 5.3): acting on the screen
@pytest.fixture
def desk(monkeypatch):
    """A fake window, a fake accessibility helper and a fake ydotool: nothing on the real screen moves."""
    state = {"tree": json.loads(json.dumps(FAKE_TREE)), "acts": [], "keys": [], "click_fails": False,
             "fill_fails": False, "spot": None}

    def atspi(*a):
        if a[0] == "elements":
            return json.loads(json.dumps(state["tree"]))
        if a[0] == "click":
            if state["click_fails"]:
                raise RuntimeError("'x' can't be clicked")
            state["acts"].append(("click", a[1]))
            return {"result": f"Clicked {a[1]}"}
        if a[0] == "fill":
            if state["fill_fails"]:
                raise RuntimeError("can't be typed into")
            state["acts"].append(("fill", a[1], a[2]))
            return {"result": f"Entered text into {a[1]}"}
        return {}
    monkeypatch.setattr(abilities, "atspi", atspi)
    monkeypatch.setattr(abilities, "ydotool", lambda *a, stdin=None: state["keys"].append(a))
    monkeypatch.setattr(abilities, "vision_spot", lambda what: state["spot"])
    monkeypatch.setattr(abilities, "t_type_text", lambda text, terminal=False: state["acts"].append(("type", text)) or "Typed")
    return state


def test_click_element_uses_the_apps_own_click_by_name_or_number(desk):
    assert abilities.t_click_element("write") == "Clicked Write"
    assert abilities.t_click_element("3") == "Clicked Inbox"
    assert desk["keys"] == []                                            # no mouse needed


def test_click_element_uses_the_mouse_when_the_app_cant_click_and_places_are_known(desk):
    desk["click_fails"] = True
    desk["tree"]["items"][0]["screen"] = [110, 140, 80, 30]
    assert abilities.t_click_element("Write") == "Clicked Write (with the mouse)"
    assert desk["keys"] == [("mousemove", "-a", "-x", "150", "-y", "155"), ("click", "0xC0")]


def test_click_element_finds_the_spot_on_a_screenshot_when_the_window_is_unreadable(desk):
    desk["tree"]["items"] = []
    desk["spot"] = (640, 360)
    assert "found on a screenshot" in abilities.t_click_element("Play")
    assert desk["keys"][-1] == ("click", "0xC0")
    desk["spot"] = None
    assert "couldn't find “Play”" in abilities.t_click_element("Play")


@pytest.mark.parametrize("label", ["Pay now", "Place order", "Buy now", "Checkout"])
def test_click_element_never_pays(desk, label):
    desk["tree"]["items"].append({"role": "push button", "name": label, "box": [1, 1, 9, 9], "screen": None, "n": 9})
    out = abilities.t_click_element(label)
    assert out.startswith("Not done: ActOS never pays") and desk["acts"] == [] and desk["keys"] == []
    assert abilities.t_click(label).startswith("Not done: ActOS never pays")


def test_type_into_fills_the_field_or_clicks_it_and_types(desk):
    assert abilities.t_type_into("hello", "Search") == "Entered text into Search"
    assert abilities.t_type_into("hi", "2") == "Entered text into Search"       # by number
    desk["fill_fails"] = True
    abilities.t_type_into("hello", "Search")
    assert ("click", "Search") in desk["acts"] and desk["acts"][-1] == ("type", "hello")


def test_type_into_never_types_a_card_number(desk):
    assert abilities.t_type_into("4111 1111 1111 1111", "Card") == abilities.NO_PAYMENT and desk["acts"] == []


def test_scroll_moves_the_wheel(desk):
    assert abilities.t_scroll("down", 3) == "Scrolled down 3 steps"
    assert desk["keys"] == [("mousemove", "-w", "--", "0", "-3")]
    assert abilities.t_scroll("sideways") == "Say up or down."


def test_the_new_tools_follow_the_rules():
    from engine import askpolicy, host, tools
    for name in ("click_element", "type_into", "scroll"):
        assert name in tools.HANDS_TOOLS and name in host.NOT_ON_WINDOWS
    assert {"click_element", "type_into"} <= tools.GUARDED
    assert askpolicy.sending_step("click_element", {"name": "Send"})


def test_the_vision_question_stays_local_and_reads_json(monkeypatch, tmp_path):
    shot = tmp_path / "s.png"
    shot.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + (1920).to_bytes(4, "big") + (1080).to_bytes(4, "big"))
    monkeypatch.setattr(abilities, "screenshot", lambda: shot)
    monkeypatch.setattr(abilities, "vision_model", lambda: "qwen3.5:9b-q8_0")
    sent = {}

    class R:
        def raise_for_status(self):
            pass

        def json(self):
            return {"message": {"content": '{"found": true, "x": 812, "y": 455}'}}
    monkeypatch.setattr(abilities.requests, "post", lambda url, **kw: sent.update(url=url, **kw) or R())
    assert abilities.vision_spot("the Play button") == (812, 455)
    assert sent["url"].startswith(abilities.CFG["ollama_url"])               # the local brain, not a cloud
    assert "1920 x 1080 pixels" in sent["json"]["messages"][0]["content"]


# ---------------------------------------------------------------- 6.9 (task 5.4): the loop
import threading

from engine.tools import CTX


class FakeBrain:
    def __init__(self, steps):
        self.steps, self.seen = list(steps), []

    def json(self, system, user, schema, **kw):
        self.seen.append(user)
        return self.steps.pop(0)


@pytest.fixture
def loop(desk, monkeypatch):
    looks = iter(f"Window: Editor\n1. text “Document” look {n}" for n in range(100))
    monkeypatch.setattr(abilities, "_look", lambda: next(looks))
    monkeypatch.setattr(CTX, "stop", threading.Event())
    monkeypatch.setattr(CTX, "untrusted", "")
    monkeypatch.setattr(CTX, "allowed_tools", None)

    def brain(steps):
        b = FakeBrain(steps)
        monkeypatch.setattr(abilities, "_screen_brain", lambda: b)
        return b
    return brain


def test_the_loop_looks_acts_and_checks_until_done(loop, desk, monkeypatch):
    opened = []
    from engine import tools as T
    monkeypatch.setitem(T.REGISTRY["open_app"], "fn", lambda name: opened.append(name) or f"Opened {name}")
    b = loop([{"action": "open_app", "target": "Text Editor", "why": "need the editor"},
              {"action": "type", "target": "", "text": "hello", "why": "write the word"},
              {"action": "done", "why": "The editor is open and says hello."}])
    assert abilities.t_do_on_screen("open the text editor and write hello") == "The editor is open and says hello."
    assert opened == ["Text Editor"] and ("fill", "", "hello") in desk["acts"]
    assert "1. open_app Text Editor -> Opened Text Editor; the screen changed" in b.seen[2]
    assert "look 2" in b.seen[2]                                        # it looked again after each step


def test_the_loop_stops_after_20_steps(loop):
    loop([{"action": "scroll", "target": "down", "why": "looking"}] * 25)
    assert abilities.t_do_on_screen("find the end").startswith("I did 20 steps and the goal isn't reached yet")


def test_the_stop_button_ends_the_loop(loop, desk):
    def steps():
        yield {"action": "click", "target": "1", "why": "first"}
        CTX.stop.set()                                                    # Stop pressed (or the wake phrase said)
        yield {"action": "click", "target": "1", "why": "second"}
    gen = steps()
    b = loop([])
    b.json = lambda *a, **k: next(gen)
    assert abilities.t_do_on_screen("click around") == "Stopped after 1 step(s), as you asked."


def test_the_loop_never_pays(loop, desk):
    desk["tree"]["items"].append({"role": "push button", "name": "Place order", "box": [1, 1, 9, 9], "screen": None})
    loop([{"action": "click", "target": "Place order", "why": "finish the order"},
          {"action": "done", "why": "ordered"}])
    out = abilities.t_do_on_screen("order the shoes")
    assert out.startswith("Not done: ActOS never pays") and desk["acts"] == []


def test_the_loop_says_when_it_is_stuck(loop):
    loop([{"action": "stuck", "why": "a password is needed"}])
    assert abilities.t_do_on_screen("sign in") == "I stopped on the screen: a password is needed."


def test_the_loop_uses_only_the_local_brain():
    import inspect
    src = inspect.getsource(abilities._screen_brain)
    assert "engine_brain.Ollama(" in src and "cloud" not in src.split('"""')[-1]
    assert "Never pay" in abilities.SCREEN_PROMPT
