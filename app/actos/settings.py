"""Settings you change on the home screen: email and calendar connectors, voice and microphone.

Saved in ~/.actos/settings.json (readable only by you) and applied right away, without a restart.
Values here take priority over /etc/actos/actos.env.
"""
import imaplib
import json
import re
import shutil
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

from engine.config import is_big, CFG, DATA, HOME, OS_DIR, env
from engine.ui import log

FILE = DATA / "settings.json"
VOICES = {"af_heart": "Heart (female, US)", "af_bella": "Bella (female, US)", "af_nicole": "Nicole (female, US)",
          "bf_emma": "Emma (female, UK)", "am_michael": "Michael (male, US)", "bm_george": "George (male, UK)"}

# Where each email provider's server is, and how to get an app password there
EMAIL_PROVIDERS = [
    (r"gmail\.com|googlemail\.com", "imap.gmail.com",
     "Gmail: turn on 2-Step Verification, then create an app password at myaccount.google.com/apppasswords"),
    (r"gmx\.(de|net|com|at|ch)", "imap.gmx.net", "GMX: in the web mail settings, allow POP3/IMAP access, then use your normal password"),
    (r"web\.de", "imap.web.de", "web.de: in the web mail settings, allow POP3/IMAP access, then use your normal password"),
    (r"icloud\.com|me\.com|mac\.com", "imap.mail.me.com", "iCloud: create an app-specific password at account.apple.com"),
    (r"yahoo\.", "imap.mail.yahoo.com", "Yahoo: create an app password in your account security settings"),
    (r"t-online\.de", "secureimap.t-online.de", "T-Online: create an email password in the T-Online customer center"),
    (r"posteo\.(de|net)", "posteo.de", "Posteo: use your normal password"),
    (r"outlook\.|hotmail\.|live\.|msn\.", None, "Outlook, Hotmail and Live sign in with Microsoft: add them under Other accounts below"),
]


def load():
    try:
        return json.loads(FILE.read_text())
    except (OSError, ValueError):
        return {}


def save(**changes):
    data = load()
    data.update({k: v for k, v in changes.items() if v is not None})
    FILE.parent.mkdir(parents=True, exist_ok=True)
    from engine.cloud import write_private
    write_private(FILE, json.dumps(data, indent=1))   # 4.2: created private, never readable by others
    if {"local_model", "large_model", "embed_model"} & set(changes):
        write_shared()
    return data


# ------------------------------------------------------------------ shared brains (3.8)
# One fast and one large local brain for every app on this laptop. ActOS owns the choice and writes it here;
# other apps (Falcon Studio) read it and call the same Ollama, so each model is stored and loaded once.
SHARED_FILE = HOME / ".config" / "local-brains.json"


def shared_brains():
    fast = CFG["local_model"]
    large = CFG.get("large_model") or fast
    return {"fast": fast, "large": large, "embed": CFG.get("embed_model", ""), "ollama_url": CFG["ollama_url"],
            "owner": "ActOS", "updated": datetime.now().isoformat(timespec="seconds"),
            "about": "Local brains shared by the apps on this laptop. Change them in ActOS: Settings > Brain."}


def write_shared():
    """Writes the shared choice (fast, large, memory model). Never fails ActOS: it's a convenience for other apps."""
    try:
        SHARED_FILE.parent.mkdir(parents=True, exist_ok=True)
        data = shared_brains()
        old = {}
        try:
            old = json.loads(SHARED_FILE.read_text())
        except (OSError, ValueError):
            pass
        if {k: old.get(k) for k in ("fast", "large", "embed")} == {k: data[k] for k in ("fast", "large", "embed")}:
            return False
        tmp = SHARED_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1))
        tmp.replace(SHARED_FILE)
        log("SYSTEM", f"Shared brains: fast {data['fast']}, large {data['large']}")
        return True
    except OSError as e:
        log("ERROR", f"shared brains file: {e}")
        return False


def shared_brains_v38(app, have=None):
    """3.8, as Sam asked: the fast brain (qwen3 4B) for quick commands and Inkling 2 Mini for thinking, for
    ActOS and Falcon alike. Switches once both are downloaded; until then the current brains keep working
    and the missing one downloads in the background."""
    have = installed_models() if have is None else have
    if app.store.get_state("shared_brains_v38") or not have:
        return False
    def there(m):
        return any(h == m or h.startswith(m + ":") for h in have)
    if there(FAST_DEFAULT) and there(INKLING):
        app.store.set_state("shared_brains_v38", "1")
        _switch(app, FAST_DEFAULT)
        _set_large(app, INKLING)
        write_shared()
        app.add_message("actos", "My brains are now the fast qwen3 4B for quick commands and Inkling 2 Mini for "
                                 "anything that needs thinking. Other apps that read local-brains.json use the same two.")
        return True
    missing = INKLING if there(FAST_DEFAULT) else FAST_DEFAULT
    if not app.store.get_state("big_brain_pending"):
        app.store.set_state("big_brain_pending", missing)
        app.store.set_state("big_brain_retry_at", datetime.now().isoformat(timespec="seconds"))
    return False


def email_server(address):
    domain = address.split("@")[-1].lower()
    for pattern, host, hint in EMAIL_PROVIDERS:
        if re.search(pattern, domain):
            return host, hint
    return f"imap.{domain}", "Use your email provider's app password if it offers one, otherwise your normal password"


