"""Finding new ActOS versions. At start and every few minutes, ActOS looks for a newer actos.zip
in Downloads, your home folder and any mounted USB stick, and asks whether to install it."""
import glob
import os
import re
import shlex
import shutil
import subprocess
import zipfile
from pathlib import Path

from engine.config import HOME, OS_DIR
from engine.ui import log

from . import releasesig


def installed_version():
    try:
        return int((OS_DIR / "VERSION").read_text().strip())
    except (OSError, ValueError):
        return 0


def release_name(build):
    """The version name you see: build 32 is 3.2, build 33 is 3.3, build 40 is 4.0. The build number keeps
    counting behind it, so older ActOS versions still recognize a new one."""
    return f"{build // 10}.{build % 10}" if build else "?"


def installed_release():
    return release_name(installed_version())


def zip_release(path):
    return release_name(zip_version(path))


def zip_version(path):
    try:
        with zipfile.ZipFile(path) as z:
            name = next((n for n in z.namelist() if n.endswith("VERSION") and n.count("/") <= 1), None)
            return int(z.read(name).decode().strip()) if name else 0
    except (OSError, ValueError, zipfile.BadZipFile, KeyError):
        return 0


LOCALIZED_DOWNLOADS = ["Downloads", "Descargas", "Téléchargements", "Scaricati", "Transferências", "Downloads",
                       "Pobrane", "Загрузки", "ダウンロード", "下载"]
LOCALIZED_DESKTOPS = ["Desktop", "Escritorio", "Schreibtisch", "Bureau", "Scrivania", "Área de Trabalho"]


def _xdg_dir(kind):
    """The user's real folder for downloads or the desktop, in whatever language the system uses."""
    try:
        # asked for the same home folder ActOS uses (tests point HOME elsewhere)
        out = subprocess.run(["xdg-user-dir", kind], capture_output=True, text=True, timeout=5,
                             env=dict(os.environ, HOME=str(HOME))).stdout.strip()
        if out and out != str(HOME):
            return Path(out)
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:  # the same information, read directly
        for line in (HOME / ".config/user-dirs.dirs").read_text().splitlines():
            if line.startswith(f"XDG_{kind}_DIR="):
                return Path(line.split("=", 1)[1].strip('"').replace("$HOME", str(HOME)))
    except OSError:
        pass
    return None


def search_folders():
    """Every folder an update may be in: downloads (any language), desktop, home, USB sticks."""
    folders = [_xdg_dir("DOWNLOAD"), _xdg_dir("DESKTOP")]
    folders += [HOME / n for n in LOCALIZED_DOWNLOADS + LOCALIZED_DESKTOPS] + [HOME]
    for pattern in ("/media/*/*", "/run/media/*/*", "/mnt", "/mnt/*"):
        folders += [Path(p) for p in glob.glob(pattern)]
    seen, out = set(), []
    for f in folders:
        if f and f.is_dir() and f.resolve() not in seen:
            seen.add(f.resolve())
            out.append(f)
    return out


def candidates(include_unsigned=False):
    """All ActOS zips found, with their versions: [(version, path)]. Any capitalization: actos.zip, ActOS (1).zip.
    4.2: only zips with a valid release signature count, unless include_unsigned (to explain what was found)."""
    found = []
    for folder in search_folders():
        try:
            for p in folder.iterdir():
                if p.is_file() and p.suffix.lower() == ".zip" and p.name.lower().startswith("actos"):
                    if include_unsigned or releasesig.verify(p)[0]:
                        found.append((zip_version(p), str(p)))
        except OSError:
            continue
    return found


def find_update():
    """The newest ActOS zip that is newer than what's installed, or None."""
    current = installed_version()
    newer = [c for c in candidates() if c[0] > current]
    return max(newer) if newer else None


def explain_search():
    """For "Check for updates" and the report: what is installed, where ActOS looked, what it found."""
    current = installed_version()
    found = candidates(include_unsigned=True)
    lines = [f"Installed: version {installed_release()} (build {current or 'unknown'})."]
    lines.append("Looked in: " + ", ".join(str(f).replace(str(HOME), "~") for f in search_folders()[:8]) + ".")
    if not found:
        lines.append("No ActOS zip found there. Download actos.zip into one of these folders, or put it on a USB stick.")
    for version, path in sorted(found, reverse=True)[:5]:
        ok, why = releasesig.verify(path)
        if not ok and version <= current:
            continue   # an older zip without a signature: nothing to say about it
        if not ok:
            lines.append(f"Found {Path(path).name} in {str(Path(path).parent).replace(str(HOME), '~')}, but I won't install it: "
                         f"{why}. To install it anyway, unpack the zip and run `bash install.sh` from the unpacked folder.")
            continue
        status = ("newer: ready to install" if version > current else
                  "can't read its version (is it an ActOS zip?)" if version == 0 else "not newer")
        lines.append(f"Found {Path(path).name} in {str(Path(path).parent).replace(str(HOME), '~')}: version "
                     f"{zip_release(path) if version else '?'}, {status}.")
    return " ".join(lines)


