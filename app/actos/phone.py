"""Talking to ActOS from your phone, and the About page.

Phone access is off until you switch it on in Settings. Then the laptop shows an address and a
6-digit code; the phone opens the address on the same Wi-Fi, enters the code once, and gets its own key.
The brain still runs on the laptop: local first, cloud when needed.
"""
import hashlib
import platform
import secrets
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

from engine.config import CFG, DATA, OS_DIR, env

from . import settings

_code = {"value": "", "until": 0.0}
_attempts = {}          # ip -> times of its recent tries
_fails = {"count": 0}   # wrong codes since the code was made
PHONE_DAYS = int(env("PHONE_DAYS", "30"))   # a paired phone has to pair again after this many days
_ears = {"model": None}
_lock = threading.Lock()


def enabled():
    return bool(settings.load().get("phone_access"))


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))  # no traffic is sent; this only picks the home-network address
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


# ------------------------------------------------------------------ 4.5: phone from anywhere, through Tailscale
# Tailscale links this laptop and your phone in a private network: encrypted end to end, nothing open to the
# internet. Away from home the phone opens the laptop's Tailscale address and pairs with the same code.
_ts = {"at": 0.0, "info": {}}


def _tailscale_json(*args, timeout=4):
    import json
    import shutil
    import subprocess
    if not shutil.which("tailscale"):
        return None
    try:
        out = subprocess.run(["tailscale", *args, "--json"], capture_output=True, text=True, timeout=timeout).stdout
        return json.loads(out) if out.strip() else {}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def remote_port():
    """The local port that Tailscale's https address forwards to. Everything arriving there counts as a phone."""
    return int(env("PANEL_PORT", "8765")) + 1


def tailscale(fresh=False):
    """{"ip", "name", "https"} while Tailscale runs and is signed in, else {}. Checked at most every 30 s."""
    if not fresh and time.time() - _ts["at"] < 30:
        return _ts["info"]
    info = {}
    st = _tailscale_json("status")
    me = (st or {}).get("Self") or {}
    if st and st.get("BackendState") == "Running" and me.get("Online", True):
        ip = next((a for a in me.get("TailscaleIPs") or [] if "." in a), "")
        name = (me.get("DNSName") or "").rstrip(".")
        serve = _tailscale_json("serve", "status") or {}
        target = f"http://127.0.0.1:{remote_port()}"
        https = any(target in json_text(h) for host, h in (serve.get("Web") or {}).items() if host.startswith(name + ":"))
        if ip:
            info = {"ip": ip, "name": name, "https": bool(name) and https}
    _ts.update(at=time.time(), info=info)
    return info


def json_text(obj):
    import json
    return json.dumps(obj)


def anywhere_url():
    ts = tailscale()
    if not ts:
        return ""
    if ts["https"]:
        return f"https://{ts['name']}/"
    return f"http://{ts['ip']}:{int(env('PANEL_PORT', '8765'))}/"


def set_serve(on):
    """Give the laptop an https address inside your Tailscale network (the phone can then record speech itself),
    or take it away. Needs Tailscale's HTTPS switched on once in its admin page; without it the plain Tailscale
    address still works, and the network is encrypted anyway."""
    import shutil
    import subprocess
    if not shutil.which("tailscale") or not tailscale(fresh=True):
        return False
    cmd = (["tailscale", "serve", "--bg", "--yes", "--https=443", f"http://127.0.0.1:{remote_port()}"] if on
           else ["tailscale", "serve", "--https=443", "off"])
    try:
        ok = subprocess.run(cmd, capture_output=True, text=True, timeout=15).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        ok = False
    tailscale(fresh=True)
    return ok


def _new_code():
    _code["value"] = f"{secrets.randbelow(1_000_000):06d}"
    _code["until"] = time.time() + 600
    _fails["count"] = 0
    return _code["value"]


