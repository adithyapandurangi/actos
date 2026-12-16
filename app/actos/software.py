"""Getting and installing software (3.6).

download_file     downloads a link into Downloads. A weak connection doesn't break it: it waits for the
                  connection, continues where it stopped, and tries again.
install_software  installs a program from whatever it comes as: a .deb, an AppImage, a snap or flatpak file,
                  a zip or tar archive, a folder with a Python or Node project or an install script, a download
                  link, or just its name ("Falcon Studio", "VLC"). It finds the file in Downloads, Desktop,
                  Documents or Applications, sets the program up so it opens from the app list and by voice
                  ("open Falcon Studio"), and starts it once to check that it really works.

Installing asks first (once: a yes is remembered, like every other kind of action).

4.0: an install that takes longer than GRACE seconds carries on in the background, with no time limit. ActOS stays
usable, says now and then how far it is, and says when it's done (or why it didn't work). Stop during the request,
or "stop the installation" later, ends it. An unpacked folder is preferred over the zip it came from.
"""
import difflib
import json
import os
import re
import shutil
import subprocess
import signal
import tarfile
import tempfile
import threading
import time
import zipfile
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote, urlparse

import requests

from engine import brain as engine_brain
from engine import tools as engine_tools
from engine.browser import human_size, remember_download, safe_name, unique_path
from engine.config import HOME, downloads_dir
from engine.tools import CTX, B, S, prepare_command, tool
from engine.ui import log

from .abilities import UA, confirm, install_by_name, run

APPS = HOME / "Applications"
BIN = HOME / ".local" / "bin"
MENU = HOME / ".local" / "share" / "applications"
ICONS = HOME / ".local" / "share" / "icons"

PACKAGES = ((".deb", "deb"), (".appimage", "appimage"), (".snap", "snap"), (".flatpakref", "flatpak"),
            (".flatpak", "flatpak"), (".whl", "wheel"), (".tar.gz", "archive"), (".tgz", "archive"),
            (".tar.xz", "archive"), (".txz", "archive"), (".tar.bz2", "archive"), (".tbz2", "archive"),
            (".tar", "archive"), (".zip", "archive"), (".7z", "archive"), (".run", "script"))
PROJECT_MARKERS = ("install.sh", "setup.sh", "pyproject.toml", "setup.py", "requirements.txt", "package.json",
                   "main.py", "app.py", "index.html")
FILLER = {"the", "a", "an", "app", "application", "software", "program", "programme", "setup", "installer", "install",
          "file", "my", "please", "latest", "version", "for", "linux", "ubuntu"}
GUI_IMPORTS = re.compile(r"^\s*(import|from)\s+(tkinter|customtkinter|PyQt\d|PySide\d|gi\b|wx\b|kivy|pygame|flet|"
                         r"dearpygui|streamlit|gradio|flask|fastapi|dash|nicegui|panel|webview)", re.M)
WEB_PORTS = (("streamlit", 8501), ("gradio", 7860), ("dash", 8050), ("fastapi", 8000), ("flask", 5000),
             ("nicegui", 8080), ("panel", 5006))


class Stopped(Exception):
    pass


# ------------------------------------------------------------------ downloading
GRACE = 20               # 4.0: seconds an install may take before it moves to the background
PROGRESS_EVERY = 300     # seconds between "still installing" messages
RUNNING = {}             # name -> cancel event, for every install running right now
_here = threading.local()  # inside a background install: its own Stop, and where progress lines go


def _stopped():
    cancel = getattr(_here, "cancel", None)
    if cancel is not None:     # a background install: its own Stop, or the Stop of the request that started it
        outer = getattr(_here, "outer", None)
        return cancel.is_set() or (outer is not None and outer.is_set())
    return CTX.stop is not None and CTX.stop.is_set()


def run_long(command, cwd=None, env=None, shell=False):
    """4.0: a long install step. No time limit; Stop ends it (and everything it started). Output goes to progress."""
    proc = subprocess.Popen(command, shell=shell, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, errors="replace", start_new_session=True)
    lines = deque(maxlen=300)
    report = getattr(_here, "report", None)      # the reader runs in its own thread: take the hook along

    def read():
        for line in iter(proc.stdout.readline, ""):     # line by line, as they come
            line = line.rstrip()
            if line.strip():
                lines.append(line)
                if report:
                    report(line)
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    while proc.poll() is None:
        if _stopped():
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    pass
            raise Stopped()
        time.sleep(0.3)
    reader.join(timeout=5)
    return SimpleNamespace(returncode=proc.returncode, stdout="\n".join(lines), stderr="")


def _online():
    from . import tools as actos_tools
    return getattr(getattr(actos_tools.APP, "network", None), "state", "online") == "online"


def _pause(seconds):
    end = time.time() + seconds
    while time.time() < end:
        if _stopped():
            raise Stopped()
        time.sleep(0.5)


def _name_from(response, url):
    cd = response.headers.get("Content-Disposition", "")
    m = (re.search(r"filename\*\s*=\s*[\w-]*''([^;]+)", cd, re.I) or re.search(r'filename\s*=\s*"([^"]+)"', cd, re.I)
         or re.search(r"filename\s*=\s*([^;]+)", cd, re.I))
    name = unquote(m.group(1).strip()) if m else unquote(Path(urlparse(response.url).path).name)
    return safe_name(name or urlparse(url).netloc or "download")