def apply(app):
    """Bring saved settings into the running ActOS."""
    s = load()
    if s.get("email_address") and s.get("email_password"):
        app.mail.user = s["email_address"]
        app.mail.password = s["email_password"]
        app.mail.host = s.get("email_host") or email_server(s["email_address"])[0]
    if hasattr(app.mail, "others"):   # 5.4: the other mailboxes
        from .mail import Mail
        app.mail.others = [Mail(a["address"], a.get("password", ""), a.get("host", ""), a.get("kind", "imap"))
                           for a in s.get("mail_accounts", []) if a.get("address")]
    if "calendar_urls" in s:
        app.calendar.urls = [u for u in s["calendar_urls"] if u.strip()]
    if s.get("wake_threshold"):
        CFG["wake_threshold"] = float(s["wake_threshold"])
    if s.get("voice") in VOICES:
        CFG["kokoro_voice"] = s["voice"]
    if s.get("talk") in ("short", "normal"):
        CFG["talk"] = s["talk"]
    if s.get("listen_mode") in LISTEN_MODES:
        CFG["listen_mode"] = s["listen_mode"]
    CFG["only_my_voice"] = s.get("only_my_voice", True) is not False
    if isinstance(s.get("wake_phrase"), str) and len(s["wake_phrase"].split()) >= 2:
        CFG["wake_phrase"] = s["wake_phrase"].lower().strip()
    if s.get("speech_language") in SPEECH_LANGUAGES:
        CFG["speech_language"] = s["speech_language"]
    if s.get("brain_mode") in MODES:
        CFG["brain_mode"] = s["brain_mode"]
    if s.get("local_model") and s["local_model"] != CFG["local_model"] and s["local_model"] in installed_models():
        _switch(app, s["local_model"])
    if s.get("large_model"):
        _set_large(app, s["large_model"])
    if s.get("brain_mix") in MIXES:
        CFG["brain_mix"] = s["brain_mix"]
    if installed_models():
        # 3.8: once the shared pair was set up, the older one-time brain steps (3.3 two brains, 3.6 Inkling) never
        # run again: they would switch the large brain back, or download a brain Sam chose not to use
        if not app.store.get_state("shared_brains_v38") and not shared_brains_v38(app):
            two_brains(app)
            inkling_default(app)
    write_shared()
    if is_big(CFG["local_model"]) and not app.store.get_state("cleaned_v30") and installed_models():
        app.store.set_state("cleaned_v30", "1")
        removed, freed = clean_models(app)
        if removed:
            app.add_message("actos", f"I removed the brains you no longer use ({', '.join(removed)}) and freed {freed:.1f} GB. "
                                     f"Only {CFG['local_model']} and the small memory model are kept.")
    if app.store.get_state("big_brain_v28") and not app.store.get_state("big_brain_pending") \
            and not app.store.get_state("big_brain_retried_v30") and installed_models():
        app.store.set_state("big_brain_retried_v30", "1")   # the version 29 download failed without internet: retry once
        from engine.config import ram_mb
        if ram_mb() >= NEEDS_RAM_MB["gpt-oss:20b"] and not any(m.startswith("gpt-oss") for m in installed_models()):
            app.store.set_state("big_brain_pending", "gpt-oss:20b")
            app.store.set_state("big_brain_retry_at", datetime.now().isoformat(timespec="seconds"))
    elif not s.get("local_model") and not app.store.get_state("big_brain_v28") and env("AUTO_BIG_BRAIN", "1") != "0" \
            and not is_big(CFG["local_model"]) and installed_models():
        # Version 28, as you asked: switch to a bigger, more accurate brain once, if the computer has the memory for it.
        # It downloads in the background; the current brain keeps working until it's ready.
        from engine.config import ram_mb
        app.store.set_state("big_brain_v28", "1")
        target = "gpt-oss:20b" if ram_mb() >= NEEDS_RAM_MB["gpt-oss:20b"] else (
            "qwen3.5:9b-q8_0" if ram_mb() >= NEEDS_RAM_MB["qwen3.5:9b-q8_0"] else None)
        if target:
            ok, msg = set_brain(app, target)
            log("SYSTEM", f"Bigger brain: {msg}")
            if ok and "Downloading" in msg:
                app.add_message("actos", f"Getting the more accurate brain ({target}, {DOWNLOAD_GB[target]} GB) in the background. "
                                         "I keep using the current one until it's ready, then I tell you.")
    elif not s.get("local_model") and CFG["local_model"] == "qwen3.5:4b":
        # On 4 GB cards Qwen3.5 only gets 4K of working memory, which makes ActOS forget. The Standard brain
        # fits completely with 8K. Done once, only if you never chose a brain yourself.
        from engine.config import gpu_memory_mb
        standard = BRAINS[0][0]
        if 0 < gpu_memory_mb() <= 4600 and standard in installed_models():
            _switch(app, standard)
            save(local_model=standard)
            log("SYSTEM", f"Switched to {standard}: twice the working memory on this graphics card")


def public(app):
    """What the Settings window shows. Passwords are never sent back, only whether one is saved."""
    s = load()
    return {"email_address": s.get("email_address", app.mail.user or ""), "email_saved": bool(app.mail.enabled),
            "email_host": app.mail.host or "", "calendar_urls": app.calendar.urls,
            "wake_threshold": CFG["wake_threshold"], "voice": CFG["kokoro_voice"], "voices": VOICES, "talk": CFG["talk"],
            "listen_mode": CFG.get("listen_mode", "wake"), "listen_modes": LISTEN_MODES, "voiceprint": voiceprint_saved(),
            "wake_phrase": CFG["wake_phrase"], "mail_sort_cloud": bool(s.get("mail_sort_cloud")), "cloud_ready": _cloud_ready(),
            "mail_accounts": accounts_view(app), "ms_app_id_saved": bool(s.get("ms_client_id") or env("MS_CLIENT_ID", "")),
            "speech_language": CFG.get("speech_language") or CFG["language"], "speech_languages": SPEECH_LANGUAGES,
            "mic_test": getattr(app, "mic_test", None), "mic_level": _mic_level(), "screen_way": _screen_way(),
            "only_my_voice": CFG.get("only_my_voice", True), "only_my_voice_paused": only_my_voice_paused(app),
            "microphone": (app.mic.get("source").device_name if app.mic.get("source") else "") or "none found"}


def _screen_way():
    """6.6: how ActOS sees the screen (Settings > Report and the report)."""
    try:
        from actos import abilities
        return abilities.way_words()
    except Exception as e:
        return f"unknown ({e})"


