"""Version 4.7: the window reconnects after ActOS restarts, and the dock icon always shows it.
No real window opens: GLib and the web view are fakes."""
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


class View:
    def __init__(self):
        self.shown = []

    def load_html(self, html, base):
        self.shown.append(("html", html))

    def load_uri(self, uri):
        self.shown.append(("uri", uri))

    def connect(self, *a):
        pass


@pytest.fixture
def window(monkeypatch, tmp_path):
    glib = types.SimpleNamespace(timeout_add=lambda ms, fn: None)
    repo = types.ModuleType("gi.repository")
    repo.GLib = glib
    gi = types.ModuleType("gi")
    gi.repository = repo
    monkeypatch.setitem(sys.modules, "gi", gi)
    monkeypatch.setitem(sys.modules, "gi.repository", repo)
    monkeypatch.syspath_prepend(str(ROOT / "app"))
    sys.modules.pop("window", None)
    import window as w
    monkeypatch.setattr(w, "DATA", tmp_path)
    (tmp_path / "panel.token").write_text("abc")
    yield w
    sys.modules.pop("window", None)


def test_the_window_reconnects_after_actos_restarts(window, monkeypatch):
    up = {"v": True}
    monkeypatch.setattr(window, "engine_up", lambda: up["v"])
    view = View()
    loader = window.Loader(view)
    loader.check()
    assert view.shown[-1] == ("uri", f"http://127.0.0.1:{window.PORT}/#t=abc")
    up["v"] = False                      # ActOS restarts after the page has loaded
    loader.check(); loader.check()
    assert view.shown[-1][0] == "uri"    # 2 seconds: maybe just busy
    loader.check()
    assert view.shown[-1][0] == "html" and "Reconnecting" in view.shown[-1][1]
    up["v"] = True
    loader.check()
    assert view.shown[-1] == ("uri", f"http://127.0.0.1:{window.PORT}/#t=abc")   # back by itself


def test_a_short_hiccup_does_not_reload(window, monkeypatch):
    seq = iter([True, False, True, False, True])
    monkeypatch.setattr(window, "engine_up", lambda: next(seq))
    view = View()
    loader = window.Loader(view)
    for _ in range(5):
        loader.check()
    assert [k for k, _ in view.shown] == ["html", "uri"]


def test_the_dock_icon_always_starts_the_window_and_an_open_one_comes_to_the_front():
    start = (ROOT / "app" / "start-desktop.sh").read_text()
    assert 'pgrep -f "/opt/actos/window.py"' not in start and "/usr/bin/python3 /opt/actos/window.py &" in start
    src = (ROOT / "app" / "window.py").read_text()
    assert "a.get_active_window().present()" in src
