"""6.5: the laptop microphone's hardware levels (TASKS.md task 1B).

The report of 18 Dec 2026 showed Capture at 100 % (+30 dB) and Internal Mic Boost at +10 dB: +40 dB before PipeWire.
A 3-second room recording on that laptop measured background noise at -25 dBFS with those levels, -43 dBFS at
Capture 75 % with no boost, and -52 dBFS at 60 % with no boost. Loud speech clipped and the hiss made Whisper guess.
ActOS sets Capture to ACT_MIC_CAPTURE percent (default 60) and the boost to step ACT_MIC_BOOST_STEP (default 0),
once, and only while the levels are still the ones ActOS set: a change you make yourself (in Ubuntu's Sound
settings or with alsamixer) is kept. ActOS raises quiet speech digitally before recognizing it, so a lower
hardware level costs no words. ACT_MIC_LEVELS=off leaves the levels alone. Nothing happens on Windows.

The PipeWire volume of the built-in microphone is not set to 100 %: on this chip PipeWire maps 100 % to
Capture +30 dB plus boost +30 dB (finding of 16 Dec 2026), the distortion this module exists to avoid.
"""
import json
import os
import re
import shutil
import subprocess

from .config import DATA

STATE = DATA / "mic-levels.json"
STEP_PERCENT = 10


def _run(args):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def available():
    return os.name != "nt" and bool(shutil.which("amixer")) and os.environ.get("ACT_MIC_LEVELS", "on") != "off"


def card():
    """The sound card that records: the first card `arecord -l` lists (not always card 0)."""
    m = re.search(r"^card (\d+):", _run(["arecord", "-l"]), re.M)
    return int(m.group(1)) if m else None


def _controls(c):
    names = re.findall(r"'([^']+)'", _run(["amixer", "-c", str(c), "scontrols"]))
    capture = "Capture" if "Capture" in names else next((n for n in names if n.endswith("Capture")), None)
    boosts = [n for n in names if "Mic Boost" in n]
    boost = next((n for n in boosts if "Internal" in n), boosts[0] if len(boosts) == 1 else None)
    return capture, boost


def _get(c, name):
    """(value, maximum) of a control, the left channel; None when it can't be read."""
    if not name:
        return None
    out = _run(["amixer", "-c", str(c), "sget", name])
    top = re.search(r"Limits:(?: Capture)? (\d+) - (\d+)", out)
    val = re.search(r"(?:Front Left|Mono):(?: Capture)? (\d+) \[", out)
    return (int(val.group(1)), int(top.group(2))) if top and val else None


def _set(c, name, value):
    _run(["amixer", "-q", "-c", str(c), "sset", name, str(int(value))])


def read():
    """{'card', 'capture', 'capture_max', 'boost', 'boost_max', 'percent'} or None."""
    if not available():
        return None
    c = card()
    if c is None:
        return None
    cap_name, boost_name = _controls(c)
    cap, boost = _get(c, cap_name), _get(c, boost_name)
    if not cap:
        return None
    return {"card": c, "capture": cap[0], "capture_max": cap[1], "boost": boost[0] if boost else None,
            "boost_max": boost[1] if boost else None, "percent": round(100 * cap[0] / max(cap[1], 1)),
            "capture_name": cap_name, "boost_name": boost_name}


def _saved():
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return None


def _save(levels):
    try:
        STATE.write_text(json.dumps({k: levels[k] for k in ("card", "capture", "boost")}))
    except OSError:
        pass


def _same(levels, saved):
    return (saved and saved.get("card") == levels["card"] and abs(saved.get("capture", -9) - levels["capture"]) <= 1
            and saved.get("boost") == levels["boost"])


def apply_at_start(log=lambda kind, text: None):
    """Sets the levels once. Returns what happened: skipped, set, kept, or yours (you changed them, so they stay)."""
    levels = read()
    if levels is None:
        return "skipped"
    saved = _saved()
    if saved and saved.get("card") == levels["card"]:
        if _same(levels, saved):
            return "kept"
        _save(levels)   # you changed them yourself: from now on these are the levels to keep
        log("SYSTEM", f"Microphone levels were changed outside ActOS (Capture {levels['percent']} %); keeping them")
        return "yours"
    try:
        percent = max(10, min(100, int(os.environ.get("ACT_MIC_CAPTURE", "60"))))
        boost = max(0, int(os.environ.get("ACT_MIC_BOOST_STEP", "0")))
    except ValueError:
        percent, boost = 60, 0
    before = dict(levels)
    _set(levels["card"], levels["capture_name"], round(levels["capture_max"] * percent / 100))
    if levels["boost_name"] is not None:
        _set(levels["card"], levels["boost_name"], min(boost, levels["boost_max"] or 0))
    after = read() or levels
    _save(after)
    log("SYSTEM", f"Microphone levels: Capture {before['percent']} % -> {after['percent']} %, boost step "
                  f"{before['boost']} -> {after['boost']} (less distortion and hiss; ActOS raises quiet speech itself)")
    return "set"


def step(direction):
    """Louder (+1) or Quieter (-1): Capture in 10 % steps. Returns (ok, message)."""
    levels = read()
    if levels is None:
        return False, "The microphone level can't be changed here."
    delta = round(levels["capture_max"] * STEP_PERCENT / 100) * (1 if direction > 0 else -1)
    new = max(0, min(levels["capture_max"], levels["capture"] + delta))
    if new == levels["capture"]:
        return False, "The microphone is already as " + ("loud" if direction > 0 else "quiet") + " as it goes."
    _set(levels["card"], levels["capture_name"], new)
    after = read() or levels
    _save(after)
    return True, f"Microphone level {after['percent']} %."