def _cloud_ready():
    from engine import cloud
    try:
        return bool(cloud.configured())
    except Exception:
        return False


def set_mail_sort(app, on):
    """4.3: sort emails with the cloud brain (on) or the brain on this laptop (off, the default)."""
    save(mail_sort_cloud=bool(on))
    if on and not _cloud_ready():
        return True, "Saved. No cloud key is set yet, so the brain on this laptop keeps sorting until you add one."
    return True, ("Saved: the cloud brain sorts new emails. Emails about your confidential projects stay on this laptop." if on
                  else "Saved: the brain on this laptop sorts new emails.")


def connect_email(app, address, password, host=""):
    address = address.strip()
    if "@" not in address:
        return False, "Please enter your full email address."
    auto_host, hint = email_server(address)
    host = host.strip() or auto_host
    if not host:
        return False, hint
    if not password:
        saved = load()
        if saved.get("email_address") == address and saved.get("email_password"):
            password = saved["email_password"]
        else:
            return False, "Please enter the password. " + hint
    try:
        m = imaplib.IMAP4_SSL(host, 993, timeout=30)
        m.login(address, password)
        typ, data = m.select("INBOX", readonly=True)
        count = int(data[0]) if typ == "OK" and data and data[0] else 0
        m.logout()
    except imaplib.IMAP4.error as e:
        return False, f"The server refused the login ({str(e)[:100]}). {hint}"
    except Exception as e:
        return False, f"Couldn't reach {host} ({str(e)[:80]}). Check the server name and the internet connection."
    save(email_address=address, email_password=password, email_host=host)
    apply(app)
    app.flags["mail"] = True  # read new mail right away
    app.nudge.set()
    log("MAIL", f"Email connected: {address}")
    return True, f"Connected. Your inbox has {count} emails; ActOS reads the new ones from the last days. It never sends or deletes."


# ------------------------------------------------------------------ 5.4: other mailboxes, Outlook included
def _try_login(host, address, password):
    """Log in once to check. Returns (count, None) or (None, the reason)."""
    try:
        m = imaplib.IMAP4_SSL(host, 993, timeout=30)
        m.login(address, password)
        typ, data = m.select("INBOX", readonly=True)
        count = int(data[0]) if typ == "OK" and data and data[0] else 0
        m.logout()
        return count, None
    except imaplib.IMAP4.error as e:
        return None, f"The server refused the login ({str(e)[:100]})."
    except Exception as e:
        return None, f"Couldn't reach {host} ({str(e)[:80]}). Check the server name and the internet connection."


def _accounts():
    return [a for a in load().get("mail_accounts", []) if a.get("address")]


def _signed_in_again(app):
    def done(address):
        apply(app)
        app.flags["mail"] = True
        app.nudge.set()
    return done


def add_account(app, address, password="", host="", kind=""):
    """Add another mailbox. kind "outlook" (or an Outlook, Hotmail or Live address) signs in with Microsoft;
    otherwise the password (an app password where the provider offers one) is checked first.
    Returns (ok, message, extra) where extra holds the sign-in code and address for Microsoft."""
    from . import microsoft
    address = (address or "").strip().lower()
    if "@" not in address or " " in address:
        return False, "Please enter the full email address.", {}
    main = (load().get("email_address") or getattr(app.mail, "user", "") or "").lower()
    if address == main or any(a["address"] == address for a in _accounts()):
        return False, f"{address} is already connected.", {}
    kind = "outlook" if kind == "outlook" or (not kind and microsoft.is_microsoft(address)) else "imap"
    if kind == "outlook":
        if not microsoft.client_id():
            return False, "First enter the Microsoft app ID (steps below), then add the account.", {}
        ok, msg, code, url = microsoft.start(address, on_done=_signed_in_again(app))
        if not ok:
            return False, msg, {}
        save(mail_accounts=[*_accounts(), {"address": address, "kind": "outlook", "host": microsoft.IMAP_HOST}])
        apply(app)
        log("MAIL", f"Microsoft sign-in started for {address}")
        return True, msg, {"code": code, "url": url}
    auto_host, hint = email_server(address)
    host = (host or "").strip() or auto_host
    if not host:
        return False, hint, {}
    if not password:
        return False, "Please enter the password. " + hint, {}
    count, problem = _try_login(host, address, password)
    if problem:
        return False, f"{problem} {hint}", {}
    save(mail_accounts=[*_accounts(), {"address": address, "kind": "imap", "host": host, "password": password}])
    apply(app)
    app.flags["mail"] = True
    app.nudge.set()
    log("MAIL", f"Email account added: {address}")
    return True, f"Connected {address}: {count} emails in the inbox. ActOS reads the new ones from now on.", {}


def sign_in_again(app, address):
    from . import microsoft
    address = (address or "").strip().lower()
    if not any(a["address"] == address and a.get("kind") == "outlook" for a in _accounts()):
        return False, "That account isn't connected with Microsoft sign-in.", {}
    ok, msg, code, url = microsoft.start(address, on_done=_signed_in_again(app))
    return ok, msg, ({"code": code, "url": url} if ok else {})


def remove_account(app, address):
    from . import microsoft
    address = (address or "").strip().lower()
    rest = [a for a in _accounts() if a["address"] != address]
    if len(rest) == len(_accounts()):
        return False, "That account isn't connected."
    save(mail_accounts=rest)
    microsoft.forget(address)
    apply(app)
    log("MAIL", f"Email account removed: {address}")
    return True, f"{address} removed. ActOS no longer reads it. Tasks from it stay on your list."


def set_ms_client_id(app, client_id):
    client_id = (client_id or "").strip()
    if client_id and not re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", client_id):
        return False, "That isn't an app ID. It looks like 1a2b3c4d-1234-5678-9abc-1234567890ab (Application (client) ID in Azure)."
    save(ms_client_id=client_id)
    return True, "Saved. Now add your Outlook or Microsoft 365 address." if client_id else "Microsoft app ID removed."