def fetch(url, folder=None, tries=8, offline_wait=900, session=None):
    """Downloads url into folder (Downloads by default) and returns the file. Breaks are survived: while the
    connection is down it waits (up to 15 minutes), then continues where it stopped (if the server allows it)."""
    folder = Path(folder or downloads_dir())
    s = session or requests.Session()
    s.headers.update(UA)
    part = name = None
    failures, offline_since, last_error = 0, None, ""
    while True:
        if _stopped():
            raise Stopped()
        try:
            have = part.stat().st_size if part is not None and part.exists() else 0
            with s.get(url, stream=True, timeout=(20, 90), allow_redirects=True,
                       headers={"Range": f"bytes={have}-"} if have else {}) as r:
                if r.status_code == 416 and have:     # nothing left to load: it was already complete
                    break
                r.raise_for_status()
                if name is None:
                    name = _name_from(r, url)
                    part = folder / f".{name}.part"   # hidden until complete
                    note = folder / f".{name}.part.url"
                    if part.exists() and part.stat().st_size and r.status_code == 200 and read(note) == url:
                        continue                      # an earlier try loaded part of it: ask for the rest
                    note.write_text(url)
                    size = int(r.headers.get("Content-Length") or 0)
                    free = shutil.disk_usage(folder).free
                    if size and size > free - 500_000_000:
                        raise RuntimeError(f"{name} is {size / 1e9:.1f} GB and the disk has only {free / 1e9:.1f} GB free")
                if have and r.status_code != 206:
                    have = 0                          # this server can't continue a download: from the start
                total = have + int(r.headers.get("Content-Length") or 0)
                got, step = have, 10
                with open(part, "ab" if have else "wb") as f:
                    for chunk in r.iter_content(256 * 1024):   # small pieces: a break loses little
                        if _stopped():
                            raise Stopped()
                        f.write(chunk)
                        got += len(chunk)
                        if total and got * 100 // total >= step:
                            log("TASK", f"Downloading {name}: {got * 100 // total}%")
                            step = got * 100 // total + 10
                if total and got < total:
                    raise requests.exceptions.ChunkedEncodingError("the connection broke off")
            break
        except Stopped:
            raise
        except requests.HTTPError as e:
            code = e.response.status_code if e.response is not None else 0
            if code in (401, 403, 404, 410):
                raise RuntimeError(f"the link doesn't work (the server answered {code}"
                                   f"{': not found' if code in (404, 410) else ': it needs a sign-in'}). If you need to "
                                   "sign in or click through a page, use the browser tools instead")
            failures, last_error = failures + 1, f"server error {code}"
        except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError) as e:
            last_error = str(e)[:120]
            if not _online():                          # the Wi-Fi is down: wait for it, this isn't a failed try
                offline_since = offline_since or time.time()
                if time.time() - offline_since > offline_wait:
                    raise RuntimeError("the internet connection has been down for 15 minutes; the part already "
                                       "loaded is kept, so asking again later continues the download")
                _pause(10)
                continue
            failures += 1
        offline_since = None
        log("TASK", f"Download interrupted ({last_error}); trying again")
        if failures >= tries:
            raise RuntimeError(f"the download kept breaking off ({last_error}). What was loaded is kept: asking "
                               "again continues it")
        _pause(min(60, 3 * 2 ** failures))
    target = unique_path(folder / name)
    os.replace(part, target)
    (folder / f".{name}.part.url").unlink(missing_ok=True)
    remember_download(target)
    return target


@tool("download_file", "Download a file from a link into the Downloads folder. Survives a weak connection (continues "
      "where it stopped). For pages where you must click or sign in first, use browser_open and browser_click instead.",
      {"url": S("the download link (https://...)")}, ["url"])
def t_download_file(url):
    url = url.strip()
    from engine.tools import check_url
    check_url(url)
    if not re.match(r"^https?://", url):
        raise RuntimeError("that isn't a web link (it must start with https://)")
    try:
        path = fetch(url)
    except Stopped:
        return "Stopped the download. What was loaded is kept; asking again continues it."
    return f"Downloaded {path} ({human_size(path)})"


# ------------------------------------------------------------------ what is it, and where is it
def kind_of(p):
    n = p.name.lower()
    if p.is_dir():
        return "folder"
    for ext, kind in PACKAGES:
        if n.endswith(ext):
            return kind
    if n.endswith(".py"):
        return "python"
    if n.endswith(".sh"):
        return "script"
    if os.access(p, os.X_OK) and is_elf(p):
        return "binary"
    return None


def is_elf(p):
    try:
        with open(p, "rb") as f:
            return f.read(4) == b"\x7fELF"
    except OSError:
        return False


def looks_installable(folder):
    """A folder counts as a program only if it has something to install or run (not, say, a folder of drawings)."""
    try:
        names = {c.name.lower() for c in folder.iterdir()}
        children = list(folder.iterdir())
    except OSError:
        return False
    if names & set(PROJECT_MARKERS):
        return True
    return any(kind_of(c) in ("deb", "appimage", "snap", "flatpak", "binary") for c in children if c.is_file())


