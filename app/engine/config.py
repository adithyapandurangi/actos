"""Settings shared by every OS built on this engine (ActOS, later Art OS).

Each product reads its own variables: ActOS uses ACT_..., set in /etc/actos/actos.env.
"""
import os
import shutil
import subprocess
from pathlib import Path

PREFIX = os.environ.get("OS_ENV_PREFIX", "ACT")


def env(name, default):
    return os.environ.get(f"{PREFIX}_{name}", default)


_env = env
HOME = Path.home()
OS_NAME = env("NAME", "ActOS")
from .host import app_dir as _app_dir
OS_DIR = Path(env("DIR", str(_app_dir())))   # 5.7: %LOCALAPPDATA%\ActOS on Windows
MODELS = OS_DIR / "models"
DATA = Path(env("DATA", str(HOME / ".actos")))


LISTEN_AT_LEAST = 20.0   # D20: seconds of silence before ActOS stops listening after the wake phrase

CFG = {
    "input": _env("INPUT", "voice"),                      # voice or text
    "brain": _env("BRAIN", "local"),                      # local or claude
    "local_model": _env("LOCAL_MODEL", "qwen3:4b"),        # the fast brain, for quick commands
    "large_model": _env("LARGE_MODEL", ""),                 # the large brain, for tasks that need thinking (version 33)
    "brain_mix": _env("BRAIN_MIX", "auto"),                 # auto: fast for quick commands, large for the rest
    "embed_model": _env("EMBED_MODEL", "nomic-embed-text"),
    "ollama_url": _env("OLLAMA_URL", "http://127.0.0.1:11434"),
    "num_ctx": int(_env("NUM_CTX", "0")),                 # 0 = choose from graphics memory
    "plan_thinking": _env("PLAN_THINKING", "0") == "1",   # let the model reason before planning (slower)
    "talk": _env("TALK", "short"),                         # short: say only what was done; normal: explain more
    "show_details": _env("SHOW_DETAILS", "0") == "1",      # show the model's routing, plans and steps on screen
    "learn_skills": _env("LEARN_SKILLS", "1") == "1",
    "read_limit": int(_env("READ_LIMIT", "6000")),        # characters of a document given to the model
    "model": _env("MODEL", "claude-sonnet-5-5"),          # only for BRAIN=claude
    "language": _env("LANGUAGE", "en"),
    "wake_word": _env("WAKE_WORD", "hey_jarvis"),
    "wake_threshold": float(_env("WAKE_THRESHOLD", "0.5")),
    "wake_engine": _env("WAKE_ENGINE", "phrase"),      # phrase (say any name, e.g. "Hey ActOS") or openwakeword
    "wake_phrase": _env("WAKE_PHRASE", "hey nova"),     # 7.2: the owner's choice (was "okay nova")   # 3.9: "Hey ActOS" was rarely recognized (0 of 12 in tests)
    "wake_model": _env("WAKE_MODEL", "tiny.en"),       # small, fast speech recognizer used only for the wake phrase
    "whisper_size": _env("WHISPER", "small"),
    "tts": _env("TTS", "kokoro"),  # kokoro (natural, English) or piper
    "kokoro_voice": _env("KOKORO_VOICE", "af_heart"),
    "kokoro_speed": float(_env("KOKORO_SPEED", "1.0")),
    "kokoro_model": _env("KOKORO_MODEL", str(MODELS / "kokoro/kokoro-v1.0.int8.onnx")),
    "kokoro_voices": _env("KOKORO_VOICES", str(MODELS / "kokoro/voices-v1.0.bin")),
    "voice_en": _env("VOICE_EN", str(MODELS / "piper/en_US-lessac-medium.onnx")),
    "voice_de": _env("VOICE_DE", str(MODELS / "piper/de_DE-thorsten-medium.onnx")),
    "listen_mode": _env("LISTEN_MODE", "wake"),   # 3.9: "wake" (Hey ActOS) or "always" (only Sam's voice, no wake word)
    # 7.2, decision D20: after the wake phrase ActOS keeps listening until the owner is quiet for more than 20 s
    "follow_up_seconds": max(LISTEN_AT_LEAST, float(_env("FOLLOW_UP", "25"))),
    # 4.2 memory guard (the laptop froze with 3 GB free; a 4B brain had grown to 9 GB)
    # 5.8: how long a brain stays in memory after its last use. Short frees RAM sooner; the next answer then waits a
    # few seconds while the brain loads again.
    "keep_alive": _env("KEEP_ALIVE", "30m"),
    "keep_alive_large": _env("KEEP_ALIVE_LARGE", "10m"),   # how long the large brain stays loaded after its last use
    "mem_guard": _env("MEM_GUARD", "1") != "0",            # 0 switches the memory guard off
    "mem_min_mb": int(_env("MEM_MIN_MB", "1500")),         # below this much free memory, idle brains are unloaded
    "mem_rss_ratio": float(_env("MEM_RSS_RATIO", "2.5")),  # a brain using more than this times its size is reloaded fresh
    "mem_check_seconds": int(_env("MEM_CHECK_SECONDS", "60")),
    "gpu_mb": int(_env("GPU_MB", "0")),                    # graphics memory that holds part of a brain; 0 = ask nvidia-smi
    "large_need_mb": int(_env("LARGE_NEED_MB", "0")),      # memory the large brain needs; 0 = its size plus a margin
    "workspace": Path(_env("WORKSPACE", str(HOME / "Documents"))),
}

