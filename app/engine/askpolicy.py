"""6.1: ActOS asks only when it matters (6.5: also before sending or posting). Everything else it just does.

It still asks before:
- deleting or removing something (files, the trash, apps, memories, brains, an undo that throws work away),
- an unsafe web address or download (plain http, a bare IP address, disguised or throw-away domains,
  programs downloaded from outside Ubuntu's app sources, "download and run" commands),
- anything to do with paying,
- shutting down or restarting (unsaved work would be lost),
- 6.5: sending or posting something in your name: sending an email or message, posting, publishing, uploading
  to a site, submitting a form (the owner's decision of 18 Dec 2026: once sent, it can't be taken back).
Every other question is answered "yes" by ActOS itself and written to the ledger, so you can see it later."""
import re

DELETE_TOOLS = {"delete_file", "empty_trash", "remove_duplicates", "remove_app", "forget", "forget_skill", "undo"}
ALWAYS_TOOLS = {"power"}

DELETING = re.compile(
    r"\b(delete[sd]?|deleting|remove[sd]?|removing|uninstall\w*|erase|wipe|purge|trash|forget|format)\b"
    r"|\b(rm|rmdir|shred|unlink|wipefs|mkfs(\.\w+)?|truncate)\b(?=\s)|\bdd\s+\w+=|(^|\s)-delete\b"
    r"|\bgit\s+(reset\s+--hard|clean)\b|\bfdisk\b|\bparted\b", re.I)
PAYING = re.compile(
    r"\b(pay|paying|payment|purchase|buy|buying|checkout|check out|place (the |an )?order|order now|"
    r"credit card|debit card|card number|cvv|cvc|iban|bank transfer|wire transfer|paypal|upi|donate|billing)\b", re.I)
URL = re.compile(r"\b(?:https?://|www\.)[^\s\"'<>)]+", re.I)
RISKY_TLD = re.compile(r"\.(zip|mov|xyz|top|click|tk|ml|ga|cf|gq|work|loan|country|kim|men|date|racing|review|"
                       r"download|stream|gdn|bid|win|cam|rest|icu)$", re.I)
PROGRAM_FILE = re.compile(r"\.(exe|msi|bat|cmd|scr|ps1|vbs|apk|sh|run|bin|appimage|deb|rpm|jar)(\?|$)", re.I)
# 6.5: sending or posting. A button with one of these names sends something; so do these commands.
SEND_BUTTON = re.compile(r"^\W*(send|send now|send email|send message|post|post now|publish|submit|reply|reply all|"
                         r"forward|tweet|share|upload|comment|place comment|save and send)\W*$", re.I)
SEND_KEYS = re.compile(r"^\s*(ctrl|control|cmd|meta)\s*\+\s*(enter|return)\s*$", re.I)
SEND_COMMAND = re.compile(
    r"\b(sendmail|mutt|msmtp|swaks|mailx?\s+-s)\b|\bcurl\b[^|;&]*(\s-X\s*(POST|PUT|PATCH)\b|\s--data\S*|\s-d\s|"
    r"\s-F\s|\s--form\b|\s-T\s|\s--upload-file\b)|\bgit\s+push\b|\bgh\s+(pr|issue|release|gist|repo)\s+create\b|"
    r"\bgh\s+(pr|issue)\s+comment\b|\b(scp|sftp)\s|\brsync\b[^|;&]*\s\S+:\S*|\btwine\s+upload\b|"
    r"\b(npm|cargo)\s+publish\b|\bwget\b[^|;&]*--post", re.I)
SENDING = re.compile(r"\bthis (sends|posts)\b", re.I)


def sending_step(tool, args):
    """6.5: a step that sends or posts something in your name, described for the question, or "" if not."""
    args = args or {}
    if tool in ("click", "browser_click", "click_element"):
        label = str(args.get("name") or args.get("text") or "")
        if SEND_BUTTON.match(label):
            return f"clicking “{label.strip()}”"
    if tool in ("browser_press", "press_keys") and SEND_KEYS.match(str(args.get("keys", ""))):
        return f"pressing {args.get('keys')} (it sends in most mail and chat apps)"
    if tool == "run_command" and SEND_COMMAND.search(str(args.get("command", ""))):
        return f"the command {str(args.get('command'))[:200]}"
    return ""


DOWNLOAD_AND_RUN = re.compile(r"\b(curl|wget)\b[^|;&]*\|\s*(sudo\s+)?(ba|z|da)?sh\b|\bdownload and install\b", re.I)


def unsafe_url(url):
    """True for an address that is risky to open or download from. A plain https site is fine."""
    u = str(url or "").strip()
    if not u:
        return False
    if not re.match(r"^\w+://", u):
        u = "https://" + u
    scheme, rest = u.split("://", 1)
    host = rest.split("/")[0].split("?")[0].split("#")[0].split("@")[-1].split(":")[0].lower()
    if host in ("localhost", "127.0.0.1", "::1"):
        return False
    if scheme.lower() != "https":
        return True
    if re.fullmatch(r"[\d.]+", host) or "xn--" in host or RISKY_TLD.search(host):
        return True
    path = rest[len(rest.split("/")[0]):]
    return bool(PROGRAM_FILE.search(path.split("#")[0]))


def needs_asking(tool, question):
    """True when ActOS must ask you before this step."""
    q = question or ""
    if tool in DELETE_TOOLS or tool in ALWAYS_TOOLS:
        return True
    if re.search(r"\b(shut ?down|restart|reboot|power ?off)\b", q, re.I) and tool in ("power", "", None):
        return True
    if DELETING.search(q) or PAYING.search(q) or DOWNLOAD_AND_RUN.search(q) or SENDING.search(q):
        return True
    return any(unsafe_url(u) for u in URL.findall(q))


def only_when_needed(ask, current_tool=lambda: "", note=None):
    """Wraps the asking function: asks only when needs_asking says so, otherwise says yes itself."""
    def confirm(question):
        tool = current_tool()
        if needs_asking(tool, question):
            return ask(question)
        if note:
            note(tool, question)
        return True
    return confirm
