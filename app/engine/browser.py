"""ActOS's own browser (version 28): a visible Chromium window that ActOS can drive.

It opens pages, reads them, clicks links and buttons by their text, types into fields by their label,
and presses keys. Sign-ins are kept in ~/.actos/browser, so you log in once and ActOS stays logged in.
Everything runs on one dedicated thread, because Playwright's browser can only be used from one thread.
"""
import os
import queue
import re
import shutil
import threading
import time
from pathlib import Path

from .config import DATA, downloads_dir, env
from .ui import log

PROFILE = DATA / "browser"


class Browser:
    def __init__(self):
        self.jobs = queue.Queue()
        self.thread = None
        self.page = None
        self.ctx = None
        self.downloads = []      # 3.6: downloads seen, {id, at, name, path (Playwright's copy), final}
        self.next_id = 0
        self.lock = threading.Lock()
        self.checked_at = 0.0

    # ---------- the browser thread
    def _run(self):
        import os
        from pathlib import Path
        if Path("/opt/actos/browsers").is_dir():  # where the installer puts ActOS's Chromium
            os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", "/opt/actos/browsers")
        from playwright.sync_api import sync_playwright
        stage = staging_dir()
        for old in stage.iterdir():   # pieces left by a browser that didn't close properly
            try:
                old.unlink()
            except OSError:
                pass
        with sync_playwright() as pw:
            PROFILE.mkdir(parents=True, exist_ok=True)
            self.ctx = pw.chromium.launch_persistent_context(
                str(PROFILE), headless=env("BROWSER_HEADLESS", "0") == "1", viewport=None,
                args=["--start-maximized"], locale="de-DE" if env("LANGUAGE", "en") == "de" else "en-US",
                downloads_path=str(stage))
            self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
            for page in self.ctx.pages:
                page.on("download", lambda d: self._download_seen(d))
            self.ctx.on("page", lambda page: page.on("download", lambda d: self._download_seen(d)))
            while True:
                try:
                    fn, box, done = self.jobs.get(timeout=1.0)
                except queue.Empty:
                    self._idle()
                    continue
                if fn is None:
                    break
                try:
                    if self.page.is_closed():  # you closed the tab: open a fresh one
                        self.page = self.ctx.pages[-1] if self.ctx.pages else self.ctx.new_page()
                    box["result"] = fn(self.page)
                except Exception as e:
                    box["error"] = e
                done.set()
            self.move_finished()
            self.ctx.close()

    # ---------- downloads (3.6). The browser saves into a hidden folder inside Downloads under a code name;
    # each finished file is moved next to it under its real name (file (1).zip if that name is taken, so
    # nothing you already have is overwritten). Without this, Playwright deletes downloads when it closes.
    def _download_seen(self, download):
        try:
            name = download.suggested_filename
        except Exception:
            name = "download"
        try:
            path = Path(download._impl_obj._artifact.absolute_path)   # where Playwright saves it
        except Exception:
            path = None
        with self.lock:
            self.downloads.append({"id": self.next_id, "at": time.time(), "name": name, "path": path, "final": None})
            self.next_id += 1
        log("TOOL", f"Browser download: {name}")

    def move_finished(self):
        """Moves complete downloads into the Downloads folder. Only touches files, so any thread may call it."""
        stage, folder, now = staging_dir(), downloads_dir(), time.time()
        with self.lock:
            claimed = {d["path"].name for d in self.downloads if d["path"] is not None}
            for d in self.downloads:
                if d["final"] is not None:
                    continue
                if d["path"] is None:   # an older Playwright: the oldest file nobody has claimed is this one
                    free = sorted((p for p in stage.iterdir() if p.name.split(".")[0] not in claimed),
                                  key=lambda p: p.stat().st_mtime)
                    if not free:
                        continue
                    d["path"] = stage / free[0].name.split(".")[0]
                    claimed.add(d["path"].name)
                src = d["path"]
                if src.exists():   # finished: while loading it is called <code>.crdownload
                    target = unique_path(folder / safe_name(d["name"]))
                    try:
                        os.replace(src, target)
                    except OSError:
                        shutil.move(str(src), str(target))
                    d["final"] = target
                    remember_download(target)
                elif not src.with_name(src.name + ".crdownload").exists() and now - d["at"] > 60:
                    d["final"] = False   # cancelled or failed
            self.downloads = [d for d in self.downloads if d["final"] is None or now - d["at"] < 600]

    def _idle(self):
        """Every second while ActOS isn't using the browser: collect finished downloads."""
        if time.time() - self.checked_at < 1:
            return
        self.checked_at = time.time()
        try:
            busy = bool(self.downloads) or any(staging_dir().iterdir())
        except OSError:
            busy = False
        if not busy:
            return
        try:
            if self.page is not None and not self.page.is_closed():
                self.page.wait_for_timeout(20)   # lets Playwright deliver its news (a new download)
        except Exception:
            pass
        try:
            self.move_finished()
        except Exception as e:
            log("ERROR", f"browser downloads: {e}")

    def call(self, fn, timeout=60):
        if self.thread is None or not self.thread.is_alive():
            self.thread = threading.Thread(target=self._run, daemon=True, name="actos-browser")
            self.thread.start()
        box, done = {}, threading.Event()
        self.jobs.put((fn, box, done))
        if not done.wait(timeout):
            raise TimeoutError("The browser didn't respond in time.")
        if "error" in box:
            raise box["error"]
        return box.get("result")

    # ---------- what the tools use
    def go(self, url):
        if not re.match(r"^[a-z]+://|^(about|data|file|chrome):", url):
            url = "https://" + url
        def fn(page):
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=45000)
            except Exception as e:
                if "Download is starting" in str(e):   # the address is a file: it downloads instead of opening
                    return f"Downloading from {url}."
                raise
            page.bring_to_front()
            return f"Opened {page.title() or url} ({page.url})."
        return self.with_downloads(lambda: self.call(fn))

    def with_downloads(self, action, wait_start=0.6, stop=None):
        """Runs a browser action; if it starts a download, waits until the file is complete (the browser stays free
        meanwhile) and says where it is, so the next step can open or install it."""
        if stop is None:
            from .tools import CTX
            stop = CTX.stop
        stage = staging_dir()
        before = {p.name.split(".")[0] for p in stage.iterdir()}
        first = self.next_id
        result = action()
        end = time.time() + (8 if "Downloading from" in result else wait_start)
        while True:   # did it start a download? (a new file in the hidden folder, or the browser's announcement)
            if any(p.name.split(".")[0] not in before for p in stage.iterdir()) or self.next_id > first:
                break
            if time.time() > end:
                return result
            time.sleep(0.15)
        deadline = time.time() + 3 * 3600
        while time.time() < deadline:
            if stop is not None and stop.is_set():
                return result + " A download is still running; it continues in the background."
            try:
                self.call(lambda page: page.wait_for_timeout(30), timeout=15)   # lets the browser report it
            except Exception:
                pass
            self.move_finished()
            mine = [d for d in list(self.downloads) if d["id"] >= first]
            loading = any(p.name.endswith(".crdownload") for p in stage.iterdir())
            if mine and all(d["final"] is not None for d in mine) and not loading:
                done = [d["final"] for d in mine if d["final"]]
                if not done:
                    return result + " The download didn't complete (it was cancelled or failed)."
                return result + " Downloaded: " + ", ".join(f"{p} ({human_size(p)})" for p in done)
            time.sleep(0.5)
        return result + " A download started but didn't finish in time; it continues in the background."

    def read(self, limit=5000):
        def fn(page):
            text = page.inner_text("body", timeout=15000)
            text = re.sub(r"\n\s*\n+", "\n", text).strip()
            controls = page.evaluate("""() => {
              const out = [];
              for (const el of document.querySelectorAll('a,button,input,textarea,select,[role=button]')) {
                const r = el.getBoundingClientRect();
                if (!r.width || !r.height) continue;
                const label = (el.getAttribute('aria-label') || el.innerText || el.placeholder || el.name || el.value || '').trim();
                if (label) out.push(`${el.tagName.toLowerCase()}${el.type ? '/' + el.type : ''}: ${label.slice(0, 60)}`);
                if (out.length >= 40) break;
              }
              return out;
            }""")
            return (f"Page: {page.title()} ({page.url})\n\n{text[:limit]}\n\nThings to click or fill:\n" + "\n".join(controls))
        return self.call(fn)

    def click(self, text):
        def fn(page):
            for loc in (page.get_by_role("button", name=text), page.get_by_role("link", name=text),
                        page.get_by_text(text, exact=False), page.get_by_label(text)):
                try:
                    if loc.count():
                        loc.first.click(timeout=8000)
                        try:
                            page.wait_for_load_state("domcontentloaded", timeout=15000)
                        except Exception:
                            pass   # a click that starts a download doesn't load a page
                        return f"Clicked “{text}”. Now on: {page.title()}."
                except Exception:
                    continue
            raise RuntimeError(f"I couldn't find “{text}” on the page.")
        return self.with_downloads(lambda: self.call(fn))

    def type(self, field, text, submit=False):
        def fn(page):
            target = None
            for loc in (page.get_by_label(field), page.get_by_placeholder(field), page.get_by_role("textbox", name=field),
                        page.get_by_role("searchbox", name=field), page.get_by_role("combobox", name=field)):
                try:
                    if loc.count():
                        target = loc.first
                        break
                except Exception:
                    continue
            if target is None and field.lower() in ("search", "suche", ""):
                target = page.locator("input[type=search], input[name=q], textarea[name=q]").first
            if target is None:
                raise RuntimeError(f"I couldn't find the field “{field}”.")
            target.fill(text, timeout=8000)
            if submit:
                target.press("Enter")
                page.wait_for_load_state("domcontentloaded", timeout=15000)
            return f"Typed into “{field}”" + (" and pressed Enter." if submit else ".")
        return self.call(fn)

    def press(self, keys):
        def fn(page):
            page.keyboard.press(keys)
            return f"Pressed {keys}."
        return self.call(fn)

    def stop(self):
        if self.thread and self.thread.is_alive():
            self.jobs.put((None, {}, threading.Event()))