def flat(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


def query_of(text):
    words = [w for w in re.split(r"[^a-z0-9]+", text.lower()) if w and w not in FILLER]
    return "".join(words)


def similarity(query, name):
    """How well a file name fits what you said (1.0 = it contains it). Tolerates small spelling differences,
    so "Falcn Studio" finds Falcon-Studio-1.0.AppImage."""
    f = flat(name)
    if not query or not f:
        return 0.0
    if query in f:
        return 1.0
    n, best = len(query), 0.0
    for i in range(0, max(1, len(f) - n + 1)):
        best = max(best, difflib.SequenceMatcher(None, query, f[i:i + n]).ratio())
    return best


PRIORITY = {"deb": 0, "appimage": 0, "snap": 1, "flatpak": 1, "archive": 2, "folder": 3, "wheel": 3, "script": 4,
            "binary": 4, "python": 5}


def find_local(name):
    """Files and folders that fit the name, best first."""
    query = query_of(name)
    if len(query) < 3:
        return []
    roots = [downloads_dir(), HOME / "Desktop", HOME / "Documents", APPS, HOME]
    seen, hits = set(), []
    for root in roots:
        if not root.is_dir() or root.resolve() in seen:
            continue
        seen.add(root.resolve())
        deepest = 0 if root == HOME else 3        # your home folder: only what's directly in it
        for dirpath, dirnames, filenames in os.walk(root, onerror=lambda e: None):
            here = Path(dirpath)
            depth = len(here.relative_to(root).parts)
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in ("node_modules", "venv", "__pycache__", "snap")]
            for d in dirnames:
                score = similarity(query, d)
                if score >= 0.8 and looks_installable(here / d):
                    hits.append((score, here / d))
            if depth >= deepest:
                dirnames[:] = []                   # their names were checked; don't go further down
            for f in filenames:
                p = here / f
                if f.startswith(".") or kind_of(p) is None:
                    continue
                score = similarity(query, f)
                if score >= 0.8:
                    hits.append((score, p))
    unique = {}
    for score, p in hits:
        unique[p] = max(score, unique.get(p, 0))

    def rank(item):
        p, score = item
        try:
            age = -p.stat().st_mtime
        except OSError:
            age = 0
        return (-round(score, 1), PRIORITY.get(kind_of(p), 9), age)
    ordered = [p for p, _ in sorted(unique.items(), key=rank)]
    # 4.0: a zip that was already unpacked next to it: use the folder (it may hold changes, and saves unpacking)
    folders = {slug(display_name(p)) for p in ordered if p.is_dir()}
    return [p for p in ordered if not (kind_of(p) == "archive" and slug(display_name(p)) in folders)]


def display_name(p):
    """Falcon-Studio-1.0-x86_64.AppImage -> Falcon Studio."""
    n = p.name
    for ext, _ in PACKAGES + ((".py", ""), (".sh", "")):
        if n.lower().endswith(ext):
            n = n[:-len(ext)]
            break
    n = re.sub(r"\s*\(\d+\)$", "", n)                                       # a second copy: name (1)
    n = re.sub(r"[-_ .]+(v?\d+([._]\d+)*[a-z0-9.+~-]*|x86[-_]64|amd64|x64|arm64|aarch64|linux|setup|installer|"
               r"portable|release|final)$", "", n, flags=re.I)
    n = re.sub(r"[-_ .]+(v?\d+([._]\d+)*[a-z0-9.+~-]*|x86[-_]64|amd64|x64|linux)$", "", n, flags=re.I)
    n = re.sub(r"[-_.]+", " ", n).strip() or p.stem
    return n.title() if n == n.lower() else n


def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "program"


# ------------------------------------------------------------------ admin steps and checks
def tail(r, lines=6):
    text = ((r.stdout or "") + "\n" + (r.stderr or "")).strip()
    return " | ".join(l.strip() for l in text.splitlines()[-lines:] if l.strip())[-600:]


def apt_install(*packages, timeout=1800):
    r = run(["apt-get", "install", "-y", *packages], timeout=timeout, sudo=True)
    if r.returncode != 0 and re.search(r"Unable to locate|has no installation candidate|404", (r.stdout or "") + (r.stderr or "")):
        run(["apt-get", "update"], timeout=600, sudo=True)
        r = run(["apt-get", "install", "-y", *packages], timeout=timeout, sudo=True)
    if r.returncode in (126, 127) and "dismissed" in (r.stderr or "").lower() + (r.stdout or "").lower():
        raise RuntimeError("the password dialog was closed, so nothing was installed")
    return r


def userns_restricted():
    """Ubuntu 24.04 and newer stop Electron apps' own sandbox unless they are installed system-wide; such apps
    need --no-sandbox when started from an AppImage or a folder."""
    try:
        return Path("/proc/sys/kernel/apparmor_restrict_unprivileged_userns").read_text().strip() == "1"
    except OSError:
        return False


def quote_exec(arg):
    """Quoting for the Exec line of an app list entry (freedesktop rules)."""
    if re.fullmatch(r"[\w@%+=:,./-]+", arg):
        return arg
    return '"' + re.sub(r'(["`$\\])', r"\\\1", arg) + '"'


def write_launcher(name, script):
    BIN.mkdir(parents=True, exist_ok=True)
    path = BIN / slug(name)
    path.write_text("#!/bin/sh\n# Installed by ActOS\n" + script.strip() + "\n")
    path.chmod(0o755)
    return path


def write_menu_entry(name, command, icon=None, terminal=False):
    """An entry in the app list, so the program shows up there and opens by voice."""
    MENU.mkdir(parents=True, exist_ok=True)
    path = MENU / f"actos-{slug(name)}.desktop"
    exec_line = " ".join(quote_exec(str(a)) for a in command)
    path.write_text("[Desktop Entry]\nType=Application\n"
                    f"Name={name}\nExec={exec_line}\nIcon={icon or 'application-x-executable'}\n"
                    f"Terminal={'true' if terminal else 'false'}\nCategories=Utility;\nComment=Installed by ActOS\n")
    path.chmod(0o755)
    if shutil.which("update-desktop-database"):
        subprocess.run(["update-desktop-database", str(MENU)], capture_output=True, timeout=30)
    return path


