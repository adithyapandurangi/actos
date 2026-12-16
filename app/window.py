#!/usr/bin/env python3
"""Opens the ActOS interface in its own window.

1. Ubuntu's built-in web engine (WebKitGTK), so it looks and feels like an app
2. otherwise a Chromium/Chrome/Edge app window, or a Firefox window
3. otherwise the simple classic panel
"""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

DATA = Path(os.environ.get("ACT_DATA", str(Path.home() / ".actos")))
PORT = int(os.environ.get("ACT_PANEL_PORT", "8765"))
HERE = Path(__file__).resolve().parent


def address():
    token_file = DATA / "panel.token"
    for _ in range(120):  # ActOS may still be starting
        if token_file.exists() and engine_up():
            return f"http://127.0.0.1:{PORT}/#t={token_file.read_text().strip()}"
        time.sleep(1)
    return None


import html
import socket

STARTING_PAGE = """<html><body style="margin:0;height:100vh;display:grid;place-items:center;background:#0b1220;color:#e9eef8;
font-family:system-ui,sans-serif"><div style="text-align:center;max-width:720px;padding:24px">
<div style="width:64px;height:64px;margin:0 auto 18px;border-radius:18px;background:linear-gradient(135deg,#b9a7ff,#7fd1c7);
display:grid;place-items:center;box-shadow:0 10px 30px -10px rgba(123,120,240,.8)"><svg viewBox="0 0 128 128" width="38" height="38"><path d="M39 63.5 L56.5 81 L90 46.5" fill="none" stroke="#0b1220" stroke-width="14" stroke-linecap="round" stroke-linejoin="round"/></svg></div>
<h2 style="margin:0 0 8px">%s</h2><p style="color:#8fa0bf;margin:0">%s</p>%s</div></body></html>"""


def engine_up():
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=1):
            return True
    except OSError:
        return False


def problem_text():
    """The last error lines from ActOS's log, to show in the window if it doesn't start."""
    log = DATA / "actos.log"
    try:
        lines = log.read_text(errors="replace").splitlines()[-300:]
    except OSError:
        return ""
    hits = [l for l in lines if any(w in l for w in ("Error", "error", "Traceback", "couldn't", "failed"))]
    return "\n".join(hits[-12:])


def page(title, text, details=""):
    extra = (f'<pre style="text-align:left;white-space:pre-wrap;background:#131f36;border:1px solid #22345a;'
             f'border-radius:12px;padding:14px;margin-top:18px;color:#f08f72;font-size:13px">{html.escape(details)}</pre>'
             if details else "")
    return STARTING_PAGE % (html.escape(title), html.escape(text), extra)


class Loader:
    """Shows a starting screen, opens ActOS as soon as it answers, and reconnects if it restarts."""

    def __init__(self, view):
        self.view, self.started, self.loaded = view, time.time(), False
        view.load_html(page("Starting ActOS…", "Loading the voice and the brain. This can take up to a minute."), None)
        try:
            view.connect("load-failed", self.failed)
        except TypeError:
            pass
        from gi.repository import GLib
        GLib.timeout_add(1000, self.check)

    def failed(self, *args):
        self.loaded = False
        self.view.load_html(page("Reconnecting to ActOS…", "ActOS restarted. This window reconnects by itself."), None)
        return True

    def check(self):
        if self.loaded:
            # 4.7: also after the page has loaded. When ActOS restarts, the page itself fails quietly and this window
            # stayed on a dead page (15 Dec 2026). Now it shows "Reconnecting" and loads ActOS again when it's back.
            if not engine_up():
                self.down = getattr(self, "down", 0) + 1
                if self.down >= 3:   # 3 seconds without an answer: ActOS is restarting, not just busy
                    self.down = 0
                    self.failed()
            else:
                self.down = 0
            return True
        token = DATA / "panel.token"
        if engine_up() and token.exists():
            self.loaded = True
            self.view.load_uri(f"http://127.0.0.1:{PORT}/#t={token.read_text().strip()}")
        elif time.time() - self.started > 90:
            self.view.load_html(page("ActOS isn't starting", "It keeps trying. Here are the last problems from its log "
                                     "(a photo of this helps Claude find the cause):", problem_text() or "(no errors logged)"), None)
            self.started = time.time() - 60  # refresh the message every 30 seconds
        return True


def webkit_window(url):
    import gi
    for gtk, webkit in (("4.0", "6.0"), ("3.0", "4.1"), ("3.0", "4.0")):
        try:
            gi.require_version("Gtk", gtk)
            gi.require_version("WebKit" if webkit == "6.0" else "WebKit2", webkit)
            break
        except ValueError:
            continue
    else:
        raise ImportError("no WebKitGTK")
    from gi.repository import GLib, Gtk
    GLib.set_prgname("ai.actos.assistant")  # the window's app id: matches the app entry, so the dock shows the ActOS icon
    GLib.set_application_name("ActOS")
    if webkit == "6.0":
        from gi.repository import WebKit
        app = Gtk.Application(application_id="ai.actos.assistant")

        def activate(a):
            if a.get_active_window() is not None:   # 4.7: opened again from the dock: show the window you have
                a.get_active_window().present()
                return
            win = Gtk.ApplicationWindow(application=a, title="ActOS")
            win.set_default_size(1400, 900)
            view = WebKit.WebView()
            win._loader = Loader(view)
            win.set_child(view)
            win.maximize()
            win.present()
        app.connect("activate", activate)
        app.run(None)
    else:
        from gi.repository import WebKit2
        win = Gtk.Window(title="ActOS")
        win.set_default_size(1400, 900)
        win.set_wmclass("ai.actos.assistant", "ActOS")
        win.set_icon_name("ai.actos.assistant")
        view = WebKit2.WebView()
        win._loader = Loader(view)
        win.add(view)
        win.connect("destroy", Gtk.main_quit)
        win.maximize()
        win.show_all()
        Gtk.main()


def browser_window(url):
    for name in ("chromium", "chromium-browser", "google-chrome", "microsoft-edge", "brave-browser"):
        if shutil.which(name):
            return subprocess.call([name, f"--app={url}", "--start-maximized", f"--user-data-dir={DATA / 'window'}"])
    if shutil.which("firefox"):
        return subprocess.call(["firefox", "--new-window", url])
    raise FileNotFoundError("no browser")


def webview_window(url):
    """5.7: Windows has no WebKitGTK. pywebview shows ActOS in Edge's engine (WebView2) as a real app window."""
    import webview
    webview.create_window("ActOS", url, width=1400, height=900, maximized=True)
    webview.start()


def main():
    try:  # the built-in web engine shows its own starting screen and waits for ActOS
        webkit_window(None)
        return 0
    except Exception:
        pass
    url = address()
    if not url:
        print("ActOS isn't running.", file=sys.stderr)
        return 1
    try:
        webview_window(url)
        return 0
    except Exception:
        pass
    try:
        browser_window(url)
        return 0
    except Exception:
        pass
    return subprocess.call([sys.executable, str(HERE / "panel.py")])  # the classic panel


if __name__ == "__main__":
    sys.exit(main())