def accounts_view(app):
    """For Settings: every other mailbox with its state. Passwords never leave."""
    from . import microsoft
    errors = getattr(app.mail, "errors", {}) or {}
    out = []
    for a in _accounts():
        item = {"address": a["address"], "kind": a.get("kind", "imap"), "host": a.get("host", "")}
        if item["kind"] == "outlook":
            item["signed_in"] = microsoft.signed_in(a["address"])
            item["signin"] = {k: v for k, v in microsoft.flow(a["address"]).items() if k in ("code", "url", "status", "message")}
        else:
            item["signed_in"] = True
        item["error"] = errors.get(a["address"], "")
        out.append(item)
    return out


def disconnect_email(app):
    save(email_address="", email_password="", email_host="")
    app.mail.user = app.mail.password = ""
    return True, "Email disconnected."


def connect_calendar(app, urls):
    from .calendar_ics import Calendar
    urls = [u.strip().replace("webcal://", "https://", 1) for u in urls if u.strip()]
    if not urls:
        save(calendar_urls=[])
        apply(app)
        return True, "Calendar disconnected."
    test = Calendar(",".join(urls))
    events = test.refresh()
    if test.error:
        return False, f"Couldn't read the calendar: {test.error[:160]}. Use the private (secret) iCal link."
    save(calendar_urls=urls)
    apply(app)
    app.last_cal = datetime.min  # read it right away
    app.nudge.set()
    return True, f"Connected: {len(events)} appointments in the next two weeks."


SPEECH_LANGUAGES = {"en+hi+es": "English, Hindi or Spanish (found out each time)", "en": "English", "hi": "हिन्दी (Hindi)",
                    "es": "Español (Spanish)", "de": "Deutsch", "auto": "Automatic (English or German)"}
LISTEN_MODES = {"wake": "Only after the wake phrase",
                "always": "Always, without the wake phrase: only your voice, only when you talk to ActOS"}


def voiceprint_saved():
    return (DATA / "voiceprint.json").exists()


def _mic_level():
    try:
        from engine import miclevels
        return miclevels.read()
    except Exception:
        return None


def _missed_speech():
    """6.5: why speech was missed: the wake phrase not matched, another voice, nothing understood, too quiet."""
    try:
        from engine.audio import HEARD_DIR
        rows = [json.loads(l) for l in (HEARD_DIR / "heard.jsonl").read_text().splitlines()[-400:] if l.strip()]
    except (OSError, ValueError):
        return "nothing kept"
    missed = [r for r in rows if r.get("verdict") not in ("request", "answer")][-20:]
    return "\n".join(f"{r.get('file', '')[:15]} {r.get('verdict')}: “{(r.get('text') or '')[:60]}” ({r.get('seconds')} s, "
                     f"level {r.get('level')}, match {r.get('match')})" for r in missed) or "none"


def only_my_voice_paused(app):
    """6.5: "Only my voice" switches itself off for a day when it turned your own answers away 4 times in a row.
    Returns the time it comes back ("" when it isn't paused)."""
    until = app.store.get_state("only_my_voice_off_until", "") if getattr(app, "store", None) else ""
    try:
        return until if until and datetime.fromisoformat(until) > datetime.now() else ""
    except ValueError:
        return ""


def voice_check_on(app):
    return CFG.get("only_my_voice", True) and not only_my_voice_paused(app)


def set_voice(app, wake_threshold=None, voice=None, talk=None, speech_language=None, listen_mode=None, wake_phrase=None,
              only_my_voice=None):
    changes = {}
    if isinstance(only_my_voice, bool):   # 6.5: switch the voice check off (on by default)
        changes["only_my_voice"] = only_my_voice
        if only_my_voice:
            app.store.set_state("only_my_voice_off_until", "")
    if isinstance(wake_phrase, str) and wake_phrase.strip():
        words = re.sub(r"[^a-zA-Z ]", " ", wake_phrase).lower().split()
        if len(words) < 2 or len(words) > 3:
            return False, "The wake phrase needs two or three words, like “Okay Nova”."
        changes["wake_phrase"] = " ".join(words)
    if listen_mode in LISTEN_MODES:
        if listen_mode == "always" and not voiceprint_saved():
            return False, "First let ActOS learn your voice (the button below), so it doesn't react to the TV or other people."
        changes["listen_mode"] = listen_mode
    if speech_language in SPEECH_LANGUAGES:
        changes["speech_language"] = speech_language
    if wake_threshold is not None:
        changes["wake_threshold"] = max(0.15, min(0.8, float(wake_threshold)))
    if voice in VOICES:
        changes["voice"] = voice
    if talk in ("short", "normal"):
        changes["talk"] = talk
    save(**changes)
    apply(app)
    return True, "Saved."


# ------------------------------------------------------------------ the brain
BRAINS = [
    ("qwen3:4b-instruct-2507-q4_K_M", "Fast", "Answers in seconds and fits the graphics card completely. Fine for quick commands, "
     "but makes more mistakes on longer tasks. 2.5 GB."),
    ("qwen3.5:4b", "Vision", "Small brain that can look at the screen and photos. ActOS also uses it for screen questions "
     "when your main brain can't see. 3.3 GB."),
    ("qwen3.5:9b-q8_0", "Large", "Clearly more accurate, and it can see the screen. Runs mostly on the processor, so answers take "
     "several times longer. 10 GB download, needs 12 GB of RAM."),
    ("gpt-oss:20b", "Extra large (recommended)", "The most accurate, and quicker than its size suggests: it uses only part of "
     "itself for each word. 14 GB download, needs 16 GB of RAM. Screen questions go to the Vision brain."),
    ("hf.co/unsloth/Inkling-2-Mini-GGUF:UD-IQ3_XXS", "Inkling 2 Mini (new, try it)", "Thinking Machines' newest small model: strong on its benchmarks, sees the screen, "
     "and uses only 3.4B of its 26B parameters per word. A compressed version (11.7 GB, needs 16 GB of RAM). Very new: "
     "needs an up-to-date Ollama, and its tool use is less reliable than bigger models."),
]
NEEDS_RAM_MB = {"qwen3.5:9b-q8_0": 11500, "gpt-oss:20b": 14800, "hf.co/unsloth/Inkling-2-Mini-GGUF:UD-IQ3_XXS": 14000}   # 16 GB laptops report about 15.4 GB
DOWNLOAD_GB = {"qwen3.5:9b-q8_0": 10, "gpt-oss:20b": 14, "hf.co/unsloth/Inkling-2-Mini-GGUF:UD-IQ3_XXS": 12}
MODES = {"hybrid": "Local first, cloud for big tasks and when stuck", "cloud_first": "Cloud first (smartest), local when offline or at the free limit",
         "local": "Only on this computer, never the cloud"}


