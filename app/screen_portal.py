#!/usr/bin/python3
"""6.6: a screenshot through the desktop portal (org.freedesktop.portal.Screenshot).

On Ubuntu with Wayland, other programs may not take screenshots by themselves; gnome-screenshot falls back to X11
and gets an empty picture. The portal asks once ("Allow ActOS to take screenshots?"); after Allow it works
without asking. Runs with the system Python (it has the GObject library), like atspi_helper.py.

    /usr/bin/python3 screen_portal.py <target.png> [seconds]

Prints one line of JSON: {"ok": true, "path": ...} or {"ok": false, "why": "denied" | "timeout" | "error",
"error": ...}. The portal saves the picture in the Pictures folder; it is moved to the target, so Pictures
doesn't fill up."""
import json
import os
import shutil
import sys
from urllib.parse import unquote, urlparse


def take(target, seconds=60):
    import gi
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio, GLib

    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    token = f"actos{os.getpid()}"
    sender = bus.get_unique_name()[1:].replace(".", "_")
    handle = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"
    loop, result = GLib.MainLoop(), {}

    def answered(_conn, _sender, _path, _iface, _signal, params):
        code, results = params.unpack()
        result.update(code=code, uri=results.get("uri", ""))
        loop.quit()

    def too_long():
        result.setdefault("code", "timeout")
        loop.quit()
        return False

    sub = bus.signal_subscribe("org.freedesktop.portal.Desktop", "org.freedesktop.portal.Request", "Response",
                               handle, None, Gio.DBusSignalFlags.NO_MATCH_RULE, answered)
    try:
        bus.call_sync("org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop",
                      "org.freedesktop.portal.Screenshot", "Screenshot",
                      GLib.Variant("(sa{sv})", ("", {"handle_token": GLib.Variant("s", token),
                                                     "interactive": GLib.Variant("b", False)})),
                      GLib.VariantType("(o)"), Gio.DBusCallFlags.NONE, 10000, None)
        GLib.timeout_add_seconds(int(seconds), too_long)
        loop.run()
    finally:
        bus.signal_unsubscribe(sub)
    code = result.get("code")
    if code == 0 and result.get("uri"):
        source = unquote(urlparse(result["uri"]).path)
        shutil.move(source, target)
        return {"ok": True, "path": target}
    if code == 1:
        return {"ok": False, "why": "denied", "error": "screenshots were not allowed"}
    if code == "timeout":
        return {"ok": False, "why": "timeout", "error": f"no answer to the screenshot question in {seconds} s"}
    return {"ok": False, "why": "error", "error": f"the portal answered {code}"}


if __name__ == "__main__":
    try:
        out = take(sys.argv[1], float(sys.argv[2]) if len(sys.argv) > 2 else 60)
    except Exception as e:   # no portal, no session bus, no GObject library
        out = {"ok": False, "why": "error", "error": str(e)[:300]}
    print(json.dumps(out))
