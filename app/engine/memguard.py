"""4.2: the memory guard.

On 8 Dec 2026 the laptop froze with about 3 GB free: a 4B brain (2.5 GB of weights) had grown to 9 GB in
Ollama's runner, and a large brain stays loaded for hours. Three things protect the laptop:

  ensure_room     before the large brain is used: enough free memory? If unloading idle brains would make
                  it fit, they are unloaded; if not, nothing is unloaded and the task uses the fast brain
  MemoryWatchdog  every minute: low free memory unloads idle brains; a runner far above its model's size is
                  unloaded so it reloads fresh (runs in its own thread, never holds up the main loop)
  busy            marks a brain that is working on a task, so it is never unloaded under a running task

Everything reads the system through small functions (meminfo, Ollama, running programs) that tests replace.
"""
import contextlib
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

from .config import CFG, gpu_memory_mb, quiet_night
from .ui import log

MEMINFO = "/proc/meminfo"
_busy = {}
_busy_lock = threading.Lock()
SETTLE_SECONDS = 2.0     # an unloaded brain gives its memory back a moment later
RECENT_SECONDS = 120     # a brain used in the last two minutes is not idle
sleep = time.sleep


def same_model(a, b):
    def norm(x):
        return x if ":" in x else x + ":latest"
    return norm(a or "") == norm(b or "")


@contextlib.contextmanager
def busy(model):
    with _busy_lock:
        _busy[model] = _busy.get(model, 0) + 1
    try:
        yield
    finally:
        with _busy_lock:
            _busy[model] = _busy.get(model, 1) - 1
            if _busy[model] <= 0:
                _busy.pop(model, None)


def is_busy(model):
    with _busy_lock:
        return any(n > 0 and same_model(k, model) for k, n in _busy.items())


# ------------------------------------------------------------------ reading the system
def available_mb(path=None):
    """MemAvailable in MB, or None when it can't be read."""
    try:
        for line in open(path or MEMINFO):
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def _seconds_left(expires_at):
    """Seconds until Ollama drops the brain, from its expires_at text; None if unknown."""
    try:
        text = re.sub(r"(\.\d{6})\d*", r"\1", str(expires_at)).replace("Z", "+00:00")
        when = datetime.fromisoformat(text)
        now = datetime.now(when.tzinfo) if when.tzinfo else datetime.now()
        return (when - now).total_seconds()
    except (ValueError, TypeError):
        return None


def _keep_seconds(model):
    text = CFG["keep_alive_large"] if model_is_large(model) else CFG["keep_alive"]
    m = re.fullmatch(r"(\d+)([smh])", str(text))
    return int(m.group(1)) * {"s": 1, "m": 60, "h": 3600}[m.group(2)] if m else None


def model_is_large(model):
    from .config import is_big
    return is_big(model)


def loaded_models():
    """Brains Ollama holds in memory right now: [{"name", "size_mb", "vram_mb", "recent"}]."""
    try:
        r = requests.get(CFG["ollama_url"] + "/api/ps", timeout=3)
        out = []
        for m in r.json().get("models", []):
            name = m.get("name") or m.get("model", "")
            left, keep = _seconds_left(m.get("expires_at")), _keep_seconds(name)
            out.append({"name": name, "size_mb": int(m.get("size", 0)) // (1024 * 1024),
                        "vram_mb": int(m.get("size_vram", 0)) // (1024 * 1024),
                        "recent": left is not None and keep is not None and left > keep - RECENT_SECONDS})
        return out
    except Exception:
        return []


def weights_mb(model):
    """Size of the downloaded model in MB (from Ollama), 0 when unknown."""
    try:
        r = requests.get(CFG["ollama_url"] + "/api/tags", timeout=3)
        for m in r.json().get("models", []):
            if same_model(m.get("name", ""), model):
                return int(m.get("size", 0)) // (1024 * 1024)
    except Exception:
        pass
    return 0


def unload(model):
    """Asks Ollama to drop one brain from memory now."""
    try:
        r = requests.post(CFG["ollama_url"] + "/api/generate", json={"model": model, "keep_alive": 0}, timeout=10)
        if not r.ok:
            log("MEMORY", f"Could not unload {model}: Ollama answered {getattr(r, 'status_code', '?')}")
        return bool(r.ok)
    except Exception as e:
        log("MEMORY", f"Could not unload {model}: {e}")
        return False


def idle_models(loaded, keep=(), respect_recent=False):
    """The loaded brains that may be unloaded: not working, not kept, not the memory model."""
    keep = [k for k in list(keep) + [CFG["embed_model"]] if k]
    return [m for m in loaded if not is_busy(m["name"]) and not any(same_model(m["name"], k) for k in keep)
            and not (respect_recent and m.get("recent"))]


def unload_idle(keep=(), respect_recent=False, loaded=None):
    """Unloads every idle brain. Returns the names that were unloaded."""
    done = []
    for m in idle_models(loaded if loaded is not None else loaded_models(), keep, respect_recent):
        if unload(m["name"]):
            done.append(m["name"])
            log("MEMORY", f"Unloaded idle brain {m['name']}")
    return done