def installed_models():
    import requests
    try:
        r = requests.get(CFG["ollama_url"] + "/api/tags", timeout=10)
        return [m["name"] for m in r.json().get("models", [])]
    except Exception:
        return []


def brain_view():
    have = installed_models()
    return {"current": CFG["local_model"], "large": CFG.get("large_model", ""), "mix": CFG.get("brain_mix", "auto"),
            "mixes": MIXES, "mode": CFG.get("brain_mode", "hybrid"), "modes": MODES,
            "choices": [{"model": m, "name": n, "about": a, "installed": any(h == m or h.startswith(m + ":") or
                         (":" not in m and h.split(":")[0] == m) for h in have)} for m, n, a in BRAINS],
            "working_memory": _context_of(CFG["local_model"])}


def _context_of(model):
    from engine.config import choose_context
    old = CFG["local_model"]
    CFG["local_model"] = model
    try:
        return choose_context()
    finally:
        CFG["local_model"] = old


FAST_DEFAULT = "qwen3:4b-instruct-2507-q4_K_M"
MIXES = {"auto": "Automatic: fast brain for quick commands, large brain for tasks that need thinking",
         "fast": "Always the fast brain", "large": "Always the large brain"}


def _switch(app, model):
    """Version 33: a big model becomes the large brain, a small one the fast brain; both stay available."""
    from engine.brain import Ollama
    from engine.config import choose_context
    local = getattr(app.brain, "local", app.brain)
    if is_big(model) and (CFG.get("large_model") or not is_big(CFG["local_model"])):
        # 3.6: a big model always becomes the large brain; the fast brain stays as it is (until the small one is
        # there, the old big one keeps doing quick commands)
        CFG["large_model"] = model
        save(large_model=model)
        if hasattr(local, "large_llm"):
            local.large_llm = Ollama(model) if model != CFG["local_model"] else None
        return
    CFG["local_model"] = model
    save(local_model=model)
    if hasattr(local, "fast_llm"):
        local.fast_llm.model = model
        local.fast_llm.num_ctx = choose_context(model)
    elif hasattr(local, "llm"):
        local.llm.model = model
        local.llm.num_ctx = choose_context(model)
    if hasattr(local, "large_llm"):
        large = CFG.get("large_model")
        if large == model:
            local.large_llm = None  # the same model does both jobs
        elif large and local.large_llm is None:
            local.large_llm = Ollama(large)  # 3.6: the large brain gets its own model again once the fast one differs
    app.llm.model = model
    app.llm.num_ctx = choose_context(model)


def _set_large(app, model):
    from engine.brain import Ollama
    CFG["large_model"] = model
    save(large_model=model)
    local = getattr(app.brain, "local", app.brain)
    if hasattr(local, "large_llm"):
        local.large_llm = Ollama(model) if model and model != CFG["local_model"] else None


def set_mix(app, mix):
    if mix in MIXES:
        CFG["brain_mix"] = mix
        save(brain_mix=mix)
        return True, MIXES[mix] + "."
    return False, "Unknown choice."


def fetch(model, then):
    """Downloads a model in the background, then calls then(ok, error)."""
    import requests
    import threading

    def run():
        try:
            with requests.post(CFG["ollama_url"] + "/api/pull", json={"model": model, "stream": True}, stream=True, timeout=7200) as r:
                for line in r.iter_lines():
                    if line and json.loads(line).get("error"):
                        raise RuntimeError(json.loads(line)["error"])
            then(True, "")
        except Exception as e:
            then(False, str(e)[:120])
    threading.Thread(target=run, daemon=True).start()


def two_brains(app):
    """Version 33, once: your large brain stays the large brain, and the small fast brain comes back for quick
    commands (2.5 GB, in the background). Until it's there, the large brain does everything."""
    if app.store.get_state("two_brains_v33") or not is_big(CFG["local_model"]) or CFG.get("large_model"):
        return False
    app.store.set_state("two_brains_v33", "1")
    big = CFG["local_model"]
    _set_large(app, big)
    have = installed_models()
    if FAST_DEFAULT in have:
        _switch(app, FAST_DEFAULT)
        _set_large(app, big)
        return True

    def ready(ok, error):
        if ok:
            _switch(app, FAST_DEFAULT)
            large = CFG.get("large_model")
            if not large or large == FAST_DEFAULT:
                large = big   # Inkling, if it arrived first, stays the large brain
            _set_large(app, large)
            removed, freed = clean_models(app)
            app.add_message("actos", f"The fast brain is ready. I now use it for quick commands and {large.split('/')[-1]} "
                                     "for everything that needs thinking." +
                            (f" I removed brains no longer used and freed {freed:.1f} GB." if removed else ""))
        else:
            log("ERROR", f"fast brain download: {error}")
            app.store.set_state("two_brains_v33", "")  # try again at the next start
    fetch(FAST_DEFAULT, ready)
    app.add_message("actos", f"Getting the small fast brain back (2.5 GB, in the background). Then quick commands go to it "
                             f"and {big} handles anything that needs thinking. Settings > Brain changes this.")
    return True


