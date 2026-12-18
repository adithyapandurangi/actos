"""5.7: the few places where Linux and Windows differ, in one file.

ActOS runs on Ubuntu today. This is the first step towards Windows: paths, opening files and links, memory size,
private files, and a clear "not on Windows yet" for abilities that still need Linux. Nothing here changes what
happens on Linux.
"""
import os
import sys
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"

# Abilities built on Linux tools (ydotool, AT-SPI, nmcli, apt, bash, GNOME screenshots). On Windows they answer
# "not on Windows yet" instead of failing with a confusing error. run_command is here because its safety checks
# understand bash, not PowerShell.
NOT_ON_WINDOWS = {
    "see_window", "screen_elements", "click_element", "type_into", "scroll", "do_on_screen", "click", "fill_field", "type_text", "press_keys",
    "wifi", "bluetooth", "brightness", "battery", "power",
    "install_app", "remove_app", "update_system", "install_software",
    "look_at_screen", "read_screen_text", "run_command",
}


def not_here(tool):
    """The message for an ability that doesn't work on this system yet, or "" when it does."""
    if IS_WINDOWS and tool in NOT_ON_WINDOWS:
        return f"Not done: {tool.replace('_', ' ')} is not on Windows yet. It works on Ubuntu."
    return ""


def app_dir():
    """Where ActOS itself is installed: /opt/actos on Linux, %LOCALAPPDATA%\\ActOS on Windows."""
    if IS_WINDOWS:
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "ActOS"
    return Path("/opt/actos")


def opener(target):
    """The command that shows a file, folder or web address with its default app."""
    if IS_WINDOWS:
        # rundll32 opens files and links without a shell, so & and spaces in a web address need no quoting
        return ["rundll32", "url.dll,FileProtocolHandler", str(target)]
    return ["xdg-open", str(target)]


def can_open():
    """Whether this computer has a way to show files on screen."""
    if IS_WINDOWS:
        return True
    import shutil
    return bool(shutil.which("xdg-open"))


def ram_mb():
    """Total memory (RAM) in MB, or 0 if it can't be read."""
    try:
        for line in open("/proc/meminfo"):
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError):
        pass
    if IS_WINDOWS:
        try:
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                            ("free", ctypes.c_ulonglong), ("page_total", ctypes.c_ulonglong),
                            ("page_free", ctypes.c_ulonglong), ("virtual_total", ctypes.c_ulonglong),
                            ("virtual_free", ctypes.c_ulonglong), ("extended", ctypes.c_ulonglong)]
            s = Status()
            s.length = ctypes.sizeof(Status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)):
                return s.total // (1024 * 1024)
        except Exception:
            pass
    try:
        import psutil
        return psutil.virtual_memory().total // (1024 * 1024)
    except Exception:
        return 0


def windows_downloads():
    """The Downloads folder Windows knows (it can be moved, for example to D:), or None."""
    if not IS_WINDOWS:
        return None
    try:
        import ctypes
        import uuid
        folder = uuid.UUID("374DE290-123F-4565-9164-39C4925E467B")   # FOLDERID_Downloads
        guid = (ctypes.c_byte * 16).from_buffer_copy(folder.bytes_le)
        out = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out)) == 0:
            path = Path(out.value)
            ctypes.windll.ole32.CoTaskMemFree(out)
            return path
    except Exception:
        pass
    return None


def private(path):
    """Make a file readable only by you. On Windows your user folder is already private, so nothing to do."""
    if IS_WINDOWS:
        return
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