def status():
    if enabled() and time.time() > _code["until"]:
        _new_code()
    port = int(env("PANEL_PORT", "8765"))
    devices = settings.load().get("phones", [])
    ts = tailscale() if enabled() else {}
    return {"enabled": enabled(), "url": f"http://{lan_ip()}:{port}/", "code": _code["value"] if enabled() else "",
            "anywhere": anywhere_url() if ts else "", "tailscale": bool(ts), "https": bool(ts.get("https")),
            "code_minutes": max(0, int((_code["until"] - time.time()) // 60)), "paired": len(devices)}


def set_enabled(on):
    if on:
        settings.save(phone_access=True)
        _new_code()
        if tailscale(fresh=True) and not tailscale()["https"]:
            set_serve(True)
    else:
        settings.save(phone_access=False, phones=[])  # switching off also unpairs every phone
        if tailscale(fresh=True).get("https"):
            set_serve(False)
    return status()


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def pair(code, ip):
    """A phone enters the code. At most 10 tries a minute for each address (one device can't block the others);
    after 5 wrong codes in all, the code is replaced by a new one."""
    with _lock:
        now = time.time()
        mine = [t for t in _attempts.get(ip, []) if now - t < 60]
        if len(mine) >= 10:
            _attempts[ip] = mine
            return None
        _attempts[ip] = mine + [now]
        for other in [k for k, v in _attempts.items() if not [t for t in v if now - t < 60]]:
            _attempts.pop(other, None)   # forget addresses that were quiet for a minute
        if not code or now > _code["until"] or not secrets.compare_digest(code, _code["value"]):
            _fails["count"] += 1
            if _fails["count"] >= 5:
                _new_code()   # someone is guessing: the old code is no good any more
            return None
        token = secrets.token_hex(24)
        phones = [p for p in settings.load().get("phones", []) if _fresh(p, now)]
        phones.append({"hash": _hash(token), "ip": ip, "since": time.strftime("%Y-%m-%d %H:%M"), "at": now})
        settings.save(phones=phones[-5:])
        _new_code()  # each code works only once
        return token


def _fresh(phone, now=None):
    return (now or time.time()) - float(phone.get("at", 0) or 0) < PHONE_DAYS * 86400


def valid(token):
    if not token:
        return False
    h = _hash(token)
    return any(secrets.compare_digest(h, p.get("hash", "")) and _fresh(p) for p in settings.load().get("phones", []))


def transcribe(data):
    """Speech recorded on the phone, recognized here on the laptop."""
    if not data:
        return ""
    with _lock:
        if _ears["model"] is None:
            from faster_whisper import WhisperModel
            _ears["model"] = WhisperModel(CFG["whisper_size"], device="cpu", compute_type="int8",
                                          download_root=str(OS_DIR / "models" / "whisper"))
        model = _ears["model"]
    with tempfile.NamedTemporaryFile(suffix=".audio", delete=False) as f:
        f.write(data)
        path = f.name
    try:
        segments, _ = model.transcribe(path, language=CFG["language"], beam_size=1, vad_filter=True)
        return " ".join(s.text for s in segments).strip()
    except Exception:
        return ""
    finally:
        Path(path).unlink(missing_ok=True)


def qr_svg(text):
    """A QR code for the phone address (empty image if the QR library is missing)."""
    try:
        import io
        import qrcode
        import qrcode.image.svg
        img = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
        buf = io.BytesIO()
        img.save(buf)
        return buf.getvalue()
    except Exception:
        return b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>'


def about(app):
    from engine import cloud
    providers = [p["name"] for p in cloud.load_settings()["providers"]]
    src = app.mic.get("source")
    version = (OS_DIR / "VERSION").read_text().strip() if (OS_DIR / "VERSION").exists() else "development"
    mode_file = Path("/etc/actos/mode")
    from .updates import installed_release
    return {"name": "ActOS", "tagline": "Your smart personal assistant", "version": installed_release(), "build": version,
            "mode": mode_file.read_text().strip() if mode_file.exists() else "app",
            "local_brain": CFG["local_model"], "cloud_brain": ", ".join(providers) or "not set up",
            "wake": CFG["wake_phrase"] if CFG["wake_engine"] == "phrase" else CFG["wake_word"],
            "microphone": (src.device_name if src else "") or "none", "voice": CFG["kokoro_voice"],
            "data": str(DATA), "system": f"{platform.system()} {platform.release()}", "python": sys.version.split()[0],
            "usage": app.usage() if hasattr(app, "usage") else {},
            "memory_items": __import__("engine.tools", fromlist=["CTX"]).CTX.rag.count() if getattr(
                __import__("engine.tools", fromlist=["CTX"]).CTX, "rag", None) else 0,
            "privacy": "Your tasks, emails, letters and memory stay on this computer. The cloud brain only sees "
                       "the requests it handles."}