try:   # 4.2: ActOS's data folder is private to you
    DATA.mkdir(parents=True, exist_ok=True)
    DATA.chmod(0o700)
except OSError:
    pass
for folder in (CFG["workspace"], DATA, DATA / "learning", DATA / "skills", DATA / "undo", DATA / "trash"):
    folder.mkdir(parents=True, exist_ok=True)



def wake_display():
    """6.4: the wake phrase as people should say it ("Okay Nova"), for the banner and the panel."""
    if CFG["wake_engine"] == "phrase":
        words = CFG["wake_phrase"].split() or ["actos"]
        last = "ActOS" if words[-1].lower() == "actos" else words[-1].capitalize()
        return " ".join([w.capitalize() for w in words[:-1]] + [last])
    return CFG["wake_word"].replace("_", " ").title()


def gpu_memory_mb():
    """Total memory of the first NVIDIA card in MB, or 0 if there is none."""
    if not shutil.which("nvidia-smi"):
        return 0
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=5).stdout
        return int(out.split()[0])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return 0


def downloads_dir():
    """Your Downloads folder, whatever it is called in the system's language (3.6). ACT_DOWNLOADS overrides it."""
    if env("DOWNLOADS", ""):
        path = Path(env("DOWNLOADS", ""))
    else:
        from .host import windows_downloads
        path = windows_downloads() or HOME / "Downloads"
        try:
            out = subprocess.run(["xdg-user-dir", "DOWNLOAD"], capture_output=True, text=True, timeout=5).stdout.strip()
            if out and Path(out) != HOME:
                path = Path(out)
        except (OSError, subprocess.TimeoutExpired):
            pass
    path.mkdir(parents=True, exist_ok=True)
    return path


def ram_mb():
    """Total memory (RAM) of this computer in MB."""
    from .host import ram_mb as _ram
    return _ram()


# Brains too big for a small graphics card: they run partly on the processor and keep their working memory in RAM
BIG_MODELS = ("gpt-oss", "inkling", "9b", "12b", "14b", "20b", "26b", "27b", "30b", "32b")


def is_big(model):
    return any(x in model.lower() for x in BIG_MODELS)


def choose_context(model=None):
    """Pick the largest working memory (context window) that fits the graphics card.

    Qwen3 4B at 4-bit takes about 2.5 GB. With the KV cache compressed to 8 bits
    (set in the Ollama service by the installer), 8192 tokens add about 0.6 GB,
    which keeps a 4 GB card at roughly 3.5 GB.
    """
    if CFG["num_ctx"]:
        return CFG["num_ctx"]
    mb = gpu_memory_mb()
    model = model or CFG["local_model"]
    if is_big(model):
        return 8192  # mostly on the processor anyway, so the working memory lives in RAM: no need to shrink it
    if mb == 0 or mb <= 4500:
        # Qwen3.5 4B (3.3 GB, it can also see images) only fits a 4 GB card completely with a smaller context
        bigger = any(x in model for x in ("qwen3.5", "gemma", "7b", "8b", "9b"))
        return 4096 if bigger and mb else 8192
    if mb <= 8500:
        return 16384
    return 32768


# ------------------------------------------------------------------ 4.1: quiet nights and the evening look
def _clock(text, default):
    try:
        h, m = str(text).strip().split(":")
        return int(h) % 24, int(m) % 60
    except ValueError:
        return default


def _between(now, start, end):
    """Is now inside a daily window that may cross midnight (22:00 to 07:00)?"""
    t, a, b = (now.hour, now.minute), start, end
    return (a <= t < b) if a <= b else (t >= a or t < b)


def quiet_night(now):
    """ActOS never speaks up on its own from ACT_QUIET_FROM to ACT_QUIET_UNTIL (default 22:00 to 07:00).
    It still answers when you talk to it."""
    return _between(now, _clock(env("QUIET_FROM", "22:00"), (22, 0)), _clock(env("QUIET_UNTIL", "07:00"), (7, 0)))


def evening(now):
    """The window turns dark from ACT_DARK_FROM to ACT_LIGHT_FROM (default 19:00 to 07:00)."""
    return _between(now, _clock(env("DARK_FROM", "19:00"), (19, 0)), _clock(env("LIGHT_FROM", "07:00"), (7, 0)))