def set_brain(app, model=None, mode=None, mix=None):
    if mode in MODES:
        CFG["brain_mode"] = mode
        save(brain_mode=mode)
    if mix:
        set_mix(app, mix)
    if not model or model in (CFG["local_model"], CFG.get("large_model")):
        return True, "Saved."
    if model not in [m for m, _, _ in BRAINS] and model not in installed_models():
        return False, "Unknown brain."
    from engine.config import ram_mb
    need = NEEDS_RAM_MB.get(model, 0)
    if need and 0 < ram_mb() < need:
        return False, (f"This brain needs about {need // 1000 + 1} GB of memory (RAM), and this computer has "
                       f"{ram_mb() / 1024:.0f} GB. It would make everything slow. The Large brain or the cloud brain fit better.")
    gb = DOWNLOAD_GB.get(model, 0)
    if gb and not any(h == model or h.startswith(model) for h in installed_models()):
        import shutil as _sh
        free = _sh.disk_usage("/").free / 1e9
        if free < gb + 3:
            return False, f"Downloading it needs about {gb + 3} GB of free disk space; there are {free:.0f} GB."
    if model in installed_models() or any(h.startswith(model) for h in installed_models()):
        _switch(app, model)
        return True, f"Switched to {model}. Working memory: {_context_of(model)} tokens."

    def pull():  # download in the background, with progress in the activity feed
        import requests
        last = 0
        try:
            with requests.post(CFG["ollama_url"] + "/api/pull", json={"model": model, "stream": True}, stream=True, timeout=7200) as r:
                for line in r.iter_lines():
                    if not line:
                        continue
                    d = json.loads(line)
                    if d.get("total") and d.get("completed"):
                        pct = int(d["completed"] * 100 / d["total"])
                        if pct >= last + 10:
                            last = pct
                            log("TASK", f"Downloading {model}: {pct}%")
                    if d.get("error"):
                        raise RuntimeError(d["error"])
            _switch(app, model)
            app.store.set_state("big_brain_pending", "")
            if shared_brains_v38(app):   # 3.8: the second of the shared pair arrived
                return
            removed, freed = clean_models(app) if is_big(model) else ([], 0)
            app.add_message("actos", f"The new brain ({model}) is ready and in use now." +
                            (f" I removed the old ones and freed {freed:.1f} GB." if removed else ""))
        except Exception as e:
            log("ERROR", f"downloading {model}: {e}")
            # version 30: no internet is the usual reason; try again in half an hour instead of giving up
            app.store.set_state("big_brain_pending", model)
            app.store.set_state("big_brain_retry_at", (datetime.now() + timedelta(minutes=30)).isoformat(timespec="seconds"))
            app.add_message("actos", f"Downloading {model} didn't work ({str(e)[:80]}). I keep using the current brain "
                                     "and try again in half an hour.")
    import threading
    threading.Thread(target=pull, daemon=True).start()
    return True, f"Downloading {model} in the background. I'll say when it's ready; until then I use the current brain."


def clean_models(app, keep=None):
    """Removes every downloaded brain except the one in use and the small memory model, which everything
    ActOS remembers depends on (version 30). Returns (removed names, GB freed)."""
    import requests
    keep = set(keep or ()) | {CFG["local_model"], CFG["embed_model"]} | ({CFG["large_model"]} if CFG.get("large_model") else set())
    keep |= {FAST_DEFAULT, INKLING}   # 3.8: the shared pair is never removed, even half way through switching
    keep_bases = {k if ":" in k else k + ":latest" for k in keep}
    try:
        models = requests.get(CFG["ollama_url"] + "/api/tags", timeout=10).json().get("models", [])
    except Exception:
        return [], 0.0
    if not any(m["name"] in keep_bases for m in models if m["name"].split(":")[0] == CFG["local_model"].split(":")[0]):
        return [], 0.0  # the brain in use isn't installed yet: remove nothing
    removed, freed = [], 0
    for m in models:
        if m["name"] in keep_bases:
            continue
        try:
            r = requests.delete(CFG["ollama_url"] + "/api/delete", json={"model": m["name"]}, timeout=60)
            if r.ok:
                removed.append(m["name"])
                freed += m.get("size", 0)
        except Exception:
            continue
    if removed:
        log("SYSTEM", f"Removed old brains: {', '.join(removed)} ({freed / 1e9:.1f} GB freed)")
    return removed, freed / 1e9


def _tagged(name):
    return name if ":" in name else name + ":latest"


def _base(name):
    return name.split(":")[0]