def safe_name(name):
    name = re.sub(r"[/\\\x00]", "_", str(name)).strip(" .") or "download"
    return name[:180]


def unique_path(path):
    """file.zip, then file (1).zip, file (2).zip ... like browsers name a second copy."""
    if not path.exists():
        return path
    stem, suffix = path.name, ""
    for ext in (".tar.gz", ".tar.xz", ".tar.bz2"):
        if stem.lower().endswith(ext):
            stem, suffix = stem[:-len(ext)], stem[-len(ext):]
            break
    else:
        stem, suffix = path.stem, path.suffix
    n = 1
    while (path.parent / f"{stem} ({n}){suffix}").exists():
        n += 1
    return path.parent / f"{stem} ({n}){suffix}"


def staging_dir():
    """The hidden folder inside Downloads where the browser saves while a download runs."""
    path = downloads_dir() / ".actos-incoming"
    path.mkdir(parents=True, exist_ok=True)
    return path


def human_size(p):
    try:
        n = p.stat().st_size
    except OSError:
        return "?"
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024


def remember_download(path):
    """A finished download goes into ActOS's working memory, so "install it" or "open it" knows the file."""
    log("TOOL", f"Download complete: {path}")
    try:
        from .tools import remember_result
        remember_result("download", {}, f"Downloaded {path} ({human_size(path)})")
    except Exception:
        pass


BROWSER = Browser()


def available():
    try:
        import playwright  # noqa: F401
        return True
    except ImportError:
        return False


def log_use(what):
    log("TOOL", f"Browser: {what}")