def find_icon(root, name):
    """An icon shipped with the program, copied to where the app list looks for icons."""
    picks = []
    for pattern in ("icon.png", "icon.svg", "logo.png", "logo.svg", "*.svg", "*icon*.png", "*logo*.png",
                    "assets/icon*.png", "assets/logo*.png", "public/*.png", "static/*.png", "resources/*.png"):
        picks += sorted(root.glob(pattern))
    for p in picks:
        if p.is_file() and p.stat().st_size < 2_000_000:
            ICONS.mkdir(parents=True, exist_ok=True)
            target = ICONS / f"actos-{slug(name)}{p.suffix.lower()}"
            shutil.copyfile(p, target)
            return str(target)
    return None


def start_check(command, cwd=None, env=None, seconds=6):
    """Starts the program once. Returns None if it's running after a few seconds, otherwise the error it gave."""
    with tempfile.TemporaryFile() as err:
        try:
            proc = subprocess.Popen(command, cwd=cwd, env=env, stdout=subprocess.DEVNULL, stderr=err,
                                    stdin=subprocess.DEVNULL, start_new_session=True)
        except OSError as e:
            return str(e)
        try:
            code = proc.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            return None   # still running: it started
        err.seek(0)
        text = err.read().decode(errors="replace").strip()
        if code == 0:
            return None   # some programs hand over to an already open window and quit
        return (text.splitlines()[-3:] and " | ".join(text.splitlines()[-3:]) or f"it quit with code {code}")[:400]


SANDBOX_ERROR = re.compile(r"SUID sandbox|setuid sandbox|sandbox.*not configured|No usable sandbox|zygote", re.I)


# ------------------------------------------------------------------ the kinds of packages
def install_deb(p):
    package = subprocess.run(["dpkg-deb", "-f", str(p), "Package"], capture_output=True, text=True).stdout.strip()
    r = apt_install(str(p.resolve()))
    if r.returncode != 0:
        raise RuntimeError(f"installing {p.name} didn't work: {tail(r)}")
    entries = []
    if package:
        listed = subprocess.run(["dpkg", "-L", package], capture_output=True, text=True).stdout.splitlines()
        entries = [l for l in listed if l.endswith(".desktop") and "/applications/" in l]
    launch_cmd = ["gio", "launch", entries[0]] if entries and shutil.which("gio") else None
    return {"how": f"as the system package {package or p.name}", "start": launch_cmd,
            "name": display_name(p), "open_as": package}


def install_appimage(p, name):
    APPS.mkdir(parents=True, exist_ok=True)
    target = p if p.parent.resolve() == APPS.resolve() else unique_path(APPS / p.name)
    if target != p:
        shutil.move(str(p), str(target))
    target.chmod(0o755)
    env_prefix = []
    have_fuse = "libfuse.so.2" in subprocess.run(["/sbin/ldconfig", "-p"], capture_output=True, text=True).stdout
    if not have_fuse:   # AppImages need FUSE 2; without it they can still run by unpacking themselves first
        try:
            ok = apt_install("libfuse2t64").returncode == 0 or apt_install("libfuse2").returncode == 0
        except RuntimeError:
            ok = False
        if not ok:
            env_prefix = ["env", "APPIMAGE_EXTRACT_AND_RUN=1"]
    icon, electron = None, False
    with tempfile.TemporaryDirectory() as tmp:
        def unpack(member):
            try:
                subprocess.run([str(target), "--appimage-extract", member], cwd=tmp, capture_output=True, timeout=60)
            except (OSError, subprocess.TimeoutExpired):
                pass
        unpack(".DirIcon")
        unpack("chrome-sandbox")
        root = Path(tmp) / "squashfs-root"
        dir_icon = root / ".DirIcon"
        if dir_icon.is_symlink():   # usually points at the real icon file, which is unpacked separately
            link = os.readlink(dir_icon)
            if not os.path.isabs(link) and ".." not in link:
                unpack(link)
        if dir_icon.exists():
            real = dir_icon.resolve()
            if real.is_relative_to(root.resolve()) and real.is_file() and real.stat().st_size < 2_000_000:
                ICONS.mkdir(parents=True, exist_ok=True)
                icon = str(ICONS / f"actos-{slug(name)}.png")
                shutil.copyfile(real, icon)
        electron = (root / "chrome-sandbox").exists()
    command = env_prefix + [str(target)] + (["--no-sandbox"] if electron and userns_restricted() else [])
    return {"how": f"as an AppImage in {APPS}", "command": command, "icon": icon, "name": name}


def install_snap(p):
    r = run(["snap", "install", "--dangerous", str(p.resolve())], timeout=1800, sudo=True)
    if r.returncode != 0:
        raise RuntimeError(f"installing {p.name} didn't work: {tail(r)}")
    snap = (r.stdout or "").split()[0] if (r.stdout or "").split() else display_name(p).lower()
    return {"how": f"as the snap {snap}", "start": ["snap", "run", snap], "name": display_name(p), "open_as": snap}