def _read_json(path):
    try:
        data = json.loads(Path(path).read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def configured_brains():
    """Every model named as fast, large or embed: in use now, in settings.json and in the shared file."""
    names = {CFG.get("local_model"), CFG.get("large_model"), CFG.get("embed_model")}
    for source in (load(), _read_json(SHARED_FILE)):
        for key in ("local_model", "large_model", "embed_model", "fast", "large", "embed"):
            names.add(source.get(key))
    return {n for n in names if n}


def protected_brains(app=None):
    """Models that are never offered for removal: the configured ones (also by base name, because a brain may be
    set without its tag), clean_models' keep set, the vision model, a download waiting, and whatever Ollama has loaded."""
    from engine import memguard
    names = configured_brains() | {FAST_DEFAULT, INKLING, env("VISION_MODEL", "qwen3.5:4b")}
    if app is not None:
        pending = app.store.get_state("big_brain_pending")
        if pending:
            names.add(pending)
    names |= {m["name"] for m in memguard.loaded_models()}
    return names


def _is_protected(name, protected):
    """Same model, or the same base name (so a brain set without its tag, or another size of it, is kept too)."""
    return any(_tagged(name) == _tagged(p) or _base(name) == _base(p) for p in protected)


def _installed():
    import requests
    return requests.get(CFG["ollama_url"] + "/api/tags", timeout=10).json().get("models", [])


def unused_brains(app=None):
    """Installed Ollama models that are not the fast, large or embed brain: [{"name", "gb"}]. Models you already
    said no to (once per model) are left out."""
    try:
        models = _installed()
    except Exception:
        return []
    keep = protected_brains(app)
    if not any(_is_protected(m["name"], keep) for m in models):
        return []   # nothing in use is installed (yet): remove nothing
    out = []
    for m in models:
        if _is_protected(m["name"], keep):
            continue
        if app is not None and app.store.get_state(f"brain_declined:{m['name']}"):
            continue
        out.append({"name": m["name"], "gb": round(m.get("size", 0) / 1e9, 1)})
    return out


def remove_brains(names, app=None):
    """Removes the named brains unless one has become configured or loaded since the question was asked.
    Returns [{"name", "gb"}] for the ones actually removed."""
    import requests
    keep = protected_brains(app)
    try:
        sizes = {m["name"]: m.get("size", 0) for m in _installed()}
    except Exception:
        sizes = {}
    removed = []
    for n in names:
        if _is_protected(n, keep):
            log("SYSTEM", f"Kept {n}: it is in use now")
            continue
        try:
            if requests.delete(CFG["ollama_url"] + "/api/delete", json={"model": n}, timeout=60).ok:
                removed.append({"name": n, "gb": round(sizes.get(n, 0) / 1e9, 1)})
        except Exception:
            continue
    if removed:
        log("SYSTEM", f"Removed unused brains: {', '.join(r['name'] for r in removed)}")
    return removed


def brain_offer_text(unused):
    listed = ", ".join(f"{u['name']} ({u['gb']} GB)" for u in unused)
    return (f"These brains are downloaded but not used: {listed}. Should I remove them and free "
            f"{sum(u['gb'] for u in unused):.1f} GB?")


def decline_brains(app, names):
    for n in names:
        app.store.set_state(f"brain_declined:{n}", "1")


INKLING = "hf.co/unsloth/Inkling-2-Mini-GGUF:UD-IQ3_XXS"


def inkling_default(app):
    """3.6, once: Inkling 2 Mini becomes the large (local) brain, as you asked, if the laptop has the memory.
    It downloads in the background while the connection works; the current brains keep working meanwhile."""
    from engine.config import ram_mb
    if app.store.get_state("inkling_v36") or not installed_models():
        return False
    app.store.set_state("inkling_v36", "1")
    if any(m.startswith(INKLING) for m in installed_models()):
        _switch(app, INKLING)
        return True
    if 0 < ram_mb() < NEEDS_RAM_MB[INKLING]:
        log("SYSTEM", "Inkling 2 Mini needs about 14 GB of memory; this computer has less, so it isn't downloaded")
        return False
    app.store.set_state("big_brain_pending", INKLING)   # replaces an older plan (gpt-oss)
    app.store.set_state("big_brain_retry_at", datetime.now().isoformat(timespec="seconds"))
    app.add_message("actos", "As you asked, Inkling 2 Mini becomes my local brain for everything that needs thinking. "
                             "It's 11.7 GB and downloads in the background while the internet works (it continues "
                             "after breaks). Quick commands stay on the fast brain, so I stay quick meanwhile.")
    return True


def fix_ollama(app, model, error):
    """A brain that this Ollama can't run yet (too new): update Ollama, then switch the brain on again (3.6).
    Uses Ubuntu's password dialog, or no password if you allowed that. At most once a day."""
    import threading
    if not re.search(r"architecture|unknown model|not supported|newer version", error, re.I):
        return False
    last = app.store.get_state("ollama_updated_at")
    if last and datetime.now() - datetime.fromisoformat(last) < timedelta(hours=24):
        return False
    if getattr(getattr(app, "network", None), "state", "online") != "online":
        app.store.set_state("ollama_update_pending", model)
        return False
    app.store.set_state("ollama_updated_at", datetime.now().isoformat(timespec="seconds"))
    app.store.set_state("ollama_update_pending", "")
    app.add_message("actos", f"My Ollama is too old for {model.split('/')[-1]}. I'm updating it now (a few minutes).")

    def run():
        from .updates import run_with_password
        code = run_with_password(["bash", "-c", "curl -fsSL https://ollama.com/install.sh | sh"], DATA / "ollama-update.log")
        if code == 0:
            _set_large(app, model)
            log("SYSTEM", "Ollama updated")
            app.add_message("actos", f"Ollama is updated, and {model.split('/')[-1]} is switched on again.")
        else:
            app.add_message("actos", "Updating Ollama didn't work (details in Settings > Report). You can run it yourself: "
                                     "curl -fsSL https://ollama.com/install.sh | sh")
    threading.Thread(target=run, daemon=True).start()
    return True


def retry_download(app, now=None):
    """Called by the background loop: tries a failed brain download again when its time has come
    (and only while the connection works, so a break doesn't use up the retry)."""
    if getattr(getattr(app, "network", None), "state", "online") != "online":
        return None
    model = app.store.get_state("big_brain_pending")
    when = app.store.get_state("big_brain_retry_at")
    now = now or datetime.now()
    if not model or (when and now < datetime.fromisoformat(when)):
        return None
    app.store.set_state("big_brain_retry_at", (now + timedelta(hours=6)).isoformat(timespec="seconds"))  # no double start
    ok, msg = set_brain(app, model)
    log("SYSTEM", f"Brain download again: {msg}")
    return msg


def memory_view():
    from engine.tools import CTX
    return {"facts": list(CTX.memory.facts), "summary": CTX.memory.summary}


def forget_fact(fact):
    from engine.tools import CTX
    if fact in CTX.memory.facts:
        CTX.memory.facts.remove(fact)
        CTX.memory._save()
        return True, "Forgotten."
    return False, "That fact isn't stored."


# ------------------------------------------------------------------ problem report
SECRET = re.compile(r"(key|password|token|secret)[^\n:=]*[:=]\s*\S+", re.I)


def _run(cmd, timeout=20):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, shell=isinstance(cmd, str))
        return (r.stdout + r.stderr).strip()
    except Exception as e:
        return f"({e})"