def ask_password(title="ActOS needs your password"):
    """Ubuntu's own password dialog (zenity). Returns the password, or None if you cancel.
    The password is only passed to sudo, never stored or logged."""
    if not shutil.which("zenity"):
        return None
    r = subprocess.run(["zenity", "--password", f"--title={title}"], capture_output=True, text=True)
    return r.stdout.rstrip("\n") if r.returncode == 0 else None


def run_with_password(cmd, log_path, status=None, ask=ask_password):
    """Runs a command that uses sudo, without a terminal window: it runs in a private pseudo-terminal, and when
    sudo asks for the password, Ubuntu's password dialog appears (once; sudo remembers it for the rest of the run).
    Every line of output goes to log_path; status(text) gets short progress lines. Returns the exit code."""
    import os
    import pty
    import select
    pid, fd = pty.fork()
    if pid == 0:
        os.environ["DEBIAN_FRONTEND"] = "noninteractive"
        os.environ["ACTOS_NONINTERACTIVE"] = "1"   # the installer never asks its questions during an update
        os.execvp(cmd[0], cmd)
    tries, tail = 0, b""
    with open(log_path, "wb") as out:
        while True:
            try:
                ready, _, _ = select.select([fd], [], [], 1.0)
                if not ready:
                    if os.waitpid(pid, os.WNOHANG)[0]:
                        break
                    continue
                data = os.read(fd, 4096)
            except OSError:
                break
            if not data:
                break
            out.write(data)
            out.flush()
            tail = (tail + data)[-400:]
            if re.search(rb"\[sudo\] password for|[Pp]assword( for [^:]*)?: ?$", tail):
                tries += 1
                pw = ask("ActOS needs your password to install the update") if tries <= 3 else None
                if pw is None:
                    os.kill(pid, 15)
                    break
                os.write(fd, pw.encode() + b"\n")
                pw = None
                tail = b""
            elif status:
                for line in data.decode(errors="replace").splitlines():
                    m = re.match(r"\s*==>\s*(.+)", line) or re.match(r"\s*(Installing|Downloading|Setting up|Removing) .+", line)
                    if m:
                        status(m.group(1) if m.lastindex else m.group(0))
    try:
        _, code = os.waitpid(pid, 0)
        return os.waitstatus_to_exitcode(code)
    except ChildProcessError:
        return 1


def start_installer(path, finished=None, status=None):
    """Installs the update in the background. No terminal window: with password-free admin rights it just runs;
    otherwise Ubuntu's password dialog asks once. Progress and the result go to status/finished (version 31)."""
    import threading
    from engine.config import DATA
    log_path = DATA / "update.log"
    ok, why = releasesig.verify(path)   # actos-update checks again on its own copy
    if not ok:
        log("SYSTEM", f"Update refused: {why}")
        if status:
            status(releasesig.refusal(why))
        return False
    passwordless = subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode == 0
    if not passwordless and not shutil.which("zenity"):
        # last resort: a terminal window where you can type the password
        command = f"actos-update {shlex.quote(str(path))}; echo; read -p 'Press Enter to close.' x"
        for term in (["x-terminal-emulator", "-e"], ["gnome-terminal", "--"], ["kgx", "--"], ["foot"]):
            if shutil.which(term[0]):
                subprocess.Popen(term + ["bash", "-lc", command], start_new_session=True)
                log("SYSTEM", "Update opened in a terminal window (it asks for your password)")
                if status:
                    status("A terminal window opened (it may be behind ActOS): type your password there.")
                return True
        return False

    def run():
        if status:
            status("Starting the update…")
        try:
            code = run_with_password(["actos-update", "--yes", str(path)], log_path, status)
        except Exception as e:
            log("ERROR", f"update: {e}")
            code = 1
        ok = code == 0
        if not ok:
            try:
                lines = [l for l in log_path.read_text(errors="replace").splitlines() if l.strip()][-4:]
            except OSError:
                lines = []
            log("SYSTEM", f"Update failed (code {code}): " + " | ".join(lines))
            if status:
                status("The update didn't finish: " + (lines[-1][:160] if lines else f"code {code}") + " (details: Settings > Report)")
        else:
            log("SYSTEM", "Update installed.")
            if status:
                status("Update installed. ActOS restarts in a moment.")
        if finished:
            finished(ok)
    threading.Thread(target=run, daemon=True).start()
    return True


__all__ = ["release_name", "find_update", "start_installer", "installed_version", "installed_release", "zip_release", "explain_search", "Path"]