def install_flatpak(p):
    if not shutil.which("flatpak"):
        r = apt_install("flatpak")
        if r.returncode != 0:
            raise RuntimeError(f"Flatpak isn't installed and installing it didn't work: {tail(r)}")
    subprocess.run(["flatpak", "remote-add", "--user", "--if-not-exists", "flathub",
                    "https://dl.flathub.org/repo/flathub.flatpakrepo"], capture_output=True, timeout=120)
    how = ["--from"] if p.name.lower().endswith(".flatpakref") else ["--bundle"]

    def apps():
        out = subprocess.run(["flatpak", "list", "--app", "--user", "--columns=application"], capture_output=True,
                             text=True, timeout=60).stdout
        return set(out.split())
    before = apps()
    r = run_long(["flatpak", "install", "-y", "--user", "--noninteractive", *how, str(p)])
    if r.returncode != 0:
        raise RuntimeError(f"installing {p.name} didn't work: {tail(r)}")
    new = sorted(apps() - before)
    return {"how": "as a Flatpak" + (f" ({new[0]})" if new else ""), "start": ["flatpak", "run", new[0]] if new else None,
            "name": display_name(p), "open_as": new[0] if new else None}


def check_unpacked(root):
    """4.2: nothing unpacked may sit outside root or be a link that leads outside it."""
    root = Path(root).resolve()
    for folder, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            path = Path(folder) / name
            real = Path(os.path.realpath(path))
            if not (real == root or root in real.parents):
                raise RuntimeError(f"the archive holds {name}, which points outside its folder, so I did not unpack it")


def unpack_into(p, dest):
    """Unpacks an archive into dest. Paths that would land outside dest are refused or kept inside."""
    free = shutil.disk_usage(APPS).free
    n = p.name.lower()
    if n.endswith(".zip"):
        with zipfile.ZipFile(p) as z:
            if sum(i.file_size for i in z.infolist()) > free - 500_000_000:
                raise RuntimeError(f"unpacking {p.name} needs more free disk space")
            z.extractall(dest)
            for info in z.infolist():        # zip keeps "this is a program" marks separately
                mode = (info.external_attr >> 16) & 0o777
                target = (dest / info.filename).resolve()
                if mode & 0o111 and target.is_relative_to(dest.resolve()) and target.is_file() and not target.is_symlink():
                    target.chmod(mode | 0o600)
    elif n.endswith(".7z"):
        if not shutil.which("7z"):
            apt_install("p7zip-full")
        # 4.2: unpacked into a scratch folder first and checked, then moved (7z does not refuse paths or links
        # that point outside)
        scratch = Path(tempfile.mkdtemp(prefix=".unpack-", dir=str(Path(dest).parent)))
        try:
            r = subprocess.run(["7z", "x", "-y", f"-o{scratch}", str(p)], capture_output=True, text=True, timeout=1800)
            if r.returncode != 0:
                raise RuntimeError(f"unpacking {p.name} didn't work: {tail(r)}")
            check_unpacked(scratch)
            shutil.copytree(scratch, dest, symlinks=True, dirs_exist_ok=True)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
    else:
        with tarfile.open(p) as t:
            if sum(m.size for m in t.getmembers()) > free - 500_000_000:
                raise RuntimeError(f"unpacking {p.name} needs more free disk space")
            try:
                t.extractall(dest, filter="data")   # refuses paths that would land outside dest
            except TypeError:                        # Python before 3.12: check every path ourselves
                base = dest.resolve()
                for m in t.getmembers():
                    target = (dest / m.name).resolve()
                    if not target.is_relative_to(base) or m.issym() or m.islnk() or m.isdev():
                        raise RuntimeError(f"{p.name} contains an unsafe path ({m.name}), so it wasn't unpacked")
                t.extractall(dest)


def extract(p, name):
    """Unpacks an archive into ~/Applications/<name> safely (nothing can land outside that folder)."""
    APPS.mkdir(parents=True, exist_ok=True)
    dest = unique_path(APPS / slug(name))
    dest.mkdir(parents=True)
    try:
        unpack_into(p, dest)
    except Exception as e:
        shutil.rmtree(dest, ignore_errors=True)   # nothing half-unpacked stays behind
        raise RuntimeError(f"unpacking {p.name} didn't work: {e}") from None
    root = dest
    for _ in range(3):   # most archives hold one folder (beside a README or __MACOSX): the program is in there
        folders = [c for c in root.iterdir() if c.is_dir() and not c.name.startswith((".", "__MACOSX"))]
        if looks_installable(root) or len(folders) != 1:
            break
        root = folders[0]
    return root


def python_entry(root, name):
    for candidate in ("main.py", "app.py", f"{slug(name).replace('-', '_')}.py", "run.py", "start.py", "gui.py",
                      "__main__.py", "streamlit_app.py"):
        if (root / candidate).is_file():
            return root / candidate
    mains = [p for p in root.glob("*.py") if "__main__" in p.read_text(errors="replace")]
    if len(mains) == 1:
        return mains[0]
    pys = list(root.glob("*.py"))
    return pys[0] if len(pys) == 1 else None


def read(p):
    try:
        return p.read_text(errors="replace")
    except OSError:
        return ""


def declares_scripts(root):
    """The project names its own start command (pyproject [project.scripts] or setup.py entry points)."""
    return bool(re.search(r"\[project\.(gui-)?scripts\]|\[tool\.poetry\.scripts\]", read(root / "pyproject.toml"))
                or "entry_points" in read(root / "setup.py"))