def create_report(app):
    """Everything needed to find a problem, in one file in Downloads, without passwords or keys."""
    from engine import cloud
    lines = [f"ActOS report, {datetime.now():%Y-%m-%d %H:%M}"]

    def section(title, body):
        lines.extend(["", f"== {title}", str(body).strip() or "(nothing)"])
    section("Version", (OS_DIR / "VERSION").read_text() if (OS_DIR / "VERSION").exists() else "unknown")
    src = app.mic.get("source")
    section("Microphone in ActOS", f"{src.device_name if src else 'none'}; working: {getattr(src, 'ok', False)}; "
            f"reconnects: {getattr(src, 'reconnects', 0)}; reason: {app.mic.get('reason', '')}")
    section("Listening switched on or off (last 5)", "\n".join(app.listening_history()) if hasattr(app, "listening_history") else "")
    section("Microphone hardware (arecord -l)", _run(["arecord", "-l"]))
    section("Audio inputs (wpctl)", _run("wpctl status | sed -n '/Sources:/,/Filters:/p'"))
    section("Default input", _run(["pactl", "get-default-source"]))
    try:
        section("Cloud brain", cloud.CloudBrain().test())
    except Exception as e:
        section("Cloud brain", f"test failed: {e}")
    section("Local brain", _run(["ollama", "ps"]) + "\n" + _run(["ollama", "list"]))
    from engine.tools import CTX
    local = getattr(app.brain, "local", app.brain)
    section("Brain settings", f"model: {CFG['local_model']}; working memory: {getattr(getattr(local, 'llm', None), 'num_ctx', '?')} tokens; "
            f"mode: {CFG.get('brain_mode', 'hybrid')}")
    section("Memory", f"facts remembered: {len(CTX.memory.facts)}; conversation messages kept: {len(app.conversation)}; "
            f"summary of older conversation: {'yes' if CTX.memory.summary else 'not yet'}; "
            f"searchable memory: {CTX.rag.count() if CTX.rag else 0} pieces ({CTX.rag.kind if CTX.rag else 'off'})")
    section("Usage (last 14 days)", json.dumps(app.usage()))
    section("Microphone test", json.dumps(getattr(app, "mic_test", None) or "not run yet (Settings > Voice > Test the microphone)"))
    section("Missed speech (last 20, newest last)", _missed_speech())
    section("Microphone levels set by ActOS", json.dumps(_mic_level()))
    section("Seeing the screen", _screen_way())
    section("Microphone settings", _run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SOURCE@"]) + "\n" +
            _run(["sh", "-c", "amixer -c 0 sget 'Internal Mic Boost' 2>/dev/null; amixer -c 0 sget Capture 2>/dev/null | tail -2"]))
    try:
        from .updates import explain_search
        section("Updates", explain_search())
    except Exception as e:
        section("Updates", f"check failed: {e}")
    section("Email", f"connected: {app.mail.enabled}; server: {app.mail.host}; last error: {app.mail.error}")
    section("Calendar", f"links: {len(app.calendar.urls)}; events: {len(app.calendar.events)}; last error: {app.calendar.error}")
    section("Internet", _run("curl -s -o /dev/null -m 10 -w 'google.com answers %{http_code}' https://www.google.com"))
    net = getattr(app, "network", None)
    if net is not None:
        section("Connection", f"now: {net.state}; breaks in the last 24 h: {net.drops_today()}; recent: " +
                ", ".join(f"{datetime.fromtimestamp(t):%H:%M} {s}" for t, s in net.history[-10:]))
    wifi_script = ("nmcli -t -f DEVICE,TYPE,STATE device; iw dev 2>/dev/null | grep -E 'Interface|channel'; "
                   "for d in $(nmcli -t -f DEVICE,TYPE device | awk -F: '$2==\"wifi\"{print $1}'); do iw dev $d get power_save; done; "
                   "resolvectl status 2>/dev/null | grep -E 'DNS Servers|Current DNS' | head -4")
    section("Wi-Fi", _run(["sh", "-c", wifi_script]))
    section("Disk", _run(["df", "-h", str(HOME)]))
    log_file = DATA / "actos.log"
    if log_file.exists():
        tail = log_file.read_text(errors="replace").splitlines()[-400:]
        important = [l for l in tail if re.search(r"error|micro|cloud|fail|traceback", l, re.I)]
        section("Recent problems in the log", "\n".join(important[-60:]))
    from engine.ledger import LEDGER
    steps = LEDGER.tail(60, kinds={"tool", "refused", "asked", "check"})
    section("Last steps (from the permanent record)", "\n".join(
        f"{r['time']} {r['kind']} {r.get('tool') or r.get('title') or r.get('question', '')}"
        f"{'' if r.get('ok', r.get('approved', True)) else ' -> NOT OK: ' + str(r.get('error') or r.get('detail') or r.get('reason') or r.get('answer') or 'no')}"
        f"{' (heard: ' + repr(r['heard'][:60]) + ')' if r.get('kind') == 'asked' and r.get('heard') else ''}"
        for r in steps))
    from engine.ui import redact
    from engine.tools import hide_confidential, confidential_dirs
    text = hide_confidential(redact(SECRET.sub(lambda m: m.group(1) + ": [hidden]", "\n".join(lines))))
    for d in confidential_dirs():   # 6.5: the confidential folders stay out of the report too
        text = text.replace(d, "[confidential folder]")
    folder = HOME / "Downloads"
    folder.mkdir(exist_ok=True)
    path = folder / f"actos-report-{datetime.now():%Y%m%d-%H%M}.txt"
    path.write_text(text + "\n")
    return path


__all__ = ["shutil"]
