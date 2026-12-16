"""5.4: Microsoft sign-in for Outlook.com, Hotmail, Live and Microsoft 365 mailboxes.

Microsoft turned off passwords for IMAP on personal accounts on 16 September 2024; only its own sign-in (OAuth)
works. ActOS uses the "device code" way: ActOS shows a short code, you open microsoft.com/devicelogin on any
device, type the code and sign in there. ActOS never sees your Microsoft password; it gets a pass for reading
mail by IMAP (and saving drafts), which it renews by itself. The pass is kept in ~/.actos, readable only by you.

It needs an "app ID" (client ID) from a one-time app registration in Microsoft's Azure portal (free). Settings >
Email explains the steps; ACT_MS_CLIENT_ID can also set it.
"""
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from engine.config import DATA, env
from engine.ui import log

AUTHORITY = "https://login.microsoftonline.com/common/oauth2/v2.0"
SCOPE = "https://outlook.office.com/IMAP.AccessAsUser.All offline_access"
IMAP_HOST = "outlook.office365.com"
DOMAINS = ("outlook.", "hotmail.", "live.", "msn.", "passport.")
REGISTER_URL = "https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade"

_lock = threading.Lock()
_flows = {}      # address -> {"code", "url", "until", "status", "message"}


def is_microsoft(address):
    domain = (address or "").split("@")[-1].lower()
    return domain.startswith(DOMAINS)


def client_id():
    from . import settings
    return (settings.load().get("ms_client_id") or env("MS_CLIENT_ID", "")).strip()


def _file():
    return DATA / "ms-tokens.json"


def _load():
    try:
        return json.loads(_file().read_text())
    except (OSError, ValueError):
        return {}


def _save(tokens):
    path = _file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(tokens, f)
    os.replace(tmp, path)


def _post(url, fields, timeout=30):
    """POST a form to Microsoft. Returns (status, json)."""
    req = urllib.request.Request(url, data=urllib.parse.urlencode(fields).encode(), method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": "ActOS"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        return 0, {"error": "network", "error_description": str(getattr(e, "reason", e))}


def signed_in(address):
    return bool(_load().get(address.lower(), {}).get("refresh_token"))


def flow(address):
    """The sign-in in progress for this address (for Settings), or {}."""
    f = _flows.get(address.lower())
    if f and f["status"] == "waiting" and time.time() > f["until"]:
        f.update(status="expired", message="The code expired. Press Sign in again for a new one.")
    return dict(f) if f else {}


def start(address, on_done=None):
    """Begin the sign-in. Returns (ok, message, code, url). The waiting runs in its own thread."""
    address = address.strip().lower()
    cid = client_id()
    if not cid:
        return False, "ActOS needs a Microsoft app ID first (see the steps under Other accounts).", "", ""
    status, j = _post(f"{AUTHORITY}/devicecode", {"client_id": cid, "scope": SCOPE})
    if status != 200 or not j.get("device_code"):
        return False, _explain(j), "", ""
    info = {"code": j["user_code"], "url": j.get("verification_uri") or "https://microsoft.com/devicelogin",
            "until": time.time() + int(j.get("expires_in", 900)), "status": "waiting",
            "message": f"Open {j.get('verification_uri', 'microsoft.com/devicelogin')} and type the code {j['user_code']}."}
    _flows[address] = info
    threading.Thread(target=_wait, args=(address, cid, j["device_code"], int(j.get("interval", 5)), on_done),
                     daemon=True, name="ms-signin").start()
    return True, info["message"], info["code"], info["url"]


def _wait(address, cid, device_code, interval, on_done, sleep=time.sleep):
    info = _flows[address]
    while time.time() < info["until"] and info["status"] == "waiting":
        sleep(interval)
        status, j = _post(f"{AUTHORITY}/token", {"grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                                                 "client_id": cid, "device_code": device_code})
        if status == 200 and j.get("refresh_token"):
            _store(address, j)
            info.update(status="done", message="Signed in. ActOS reads this mailbox from now on.")
            log("MAIL", f"Microsoft sign-in done for {address}")
            if on_done:
                on_done(address)
            return
        err = j.get("error")
        if err == "authorization_pending":
            continue
        if err == "slow_down":
            interval += 5
            continue
        if err == "network":
            continue
        info.update(status="failed", message=_explain(j))
        return
    if info["status"] == "waiting":
        info.update(status="expired", message="The code expired. Press Sign in again for a new one.")


def _store(address, j):
    with _lock:
        tokens = _load()
        tokens[address.lower()] = {"refresh_token": j["refresh_token"], "access_token": j.get("access_token", ""),
                                   "expires_at": time.time() + int(j.get("expires_in", 3600)) - 120}
        _save(tokens)


def access_token(address):
    """A valid pass for IMAP, renewed when needed. Raises RuntimeError with a plain explanation."""
    address = address.lower()
    with _lock:
        tokens = _load()
        t = tokens.get(address)
        if not t or not t.get("refresh_token"):
            raise RuntimeError(f"{address} isn't signed in with Microsoft. Sign in again in Settings > Email.")
        if t.get("access_token") and time.time() < t.get("expires_at", 0):
            return t["access_token"]
    status, j = _post(f"{AUTHORITY}/token", {"grant_type": "refresh_token", "client_id": client_id(),
                                             "refresh_token": t["refresh_token"], "scope": SCOPE})
    if status != 200 or not j.get("access_token"):
        if j.get("error") == "network":
            raise RuntimeError("Microsoft can't be reached right now")
        raise RuntimeError(f"Microsoft no longer accepts the sign-in for {address}: {_explain(j)} "
                           "Sign in again in Settings > Email.")
    _store(address, {**j, "refresh_token": j.get("refresh_token") or t["refresh_token"]})
    return j["access_token"]


def forget(address):
    with _lock:
        tokens = _load()
        tokens.pop(address.lower(), None)
        _save(tokens)
    _flows.pop(address.lower(), None)


def _explain(j):
    err, text = j.get("error", ""), (j.get("error_description") or "").split("\r\n")[0][:200]
    if err == "network":
        return "Microsoft can't be reached right now. Check the internet and try again."
    if err in ("authorization_declined", "access_denied"):
        return "The sign-in was declined on Microsoft's page."
    if err == "expired_token":
        return "The code expired. Press Sign in again for a new one."
    if "AADSTS7000218" in text or "AADSTS70002" in text:
        return "The Microsoft app must allow sign-in from devices: in Azure, Authentication, set \"Allow public client flows\" to Yes."
    if "AADSTS700016" in text or "AADSTS90002" in text:
        return "Microsoft doesn't know this app ID. Check it in Settings > Email."
    if "AADSTS65001" in text or "AADSTS90094" in text:
        return "Your organisation's administrator has to allow ActOS for this Microsoft 365 account."
    if "AADSTS50020" in text or "AADSTS9002331" in text:
        return "This app ID doesn't accept this kind of account. In Azure set \"Supported account types\" to any organisation and personal accounts."
    return f"Microsoft said: {text or err or 'no answer'}"
