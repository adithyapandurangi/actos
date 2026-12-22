"""A small local connection for the touch panel. Only programs on this laptop that know the
secret token (stored in ~/.actos, readable only by you) can use it, so web pages can't."""
import json
import os
import secrets
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from engine.config import DATA, env
from engine.ui import log

from . import phone, settings
from .phone import about

WEB = Path(__file__).resolve().parents[1] / "web"

TOKEN_FILE = DATA / "panel.token"
# 4.2: what only the desktop (this laptop, with the secret) may do; a paired phone gets everything else
DESKTOP_ONLY = ("/cloud", "/settings", "/update", "/approvals", "/report", "/workers/action", "/restart",
                "/voice", "/open_url", "/mictest", "/mic/", "/screen/", "/mcp", "/brain", "/memory", "/phone", "/ghphone")


def token():
    if not TOKEN_FILE.exists():  # created readable only by you from the first moment
        fd = os.open(str(TOKEN_FILE), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(16))
    return TOKEN_FILE.read_text().strip()


class Starting:
    """Stands in for ActOS while it loads, so the window shows progress (or the problem) right away."""

    def __init__(self):
        self.text, self.problem = "Starting ActOS…", ""
        self.mic = {}

    def panel_state(self):
        text = self.problem or self.text
        return {"activity": "starting", "starting": text, "problem": bool(self.problem),
                "conversation": [{"who": "actos", "text": text, "time": datetime.now().strftime("%H:%M")}],
                "conversation_seq": hash(text), "activity_log": [], "activity_seq": 0, "tasks": [], "today": [],
                "question": None, "mode": None, "mic": {"ok": False, "name": ""}, "focus_until": "", "cloud": False,
                "calendar": False, "wake_word": "Okay Nova"}


_CURRENT = {"app": Starting(), "server": None}


def set_starting(text, problem=False):
    """Shown in the window while ActOS loads; problem=True for an error that stops it from starting."""
    app = _CURRENT["app"]
    if isinstance(app, Starting):
        if problem:
            app.problem = text
        else:
            app.text = text