def install_python(root, name):
    venv = root / ".venv"
    r = subprocess.run(["python3", "-m", "venv", str(venv)], capture_output=True, text=True, timeout=600)
    if r.returncode != 0:   # Ubuntu leaves out the part that makes these environments
        apt_install("python3-venv", "python3-pip")
        shutil.rmtree(venv, ignore_errors=True)
        r = subprocess.run(["python3", "-m", "venv", str(venv)], capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            raise RuntimeError(f"making a Python environment didn't work: {tail(r)}")
    pip = [str(venv / "bin" / "python"), "-m", "pip", "install", "--disable-pip-version-check"]
    before = {p.name for p in (venv / "bin").iterdir()}
    steps = []
    if (root / "requirements.txt").is_file():
        steps.append(pip + ["-r", str(root / "requirements.txt")])
    if (root / "pyproject.toml").is_file() or (root / "setup.py").is_file():
        steps.append(pip + [str(root)])
    for cmd in steps:
        r = run_long(cmd, cwd=root)
        if r.returncode != 0:
            missing = re.search(r"(Python\.h|pkg-config|gcc|cc1|portaudio\.h|libpq|mysql_config|ffi\.h)", (r.stdout or "") + (r.stderr or ""))
            if missing:   # a part needs building: get the usual build tools once and try again
                apt_install("build-essential", "python3-dev", "pkg-config", "libffi-dev", "portaudio19-dev")
                r = run_long(cmd, cwd=root)
            if r.returncode != 0:
                raise RuntimeError(f"installing its Python packages didn't work: {tail(r)}")
    new_scripts = sorted(p for p in (venv / "bin").iterdir() if p.name not in before and not
                         re.match(r"(python|pip|activate|wheel|easy_install|normalizer|f2py|markdown|pygmentize|"
                                  r"httpx|uvicorn|fastapi|flask|dotenv|jsonschema|tqdm|watchmedo|streamlit|gradio)", p.name))
    entry = python_entry(root, name)
    source = entry.read_text(errors="replace") if entry else ""
    reqs = (root / "requirements.txt").read_text(errors="replace").lower() if (root / "requirements.txt").is_file() else ""
    port = next((port for lib, port in WEB_PORTS if re.search(rf"^\s*(import|from)\s+{lib}\b", source, re.M)), None)
    if entry is not None and ("import streamlit" in source or ("streamlit" in reqs and "st." in source)):
        script = f'cd "{root}" && exec "{venv}/bin/streamlit" run "{entry.name}" --server.headless false "$@"'
        terminal = False
    elif entry is not None and port:
        # a web app: start it, then open it in the browser
        script = (f'cd "{root}"\n"{venv}/bin/python" "{entry.name}" "$@" &\nAPP=$!\n'
                  f'for i in $(seq 1 30); do sleep 1; curl -s -o /dev/null http://127.0.0.1:{port} && break; done\n'
                  f'xdg-open http://127.0.0.1:{port}\nwait $APP')
        terminal = False
    elif new_scripts and (entry is None or declares_scripts(root)):
        script = f'exec "{new_scripts[0]}" "$@"'
        terminal = not (GUI_IMPORTS.search(source) or "gui-scripts" in read(root / "pyproject.toml")
                        or "gui_scripts" in read(root / "setup.py"))
    elif entry is not None:
        script = f'cd "{root}" && exec "{venv}/bin/python" "{entry.name}" "$@"'
        terminal = not GUI_IMPORTS.search(source)
    else:
        raise RuntimeError(f"its Python packages are installed in {venv}, but I couldn't tell which file starts it "
                           f"(files: {', '.join(sorted(p.name for p in root.iterdir())[:15])})")
    launcher = write_launcher(name, script)
    return {"how": f"as a Python program in {root}", "command": [str(launcher)], "terminal": terminal,
            "icon": find_icon(root, name), "name": name, "web": port}


def install_node(root, name):
    if not shutil.which("npm"):
        r = apt_install("nodejs", "npm")
        if r.returncode != 0:
            raise RuntimeError(f"Node.js isn't installed and installing it didn't work: {tail(r)}")
    package = json.loads((root / "package.json").read_text(errors="replace"))
    scripts = package.get("scripts", {})
    deps = {**package.get("dependencies", {}), **package.get("devDependencies", {})}
    cmd = ["npm", "ci"] if (root / "package-lock.json").is_file() else ["npm", "install"]
    r = run_long(cmd + ["--no-audit", "--no-fund"], cwd=root)
    if r.returncode != 0 and cmd[1] == "ci":
        r = run_long(["npm", "install", "--no-audit", "--no-fund"], cwd=root)
    if r.returncode != 0:
        raise RuntimeError(f"installing its Node packages didn't work: {tail(r)}")
    sandbox = "ELECTRON_DISABLE_SANDBOX=1 " if "electron" in deps and userns_restricted() else ""
    if "electron" in deps and "start" in scripts:
        script, terminal, port = f'cd "{root}" && {sandbox}exec npm start -- "$@"', False, None
    else:
        port = 5173 if "vite" in deps else 3000 if ({"next", "react-scripts"} & set(deps)) else None
        run_script = "dev" if "dev" in scripts and port else "start" if "start" in scripts else "dev" if "dev" in scripts else None
        if run_script is None:
            raise RuntimeError(f"its Node packages are installed in {root}, but package.json has no start or dev script")
        if port:
            script = (f'cd "{root}"\nnpm run {run_script} &\nAPP=$!\n'
                      f'for i in $(seq 1 40); do sleep 1; curl -s -o /dev/null http://localhost:{port} && break; done\n'
                      f'xdg-open http://localhost:{port}\nwait $APP')
            terminal = False
        else:
            script, terminal = f'cd "{root}" && exec npm run {run_script} -- "$@"', True
    launcher = write_launcher(name, script)
    return {"how": f"as a Node program in {root}", "command": [str(launcher)], "terminal": terminal,
            "icon": find_icon(root, name), "name": name, "web": port}


def run_script(path, cwd):
    """A program's own install script, run without a keyboard (admin steps use Ubuntu's password dialog)."""
    command, env = prepare_command(f'bash "{path.name}"')
    r = run_long(command, cwd=cwd, env=env, shell=True)      # 4.0: no one-hour cut-off
    out = r.stdout
    if r.returncode != 0:
        raise RuntimeError(f"its install script ({path.name}) stopped with an error: "
                           + " | ".join(l for l in out.strip().splitlines()[-6:] if l.strip())[-600:])
    return out


def install_folder(root, name):
    names = {c.name.lower(): c for c in root.iterdir()}
    for script in ("install.sh", "setup.sh", "install"):
        if script in names and names[script].is_file():
            run_script(names[script], root)
            return {"how": f"with its own install script ({names[script].name})", "name": name, "start": None,
                    "after_script": True}
    if names.keys() & {"pyproject.toml", "setup.py", "requirements.txt"} or python_entry(root, name):
        return install_python(root, name)
    if "package.json" in names:
        return install_node(root, name)
    inner = sorted((c for c in root.iterdir() if c.is_file() and kind_of(c) in ("deb", "appimage", "snap", "flatpak")),
                   key=lambda c: PRIORITY.get(kind_of(c), 9))
    if inner:
        return install_path(inner[0], name)
    binaries = [c for folder in (root, root / "bin") if folder.is_dir() for c in folder.iterdir()
                if c.is_file() and os.access(c, os.X_OK) and is_elf(c)]
    if binaries:
        best = max(binaries, key=lambda c: similarity(query_of(name), c.name))
        return {"how": f"as a program in {root}", "command": [str(best)], "icon": find_icon(root, name), "name": name}
    if "index.html" in names:
        return {"how": f"as a web page app in {root}", "command": ["xdg-open", str(names["index.html"])],
                "icon": find_icon(root, name), "name": name}
    raise RuntimeError(f"I unpacked it to {root}, but couldn't tell how to install it. It has: "
                       + ", ".join(sorted(names)[:20]) + ". If it has instructions (a README), tell me what they say "
                       "or let me read them")


def install_path(p, name=None):
    name = name or display_name(p)
    kind = kind_of(p)
    if kind == "deb":
        return install_deb(p)
    if kind == "appimage":
        return install_appimage(p, name)
    if kind == "snap":
        return install_snap(p)
    if kind == "flatpak":
        return install_flatpak(p)
    if kind == "archive":
        return install_folder(extract(p, name), name)
    if kind == "folder":
        return install_folder(p, name)
    if kind == "wheel":
        root = APPS / slug(name)
        root.mkdir(parents=True, exist_ok=True)
        shutil.copy(p, root / p.name)
        (root / "requirements.txt").write_text(f"./{p.name}\n")
        return install_python(root, name)
    if kind == "python":
        root = p.parent if p.parent.resolve() != downloads_dir().resolve() else APPS / slug(name)
        if root != p.parent:
            root.mkdir(parents=True, exist_ok=True)
            shutil.copy(p, root / p.name)
        return install_python(root, name)
    if kind == "script":
        p.chmod(p.stat().st_mode | 0o100)
        run_script(p, p.parent)
        return {"how": f"with its installer ({p.name})", "name": name, "start": None, "after_script": True}
    if kind == "binary":
        return {"how": f"as the program {p}", "command": [str(p)], "name": name}
    raise RuntimeError(f"I don't know how to install a file like {p.name}")


# ------------------------------------------------------------------ the tool
def already_installed(name):
    entry = MENU / f"actos-{slug(name)}.desktop"
    return entry if entry.exists() else None


def finish(result, open_after):
    """App list entry, then one start to check it works (with the usual fix for Electron apps on new Ubuntu)."""
    name = result["name"]
    command, start = result.get("command"), result.get("start")
    if command:
        write_menu_entry(name, command, result.get("icon"), result.get("terminal", False))
        if not result.get("terminal"):
            start = command
    lines = [f"Installed {name} {result['how']}."]
    if command:
        lines.append(f"It's in the app list; say “open {name}” to start it.")
    elif result.get("open_as"):
        lines.append(f"Say “open {result['open_as']}” to start it.")
    if open_after and start:
        problem = start_check(start)
        if problem and SANDBOX_ERROR.search(problem) and command and "--no-sandbox" not in command:
            command = command + ["--no-sandbox"]
            write_menu_entry(name, command, result.get("icon"), result.get("terminal", False))
            problem = start_check(command)
        if problem:
            lines.append(f"But it didn't start: {problem}. Fix the cause (often a missing system library: install it "
                         "with run_command and sudo apt install), then open it again.")
            return " ".join(lines)
        lines.append("I started it once: it opens fine." + (f" It runs at http://127.0.0.1:{result['web']}." if result.get("web") else ""))
    return " ".join(lines)


@tool("install_software", "Install a program and set it up to open from the app list: from a file (.deb, .AppImage, "
      ".snap, .flatpak, .zip, .tar.gz), a folder (a Python or Node project, an install script), a download link, or "
      "just its name, like Falcon Studio or VLC (it looks in Downloads, Desktop, Documents and Applications first, "
      "then Ubuntu's app sources). Starts it once to check it works. Asks first.",
      {"what": S("a file or folder path, a download link, or the program's name"),
       "open_after": B("start it once after installing to check it works (default true)")}, ["what"])
def t_install_software(what, open_after=True):
    what = what.strip().strip('"').strip("'")
    source = None
    if re.match(r"^https?://", what):
        if not confirm(f"Download and install the program from {what}?"):
            return "The user did not approve installing it."
        try:
            source = fetch(what)
        except Stopped:
            return "Stopped. What was downloaded is kept in Downloads."
    else:
        candidate = Path(os.path.expanduser(what))
        if not candidate.is_absolute():
            candidate = downloads_dir() / what
        if candidate.exists():
            source = candidate
        else:
            found = find_local(what)
            if found:
                source = found[0]
                if source.resolve().is_relative_to(APPS.resolve()) and already_installed(display_name(source)):
                    return (f"{display_name(source)} is already installed (in {source}). Say “open "
                            f"{display_name(source)}” to start it.")
            else:
                if not re.fullmatch(r"[\w .+-]{2,60}", what):
                    raise RuntimeError(f"I couldn't find {what}")
                if not confirm(f"Install {what} from Ubuntu's app sources?"):
                    return "The user did not approve installing it."
                try:
                    return install_by_name(what)
                except RuntimeError as e:
                    raise RuntimeError(f"I couldn't find {what}: there's no file or folder with that name in Downloads, "
                                       f"Desktop, Documents or Applications, and Ubuntu's app sources don't have it "
                                       f"({e}). Ask the user where it is: a file, a folder or a download link") from None
        if not confirm(f"Install {display_name(source)} from {source}?"):
            return "The user did not approve installing it."
    log("TASK", f"Installing {source}")
    return install_in_background(source, open_after)


def install_in_background(source, open_after=True):
    """4.0: install; if it takes longer than GRACE seconds, carry on in the background and say when it's done."""
    name = display_name(source)
    if name in RUNNING:
        return f"{name} is already being installed. I'll say when it's done."
    cancel, lock = threading.Event(), threading.Lock()
    state = {"done": False, "background": False, "reply": None, "error": None, "last": "", "said": time.time()}
    outer, notify = CTX.stop, CTX.notify

    def report(line):
        state["last"] = line.strip()[:200]
        if state["background"] and notify and time.time() - state["said"] >= PROGRESS_EVERY:
            state["said"] = time.time()
            log("TOOL", f"Still installing {name}: {state['last']}")
            notify(f"Still installing {name}. Last step: {state['last']}")

    def work():
        _here.cancel, _here.outer, _here.report = cancel, outer, report
        try:
            result = install_path(source, name)
            reply = finish(result, open_after) if not result.get("after_script") else (
                f"Installed {result['name']} {result['how']}. Its own installer decides where it goes; say "
                f"“open {result['name']}” to start it.")
        except Stopped:
            reply = f"Stopped the installation of {name}."
        except Exception as e:  # noqa: BLE001  (told to the user, in the conversation or as a message)
            reply, state["error"] = None, e
        finally:
            RUNNING.pop(name, None)
        with lock:
            state["done"], state["reply"] = True, reply
            background = state["background"]
        if background:
            text = reply or f"Installing {name} didn't work: {state['error']}"
            log("TOOL", text)
            if notify:
                notify(text)

    RUNNING[name] = cancel
    worker = threading.Thread(target=work, daemon=True, name=f"install {name}")
    worker.start()
    worker.join(GRACE)
    with lock:
        if not state["done"]:
            state["background"] = True
    if state["background"]:
        return (f"{name} is still installing. It continues in the background, so you can go on using ActOS; "
                f"I'll say when it's done. Say “stop the installation” to end it.")
    if state["error"] is not None:
        raise state["error"]
    return state["reply"]


@tool("stop_install", "Stop an installation that runs in the background (install_software). Without a name, stops all.",
      {"name": S("the program's name (optional)")}, [])
def t_stop_install(name=""):
    if not RUNNING:
        return "No installation is running."
    query = query_of(name) if name else ""
    hits = [n for n in RUNNING if not query or similarity(query, n) >= 0.6] or list(RUNNING)
    for n in hits:
        RUNNING[n].set()
    return f"Stopping the installation of {', '.join(hits)}."


# ------------------------------------------------------------------ how the brain learns to use them
engine_tools.GUARDED.update({"install_software"})
engine_tools.TOOL_GROUPS.append((re.compile(r"\b(stop|cancel|abort)\b.*\binstall", re.I), ["stop_install"]))
engine_tools.TOOL_GROUPS.append((re.compile(r"\b(install|installier|download|herunterlad|setup|set up|deb|appimage|"
                                            r"snap|flatpak|hari ?terr?a|studio|program|software|app)\b", re.I),
                                 ["install_software", "download_file", "run_command", "open_app"]))
engine_brain.EXTRA_ACT_RULES += [
    "To install a program (a file in Downloads, a download link, or just a name like Falcon Studio), use "
    "install_software: it finds the file, installs it whatever its type, and checks that it starts. If it reports an "
    "error, fix the cause (install the missing package with run_command, find the right file) and try again. A long "
    "install continues in the background and reports when done: don't start it again, and don't wait for it. To end "
    "it, use stop_install.",
    "To download from a link, use download_file. On a website where you must click a download button or sign in, "
    "use browser_open and browser_click: the file lands in Downloads and the result says where.",
    "To do something on a website for the user (search, sign in, fill a form, download), use browser_open and the "
    "other browser_ tools; open_website only shows a page.",
]
engine_brain.EXTRA_ROUTER_EXAMPLES += [
    '"install Falcon Studio" -> {"mode":"act"}',
    '"download VLC and install it" -> {"mode":"act"}',
    '"stop the installation" -> {"mode":"act"}',
]
