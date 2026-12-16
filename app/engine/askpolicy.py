"""6.1: ActOS asks only when it matters. Everything else it just does.

It still asks before:
- deleting or removing something (files, the trash, apps, memories, brains, an undo that throws work away),
- an unsafe web address or download (plain http, a bare IP address, disguised or throw-away domains,
  programs downloaded from outside Ubuntu's app sources, "download and run" commands),
- anything to do with paying,
- shutting down or restarting (unsaved work would be lost).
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
    if DELETING.search(q) or PAYING.search(q) or DOWNLOAD_AND_RUN.search(q):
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