def runner_rss_mb():
    """Resident memory (MB) of each Ollama model runner process."""
    out = []
    try:
        pids = [p for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        return out
    for pid in pids:
        try:
            parts = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
            exe = os.path.basename(parts[0].decode(errors="replace"))
            args = b" ".join(parts[1:]).decode(errors="replace")
            if not (exe == "llama-server" or (exe == "ollama" and "runner" in args)):
                continue
            for line in Path(f"/proc/{pid}/status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    out.append(int(line.split()[1]) // 1024)
        except (OSError, ValueError, IndexError):
            continue
    return out


def graphics_mb():
    """Graphics memory that takes a share of a brain, so that share is not needed in RAM."""
    return CFG["gpu_mb"] or gpu_memory_mb()


def need_mb(model):
    """RAM a brain needs: its size plus room for the working memory, minus the part that sits on the graphics
    card (ACT_LARGE_NEED_MB sets it directly, ACT_GPU_MB tells the card's size)."""
    if CFG["large_need_mb"]:
        return CFG["large_need_mb"]
    size = weights_mb(model)
    if not size:
        return 6000
    total = int(size * 1.15) + 1024
    gpu = max(0, graphics_mb() - 500)    # the card keeps some for the screen
    return max(1500, total - min(gpu, total))


# ------------------------------------------------------------------ before the large brain
def ensure_room(model):
    """True when the brain can be used: already loaded, or enough free memory. Idle brains are unloaded only
    if that makes it fit; otherwise nothing is touched."""
    if not CFG["mem_guard"]:
        return True
    loaded = loaded_models()
    if any(same_model(m["name"], model) for m in loaded):
        return True
    free = available_mb()
    if free is None:
        return True
    need = need_mb(model)
    if free >= need:
        return True
    idle = idle_models(loaded, keep=(model,))
    would = sum(max(0, m["size_mb"] - m.get("vram_mb", 0)) for m in idle)
    log("MEMORY", f"{model}: free {free} MB, needs {need} MB, idle brains could free {would} MB")
    if free + would < need:
        return False
    unload_idle(keep=(model,), loaded=loaded)
    sleep(SETTLE_SECONDS)
    free = available_mb()
    ok = free is None or free >= need
    log("MEMORY", f"After unloading: {free} MB free, {'enough' if ok else 'not enough'} for {model}")
    return ok


# ------------------------------------------------------------------ the watchdog
def bloated(models, rss, ratio=None):
    """Brains whose runner uses far more memory than Ollama says the loaded brain takes (its size including
    working memory). One brain and one runner pair up directly; with several, runners and brains are matched
    by size; if that can't be told, nothing is unloaded."""
    ratio = ratio or CFG["mem_rss_ratio"]
    if not models or not rss:
        return []
    sized = [(m["name"], m["size_mb"]) for m in models]
    if len(rss) == len(sized):
        pairs = zip(sorted(rss, reverse=True), sorted(sized, key=lambda x: -x[1]))
        return [name for r, (name, w) in pairs if w and r > ratio * w]
    if len(sized) == 1:   # one brain, several runners (one may be left over): the biggest decides
        name, w = sized[0]
        return [name] if w and max(rss) > ratio * w else []
    return []   # can't tell which runner belongs to which brain: touch nothing


class MemoryWatchdog:
    """tick_async() is called often (from ActOS's loop); the check itself runs in its own thread at most every
    ACT_MEM_CHECK_SECONDS, one at a time."""

    def __init__(self, notify=None, clock=time.monotonic, now=datetime.now):
        self.notify = notify
        self.clock = clock
        self.now = now
        self.last_check = None
        self.last_notice = None
        self._running = False
        self._lock = threading.Lock()

    def due(self):
        return self.last_check is None or self.clock() - self.last_check >= CFG["mem_check_seconds"]

    def tick_async(self):
        if not CFG["mem_guard"]:
            return False
        with self._lock:
            if self._running or not self.due():
                return False
            self._running = True
        threading.Thread(target=self._background, daemon=True).start()
        return True

    def _background(self):
        try:
            self.tick(force=True)
        except Exception as e:
            log("ERROR", f"memory guard: {e}")
        finally:
            self._running = False

    def tick(self, force=False):
        if not CFG["mem_guard"]:
            return []
        if not force and not self.due():
            return []
        self.last_check = self.clock()
        actions = []
        free = available_mb()
        loaded = loaded_models()
        if free is not None and free < CFG["mem_min_mb"]:
            log("MEMORY", f"Only {free} MB free (limit {CFG['mem_min_mb']} MB): unloading idle brains")
            actions += [(n, f"only {free} MB were free") for n in unload_idle(respect_recent=True, loaded=loaded)]
        idle = {m["name"] for m in idle_models(loaded, respect_recent=True)}
        for name in bloated(loaded, runner_rss_mb()):
            if name not in idle or any(a[0] == name for a in actions):
                continue
            log("MEMORY", f"{name} uses far more memory than its size: unloading it so it starts fresh")
            if unload(name):
                actions.append((name, "it had grown far beyond its size"))
        if actions:
            self.say(actions)
        return actions

    def say(self, actions):
        """At most one message per hour, and none during the quiet night."""
        t = self.clock()
        if self.notify is None or quiet_night(self.now()):
            return False
        if self.last_notice is not None and t - self.last_notice < 3600:
            return False
        self.last_notice = t
        names = ", ".join(sorted({a[0].split("/")[-1] for a in actions}))
        self.notify(f"Memory was getting tight ({actions[0][1]}), so I unloaded {names}. "
                    "It loads again when I need it.")
        return True