def start(app=None):
    """Starts answering right away (with a stand-in while loading). Call again with the real app once it's ready."""
    if app is not None:
        _CURRENT["app"] = app
    if _CURRENT["server"] is not None:
        return _CURRENT["server"]
    port = int(env("PANEL_PORT", "8765"))
    secret = token()

    class Handler(BaseHTTPRequestHandler):
        def _send(self, obj, code=200):
            data = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _local(self):
            # 4.5: the Tailscale listeners are for phones, even when Tailscale's https proxy connects from 127.0.0.1
            return not getattr(self.server, "remote", False) and self.client_address[0] in ("127.0.0.1", "::1")

        def _role(self):
            """desktop: this laptop with the secret; phone: a paired phone on the home network; None: refused."""
            tok = self.headers.get("X-ActOS-Token", "")
            if self._local() and secrets.compare_digest(tok, secret):
                return "desktop"
            if phone.enabled() and phone.valid(tok):
                return "phone"
            return None

        def _allowed(self):
            role = self._role()
            path = self.path.split("?")[0]
            if role == "phone" and path.startswith(DESKTOP_ONLY) and path != "/settings/theme":
                return False   # 4.2: a paired phone can talk to ActOS, but not change its settings or keys
            return role is not None

        def _length(self, limit):
            """Content-Length as a number, or None when it is missing, negative, not a number or over the limit."""
            try:
                n = int(self.headers.get("Content-Length", ""))
            except ValueError:
                return None
            return n if 0 <= n <= limit else None

        def _static(self, name=None):
            # 5.3: a phone gets the phone page (tasks and chat); "?full" still opens the computer's page
            if name is None:
                name = "index.html" if self._local() or "full" in self.path.split("?", 1)[-1] else "phone.html"
            page = WEB / name
            if not (self._local() or phone.enabled()) or not page.exists():
                return self._send({"error": "forbidden"}, 403)
            data = page.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            app = _CURRENT["app"]
            if isinstance(app, Starting) and self.path not in ("/", "/index.html", "/state", "/about") \
                    and not self.path.startswith("/?"):
                return self._send({"error": "starting"}, 503)
            if self.path in ("/", "/index.html") or self.path.startswith("/?"):
                return self._static()
            if self.path == "/phone.html":
                return self._static("phone.html")
            if self.path.startswith("/ghphone/qr.svg"):  # 5.3: the QR code for the GitHub phone page (holds its key)
                from urllib.parse import parse_qs, urlparse
                from . import ghphone
                tok = parse_qs(urlparse(self.path).query).get("t", [""])[0]
                if not (self._local() and secrets.compare_digest(tok, secret)) or not ghphone.enabled():
                    return self._send({"error": "forbidden"}, 403)
                data = phone.qr_svg(ghphone.qr_text())
                self.send_response(200)
                self.send_header("Content-Type", "image/svg+xml")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return self.wfile.write(data)
            if self.path.startswith("/phone/qr.svg"):  # an image can't send headers, so the key comes in the address
                from urllib.parse import parse_qs, urlparse
                tok = parse_qs(urlparse(self.path).query).get("t", [""])[0]
                if not (self._local() and secrets.compare_digest(tok, secret)) or not phone.enabled():
                    return self._send({"error": "forbidden"}, 403)
                st = phone.status()
                which = parse_qs(urlparse(self.path).query).get("w", [""])[0]
                data = phone.qr_svg(st["anywhere"] if which == "anywhere" and st.get("anywhere") else st["url"])
                self.send_response(200)
                self.send_header("Content-Type", "image/svg+xml")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                return self.wfile.write(data)
            if not self._allowed():
                return self._send({"error": "forbidden"}, 403)
            if self.path == "/about":
                return self._send(about(app))
            if self.path == "/phone":
                if self._role() != "desktop":
                    return self._send({"error": "forbidden"}, 403)
                return self._send(phone.status())
            if self.path == "/ghphone":
                from . import ghphone
                return self._send(ghphone.status())
            if self.path == "/state":
                return self._send(app.panel_state())
            if self.path == "/mail/checked":   # 6.5: each checked email, newest first, and why it got no task
                return self._send({"items": app.mail_checked()})
            if self.path == "/settings":
                return self._send(settings.public(app))
            if self.path == "/mcp":   # 7.0: Settings > Connections
                from actos import mcp_client
                return self._send({"servers": mcp_client.servers(), "library": mcp_client.available()})
            if self.path == "/approvals":
                return self._send({"trusted": app.trusted_actions()})
            if self.path == "/brain":
                return self._send(settings.brain_view())
            if self.path == "/memory":
                return self._send(settings.memory_view())
            if self.path == "/cloud":
                from engine import cloud
                s = cloud.load_settings()
                keys = {p["name"]: p["key"][:4] + "…" + p["key"][-4:] for p in s["providers"]}
                return self._send({"mode": s["mode"], "keys": keys, "first": s.get("first", ""),
                                   "pages": {n: cloud.PRESETS[n]["key_page"] for n in ("gemini", "groq", "openrouter", "claude")}})
            self._send({"error": "not found"}, 404)

        def do_POST(self):
            app = _CURRENT["app"]
            if isinstance(app, Starting):
                return self._send({"error": "starting"}, 503)
            if self.path == "/pair":  # a phone enters the code shown on the laptop
                body = self._body() or {}
                token_ = phone.pair(str(body.get("code", "")), self.client_address[0]) if phone.enabled() else None
                return self._send({"ok": bool(token_), "token": token_ or ""}, 200 if token_ else 403)
            if not self._allowed():
                return self._send({"error": "forbidden"}, 403)
            if self.path == "/upload":  # any file, from the desktop or a paired phone
                from urllib.parse import unquote
                n = self._length(40_000_000)
                if n is None:
                    return self._send({"ok": False, "message": "That file is larger than 40 MB, or its size is missing."}, 413)
                path = app.save_upload(unquote(self.headers.get("X-Filename", "upload")), self.rfile.read(n))
                return self._send({"ok": True, "message": f"Got {path.name}, reading it now."})
            if self.path == "/audio":  # speech recorded on the phone
                n = self._length(15_000_000)
                if n is None:
                    return self._send({"error": "too long or no length"}, 413)
                text = phone.transcribe(self.rfile.read(n))
                if text:
                    app.inputs.put(("text", text))
                    app.wakeup.set()
                return self._send({"ok": bool(text), "text": text})
            if self.path == "/phone":
                if self._role() != "desktop":
                    return self._send({"error": "forbidden"}, 403)
                result = phone.set_enabled(bool((self._body() or {}).get("enabled")))
                sync_lan()
                return self._send(result)
            body = self._body()
            if body is None:
                return self._send({"error": "bad request"}, 400)
            if self.path == "/input":
                text = str(body.get("text", "")).strip()[:2000]
                if text:
                    app.inputs.put(("text", text))
                    app.wakeup.set()
                return self._send({"ok": True})
            if self.path == "/offer":
                try:
                    task_id = int(body.get("task_id", 0))
                except (TypeError, ValueError):
                    return self._send({"error": "bad request"}, 400)
                app.inputs.put(("offer", task_id))
                app.wakeup.set()
                return self._send({"ok": True})
            if self.path == "/answer":  # an answer button: it always belongs to the task shown with it
                try:
                    task_id = int(body.get("task_id", 0))
                except (TypeError, ValueError):
                    return self._send({"error": "bad request"}, 400)
                text = str(body.get("text", "")).strip()[:200]
                if text:
                    app.inputs.put(("answer", (task_id, text)))
                    app.wakeup.set()
                return self._send({"ok": True})
            if self.path == "/open_source":  # show the email or letter a task came from
                task = app.store.get(int(body.get("task_id", 0) or 0)) if str(body.get("task_id", "")).isdigit() else None
                return self._send({"ok": bool(task and app.open_source(task))})
            if self.path == "/cloud":
                from engine import cloud
                cloud.save_settings(mode=body.get("mode"), first=body.get("first"), gemini=body.get("gemini_key"),
                                    groq=body.get("groq_key"), openrouter=body.get("openrouter_key"), claude=body.get("claude_key"))
                return self._send({"ok": True})
            if self.path == "/cloud_test":
                from engine import cloud
                return self._send({"result": cloud.CloudBrain().test()})
            if self.path == "/open_url":
                url = str(body.get("url", ""))
                if url.startswith("https://"):
                    import subprocess
                    from engine.host import opener
                    subprocess.Popen(opener(url), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                return self._send({"ok": True})
            if self.path.startswith("/settings/") or self.path in ("/report", "/update/install", "/update/check", "/approvals/revoke", "/workers/action"):
                try:
                    if self.path == "/settings/email":
                        ok, msg = (settings.disconnect_email(app) if body.get("disconnect") else
                                   settings.connect_email(app, body.get("address", ""), body.get("password", ""), body.get("host", "")))
                    elif self.path in ("/settings/mail_account_add", "/settings/mail_account_signin"):   # 5.4
                        ok, msg, extra = (settings.add_account(app, body.get("address", ""), body.get("password", ""),
                                                               body.get("host", ""), body.get("kind", ""))
                                          if self.path.endswith("_add") else settings.sign_in_again(app, body.get("address", "")))
                        return self._send({"ok": ok, "message": msg, **extra})
                    elif self.path == "/settings/mail_account_remove":
                        ok, msg = settings.remove_account(app, body.get("address", ""))
                    elif self.path == "/settings/ms_client_id":
                        ok, msg = settings.set_ms_client_id(app, body.get("client_id", ""))
                    elif self.path == "/settings/mail_sort":
                        ok, msg = settings.set_mail_sort(app, bool(body.get("cloud")))
                    elif self.path == "/settings/calendar":
                        ok, msg = settings.connect_calendar(app, body.get("urls", []))
                    elif self.path == "/settings/voice":
                        ok, msg = settings.set_voice(app, body.get("wake_threshold"), body.get("voice"), body.get("talk"),
                                                     body.get("speech_language"), body.get("listen_mode"), body.get("wake_phrase"),
                                                     body.get("only_my_voice"))
                    elif self.path == "/settings/clean_models":
                        removed, freed = settings.clean_models(app)
                        ok, msg = True, (f"Removed {', '.join(removed)}: {freed:.1f} GB freed." if removed else "Nothing to remove.")
                    elif self.path == "/approvals/revoke":
                        ok, msg = app.revoke_trust(str(body.get("tool", "")))
                    elif self.path == "/workers/action":
                        act = body.get("action")
                        if act == "stop_all":
                            ok, msg = True, f"Stopped {app.workers.stop_all()} worker(s)."
                        elif act == "clean":
                            from .tools import t_clean_workers
                            ok, msg = True, t_clean_workers()
                        else:
                            status = {"stop": "stopped", "pause": "paused", "resume": "active"}.get(act)
                            ok = bool(status) and app.workers.set_status(int(body.get("id", 0)), status)
                            msg = "Done." if ok else "Couldn't change that worker."
                    elif self.path == "/settings/theme":
                        theme = body.get("theme") if body.get("theme") in ("auto", "light", "dark") else "auto"
                        app.store.set_state("theme_mode", theme)   # 4.1: auto = dark in the evening, light by day
                        ok, msg = True, ("Automatic: dark in the evening, light in the day." if theme == "auto"
                                         else f"{theme.capitalize()} all day.")
                    elif self.path == "/settings/brain":
                        ok, msg = settings.set_brain(app, body.get("model"), body.get("mode"), body.get("mix"))
                    elif self.path == "/settings/forget":
                        ok, msg = settings.forget_fact(body.get("fact", ""))
                    elif self.path == "/update/install":
                        ok, msg = app.install_update()
                    elif self.path == "/update/check":
                        from .updates import find_update, installed_version
                        found = find_update()
                        app.check_update(datetime.now())
                        from .updates import explain_search
                        from .updates import zip_release
                        ok, msg = True, (f"Version {zip_release(found[1])} is ready to install ({Path(found[1]).name}). " if found else "") \
                            + explain_search()
                    elif self.path == "/report":
                        path = settings.create_report(app)
                        app.add_message("actos", f"Report saved: {path}. Attach it in the chat with Claude to get help.")
                        ok, msg = True, str(path)
                    else:
                        return self._send({"error": "not found"}, 404)
                except Exception as e:
                    ok, msg = False, f"Something went wrong: {e}"
                return self._send({"ok": ok, "message": msg})
            if self.path in ("/ghphone/connect", "/ghphone/newqr", "/ghphone/off"):   # 5.3: computer only
                from . import ghphone
                if self.path == "/ghphone/connect":
                    ok, msg = ghphone.connect(str(body.get("token", "")))
                elif self.path == "/ghphone/newqr":
                    ok, msg = ghphone.new_qr()
                else:
                    ok, msg = ghphone.switch_off(bool(body.get("forget")))
                return self._send({"ok": ok, "message": msg, **ghphone.status()})
            if self.path == "/tasks/clear_group":   # 5.0: clear a whole Later group, with undo
                ok, msg, ids = app.clear_group(str(body.get("group", "")))
                return self._send({"ok": ok, "message": msg, "count": len(ids)})
            if self.path == "/tasks/clear":   # 6.5: the tasks you ticked, all at once, with undo
                raw = body.get("ids")
                if not isinstance(raw, list) or len(raw) > 500:
                    return self._send({"error": "bad request"}, 400)
                try:
                    ids = [int(i) for i in raw]
                except (TypeError, ValueError):
                    return self._send({"error": "bad request"}, 400)
                ok, msg, done = app.clear_tasks(ids)
                return self._send({"ok": ok, "message": msg, "ids": done})
            if self.path == "/tasks/move":   # 7.4: tasks dragged to another section, with undo
                raw = body.get("ids")
                if not isinstance(raw, list) or len(raw) > 500:
                    return self._send({"error": "bad request"}, 400)
                try:
                    ids = [int(i) for i in raw]
                except (TypeError, ValueError):
                    return self._send({"error": "bad request"}, 400)
                ok, msg, done = app.move_tasks(ids, *(str(body.get(k) or "") for k in ("section", "group", "area")))
                return self._send({"ok": ok, "message": msg, "ids": done})
            if self.path == "/tasks/undo_move":
                ok, msg = app.undo_move()
                return self._send({"ok": ok, "message": msg})
            if self.path == "/tasks/undo_clear":
                ok, msg = app.undo_clear()
                return self._send({"ok": ok, "message": msg})
            if self.path == "/task":  # the ticks beside a task
                ok, msg = app.tick_task(body.get("id", 0), body.get("action", ""))
                return self._send({"ok": ok, "message": msg})
            if self.path == "/voice/enroll":   # 3.9: learn Sam's voice
                app.inputs.put(("enroll", None))
                app.wakeup.set()
                return self._send({"ok": True, "message": "After each beep, read the sentence shown in the conversation."})
            if self.path == "/voice/forget":
                from engine.speaker import VoiceID
                VoiceID().forget()
                settings.save(listen_mode="wake")
                from engine.config import CFG as _CFG
                _CFG["listen_mode"] = "wake"
                return self._send({"ok": True, "message": "Your voiceprint is deleted. ActOS waits for the wake phrase again."})
            if self.path == "/mictest":
                app.inputs.put(("mictest", None))
                app.wakeup.set()
                return self._send({"ok": True, "message": "Say a sentence after the beep. The result appears in the conversation."})
            if self.path == "/mail/task":   # 6.5: "Make a task" beside an email that got none
                ok, msg = app.task_from_checked(str(body.get("key", ""))[:300])
                return self._send({"ok": ok, "message": msg})
            if self.path == "/mic/level":   # 6.5: Louder / Quieter in Settings > Voice
                from engine import miclevels
                ok, msg = miclevels.step(1 if (body.get("step") or 0) > 0 else -1)
                return self._send({"ok": ok, "message": msg})
            if self.path.startswith("/mcp/"):   # 7.0: MCP servers (Settings > Connections) and ActOS's own MCP server
                from actos import mcp_client, mcp_server
                if self.path == "/mcp/call":
                    ok, msg = mcp_server.handle_call(app, str(body.get("tool", "")), body.get("args") or {})
                    return self._send({"ok": ok, "message": msg})
                name = str(body.get("name", ""))[:60]
                if self.path == "/mcp/add":
                    ok, msg = mcp_client.add(name, str(body.get("command", ""))[:1000], str(body.get("url", ""))[:500],
                                             bool(body.get("local")))
                elif self.path == "/mcp/switch":
                    ok, msg = mcp_client.switch(name, bool(body.get("on")))
                elif self.path == "/mcp/remove":
                    ok, msg = mcp_client.remove(name)
                else:
                    return self._send({"error": "not found"}, 404)
                return self._send({"ok": ok, "message": msg})
            if self.path == "/screen/test":   # 6.6: Settings > Report: can ActOS see the screen?
                from actos import abilities
                try:
                    abilities.screenshot()
                    return self._send({"ok": True, "message": abilities.way_words()})
                except Exception as e:
                    return self._send({"ok": False, "message": str(e)})
            if self.path == "/listening":
                app.set_listening(bool(body.get("on")))
                return self._send({"ok": True, "listening": app.listening})
            if self.path == "/listen":
                if app.activity == "speaking" and hasattr(app, "interrupt"):
                    app.interrupt()   # Talk while ActOS speaks: it stops and listens
                app.inputs.put(("listen", time.time()))   # 3.6: listening counts from the tap
                app.wakeup.set()
                return self._send({"ok": True})
            if self.path == "/stop":
                if hasattr(app, "interrupt"):
                    app.interrupt()
                return self._send({"ok": True, "message": "Stopped."})
            if self.path == "/restart":  # the launcher starts ActOS again, which retries the microphone
                threading.Timer(0.5, lambda: os._exit(0)).start()
                return self._send({"ok": True})
            if self.path == "/show":
                app.show_seq += 1
                return self._send({"ok": True})
            if self.path == "/focus":
                try:
                    minutes = max(0, min(24 * 60, int(body.get("minutes", 60))))
                except (TypeError, ValueError):
                    return self._send({"error": "bad request"}, 400)
                app.focus_until = datetime.now() + timedelta(minutes=minutes) if minutes > 0 else None
                return self._send({"ok": True})
            self._send({"error": "not found"}, 404)

        def _body(self):
            if hasattr(self, "_cached"):
                return self._cached
            try:
                n = int(self.headers.get("Content-Length", 0))
                data = json.loads(self.rfile.read(n) or b"{}") if 0 <= n <= 1_000_000 else None
                self._cached = data if isinstance(data, dict) else None
            except ValueError:
                self._cached = None
            return self._cached

        def log_message(self, *args):
            pass

    _CURRENT["handler"] = Handler
    server = _start_local()
    sync_lan()
    return server


def _start_local():
    """4.2: this laptop only; the home network gets its own listener, and only while phone access is on.
    4.6: if another program holds the port (on 15 Dec 2026 Falcon Studio did), it's tried again every round,
    so the window comes back once the port is free, without restarting ActOS."""
    handler, port = _CURRENT.get("handler"), int(env("PANEL_PORT", "8765"))
    if handler is None:
        return None
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    except OSError as e:
        if not _CURRENT.get("local_error"):
            log("ERROR", f"the ActOS window can't connect: port {port} is used by another program ({e}). "
                         "Trying again every minute.")
        _CURRENT["local_error"] = True
        return None
    if _CURRENT.get("local_error"):
        log("SYSTEM", f"Port {port} is free again: the ActOS window can connect")
    _CURRENT["local_error"] = False
    threading.Thread(target=server.serve_forever, daemon=True).start()
    _CURRENT["server"] = server
    return server


def _listen(key, ip, port, handler):
    """Keep one extra listener (key) on ip:port for phones, or none when ip is empty. Moves when the address changes."""
    cur = _CURRENT.get(key)
    if cur is not None and _CURRENT.get(key + "_ip") == ip:
        return cur
    if cur is not None:
        cur.shutdown()
        cur.server_close()
        _CURRENT[key] = _CURRENT[key + "_ip"] = None
        if not ip:
            log("SYSTEM", f"Phone access: no longer listening for {key}")
    if not ip or handler is None:
        return None
    try:
        srv = ThreadingHTTPServer((ip, port), handler)
    except OSError as e:
        log("ERROR", f"phone access ({key}) not started: {e}")
        return None
    srv.remote = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    _CURRENT[key], _CURRENT[key + "_ip"] = srv, ip
    log("SYSTEM", f"Phone access from anywhere: listening on {ip}:{port} ({key})")
    return srv


def sync_tailscale():
    """4.5: while phone access is on and Tailscale is signed in, also listen on the Tailscale address, and on the
    local port Tailscale's https address forwards to. Both count as phones: a paired phone's key is needed."""
    handler, port = _CURRENT.get("handler"), int(env("PANEL_PORT", "8765"))
    ts = phone.tailscale() if phone.enabled() else {}
    _listen("tailscale", ts.get("ip", ""), port, handler)
    _listen("tailscale-https", "127.0.0.1" if ts else "", phone.remote_port(), handler)


def sync_lan():
    """Phone access on: also listen on the home-network address (and move with it when the address changes,
    for example after the Wi-Fi came back with a new one). Off: stop listening there."""
    handler, port = _CURRENT.get("handler"), int(env("PANEL_PORT", "8765"))
    lan = _CURRENT.get("lan")
    if _CURRENT.get("server") is None and handler is not None:
        _start_local()
    try:
        sync_tailscale()
    except Exception as e:
        log("ERROR", f"phone access through Tailscale: {e}")
    if not phone.enabled():
        if lan is not None:
            lan.shutdown()
            lan.server_close()
            _CURRENT["lan"] = _CURRENT["lan_ip"] = None
            log("SYSTEM", "Phone access is off: no longer listening on the home network")
        return _CURRENT.get("lan")
    if handler is None:
        return None
    ip = phone.lan_ip()
    if lan is not None and _CURRENT.get("lan_ip") == ip:
        return lan
    if lan is not None:   # the address changed: listen on the new one
        lan.shutdown()
        lan.server_close()
        _CURRENT["lan"] = _CURRENT["lan_ip"] = lan = None
    if ip.startswith("127."):
        return None   # no home network right now: tried again at the next check
    try:
        lan = ThreadingHTTPServer((ip, port), handler)
    except OSError as e:
        log("ERROR", f"phone access not started: {e}")
        return None
    threading.Thread(target=lan.serve_forever, daemon=True).start()
    _CURRENT["lan"], _CURRENT["lan_ip"] = lan, ip
    log("SYSTEM", f"Phone access is on: listening on {ip}")
    return lan
