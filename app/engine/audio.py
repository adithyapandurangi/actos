"""Microphone, wake word, speech recognition and voice. Everything runs on the device."""
import collections
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path

import numpy as np

from .config import DATA, CFG, MODELS, OS_NAME
from .ui import log

SAMPLE_RATE = 16000
FRAME = 1280  # 80 ms, the frame size openWakeWord expects
YES = re.compile(r"\b(yes|yeah|yep|sure|okay|ok|do it|go ahead|ja|jawohl|genau|mach)\b", re.I)


# ------------------------------------------------------------------ audio input
def _unmute_default_input():
    """A muted or silent default microphone is the most common cause of 'ActOS doesn't hear me'."""
    if not shutil.which("wpctl"):
        return
    subprocess.run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "0"], capture_output=True, timeout=5)
    out = subprocess.run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SOURCE@"], capture_output=True, text=True, timeout=5).stdout
    m = re.search(r"Volume:\s*([\d.]+)", out)
    # 5.6: a built-in microphone is never pushed to 100% (that also turns its hardware boost to the maximum);
    # a filter in front of it (like a noise-cancelled microphone) is software and is set to 100% as before
    if m and float(m.group(1)) < 0.95 and not _is_builtin(_default_source()):
        subprocess.run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SOURCE@", "1.0"], capture_output=True, timeout=5)
    # 6.5: the hardware levels themselves (Capture and boost, engine/miclevels.py). The 5.6 way (the PipeWire volume
    # of a built-in microphone at 50 %) only when the hardware controls can't be read, and never both.
    if os.environ.get("ACT_MIC_LEVELS", "on") == "off":
        return
    from . import miclevels
    from .ui import log
    if miclevels.apply_at_start(log) == "skipped":
        _hardware_mic_level()
        _mic_boost()


def _default_source():
    try:
        return subprocess.run(["pactl", "get-default-source"], capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _is_builtin(name):
    return name.startswith("alsa_input.pci")


def _hardware_mic_level():
    """5.6: PipeWire ties a laptop microphone's hardware boost to its volume. Above about 60 % the Realtek boost goes
    to +20 or +30 dB on top of +30 dB capture, and the chip's slow electrical drift (below 3 Hz) then drives the
    converter to its limit: on 16 Dec 2026 the built-in microphone read peak 32768 in a quiet room, speech clipped
    and the wake listener "heard" its own hint sentence every few seconds. ActOS keeps built-in microphones at
    ACT_MIC_HW_VOLUME (default 50 %: +30 dB capture, +10 dB boost, like Windows). 0 leaves the volume alone."""
    try:
        target = float(os.environ.get("ACT_MIC_HW_VOLUME", "0.5"))
    except ValueError:
        target = 0.5
    if target <= 0 or not shutil.which("pactl"):
        return
    try:
        names = [l.split("\t")[1] for l in subprocess.run(["pactl", "list", "short", "sources"], capture_output=True,
                                                           text=True, timeout=5).stdout.splitlines() if "\t" in l]
        for name in filter(_is_builtin, names):
            out = subprocess.run(["pactl", "get-source-volume", name], capture_output=True, text=True, timeout=5).stdout
            levels = [int(p) for p in re.findall(r"(\d+)%", out)]
            if levels and max(levels) > target * 100 + 10:
                subprocess.run(["pactl", "set-source-volume", name, f"{round(target * 100)}%"], capture_output=True, timeout=5)
                log("SYSTEM", f"Built-in microphone volume {max(levels)}% -> {round(target * 100)}% (above that its hardware "
                              "boost overloads it)")
    except (OSError, subprocess.TimeoutExpired, IndexError):
        pass


def _mic_boost():
    """The laptop microphone's hardware boost: Windows uses about +10 dB. Ubuntu leaves it off (too quiet) or
    sometimes at the maximum +30 dB (distorted). ActOS sets +10 dB once; after that your own setting stays (version 30)."""
    if not shutil.which("amixer") or os.environ.get("ACT_MIC_BOOST", "1") == "0":
        return
    marker = DATA / ".mic-boost-set"
    if marker.exists():
        return
    try:
        controls = subprocess.run(["amixer", "-c", "0", "scontrols"], capture_output=True, text=True, timeout=5).stdout
        names = re.findall(r"'([^']*Mic Boost[^']*)'", controls)
        name = next((n for n in names if "Internal" in n), names[0] if len(names) == 1 else None)
        if not name:
            return
        info = subprocess.run(["amixer", "-c", "0", "sget", name], capture_output=True, text=True, timeout=5).stdout
        levels = [int(x) for x in re.findall(r"(?:Front Left|Front Right|Mono): (\d+) \[", info)]
        top = re.search(r"Limits: (\d+) - (\d+)", info)
        if levels and top and (max(levels) == 0 or max(levels) == int(top.group(2))) and int(top.group(2)) >= 2:
            subprocess.run(["amixer", "-c", "0", "sset", name, "1"], capture_output=True, timeout=5)
            log("SYSTEM", f"Microphone boost '{name}' set to +10 dB (it was {'off' if max(levels) == 0 else 'at maximum'})")
        marker.write_text("done")
    except (OSError, subprocess.TimeoutExpired):
        pass


def _default_source_name():
    try:
        name = subprocess.run(["pactl", "get-default-source"], capture_output=True, text=True, timeout=5).stdout.strip()
        out = subprocess.run(["pactl", "list", "sources"], capture_output=True, text=True, timeout=5).stdout
        for block in out.split("Source #"):
            if f"Name: {name}" in block:
                d = re.search(r"Description: (.+)", block)
                return d.group(1).strip() if d else name
        return name
    except Exception:
        return ""


class _ProcessSource:
    """Reads raw 16 kHz mono audio from a recording program (the desktop's sound system)."""

    def __init__(self, name, cmd):
        self.name, self.cmd, self.proc = name, cmd, None

    def open(self, feed):
        self.proc = subprocess.Popen(self.cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)

        proc = self.proc

        def pump():
            rest = b""
            while proc.poll() is None:
                try:
                    data = proc.stdout.read(FRAME * 2)
                except (OSError, ValueError):
                    break
                if not data:
                    break
                data = rest + data
                usable = len(data) // 2 * 2  # keep a leftover byte for the next read, so samples stay aligned
                rest = data[usable:]
                if usable:
                    feed(np.frombuffer(data[:usable], dtype=np.int16))
        threading.Thread(target=pump, daemon=True).start()

    def close(self):
        if self.proc:
            self.proc.kill()
            self.proc = None


class _PortAudioSource:
    """Records through PortAudio (sounddevice). Uses the device's own rate and converts to 16 kHz if needed."""

    def __init__(self, name, device):
        self.name, self.device, self.stream = name, device, None

    def open(self, feed):
        import sounddevice as sd
        try:
            rate = SAMPLE_RATE
            self.stream = sd.InputStream(samplerate=rate, channels=1, dtype="int16", blocksize=FRAME, device=self.device,
                                         callback=lambda d, f, t, s: feed(d[:, 0].copy()))
        except Exception:
            info = sd.query_devices(self.device, "input")
            rate = int(info["default_samplerate"])

            def resampled(d, f, t, s):
                x = d[:, 0].astype(np.float32)
                n = max(1, int(len(x) * SAMPLE_RATE / rate))
                feed(np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.int16))
            self.stream = sd.InputStream(samplerate=rate, channels=1, dtype="int16", device=self.device, callback=resampled)
        self.stream.start()

    def close(self):
        if self.stream:
            self.stream.close()
            self.stream = None


class HighPass:
    """5.6: removes the slow electrical drift some laptop microphones add (below 70 Hz, nothing of the voice is
    there). Without it the drift counts as loudness: the speech detector thought someone was always talking.
    One filter per microphone connection, with its state kept between frames. Off with ACT_MIC_HIGHPASS=0."""

    def __init__(self, cutoff=70.0, rate=SAMPLE_RATE):
        self.on = os.environ.get("ACT_MIC_HIGHPASS", "1") != "0"
        self.sos = self.zi = None
        if self.on:
            try:
                from scipy.signal import butter, sosfilt_zi
                self.sos = butter(2, cutoff, "highpass", fs=rate, output="sos")
                self.zi = None
                self._zi0 = sosfilt_zi(self.sos)
            except ImportError:
                self.on = False

    def __call__(self, frame):
        if not self.on:
            return frame
        from scipy.signal import sosfilt
        x = frame.astype(np.float64)
        if self.zi is None:
            self.zi = self._zi0 * x[0]     # start from the current level, so the first frame has no jump
        y, self.zi = sosfilt(self.sos, x, zi=self.zi)
        return np.clip(np.round(y), -32768, 32767).astype(np.int16)


class Mic:
    """The microphone. Tries every way the system offers, in order, and keeps the first one that
    really delivers sound: the desktop's sound system (what Ubuntu's own settings use), then ALSA,
    then each recording device directly. A watchdog reconnects by itself when sound stops arriving
    (after sleep, or when a headset is plugged in or out). Muted while ActOS speaks."""

    def __init__(self):
        self.q = queue.Queue()
        self.recent = collections.deque(maxlen=64)   # the last ~5 s of sound with times (3.6: nothing said after a tap is lost)
        self.muted = threading.Event()
        self.level = 0.0          # current loudness, shown on the home screen
        self.device_name = ""
        self.source = None
        self.reconnects = 0
        self._gen = 0
        self._buf = np.zeros(0, dtype=np.int16)
        self._last_frame = time.time()
        self._last_sound = time.time()
        self._lock = threading.Lock()
        self._connect()
        threading.Thread(target=self._watchdog, daemon=True).start()

    # ---------- choosing a microphone
    def _connect(self):
        try:
            _unmute_default_input()
        except Exception:
            pass
        problems, silent = [], None
        for source in self._sources():
            feed = self._feeder()
            try:
                source.open(feed)
            except Exception as e:
                problems.append(f"{source.name}: {str(e)[:60]}")
                continue
            result = self._probe()
            if result == "ok":
                self._use(source)
                return
            source.close()
            if result == "silent" and silent is None:
                silent = source  # a last resort: maybe the room is just very quiet
            problems.append(f"{source.name}: {result}")
        if silent is not None:
            try:
                silent.open(self._feeder())
                self._use(silent, " (very quiet)")
                return
            except Exception:
                pass
        if not problems:
            raise RuntimeError("no microphone was found on this laptop")
        raise RuntimeError("no microphone delivers sound (" + "; ".join(problems)[:300] + ")")

    def _use(self, source, note=""):
        self.source, self.device_name = source, source.name + note
        self._last_frame = self._last_sound = time.time()
        self.drain()

    def _sources(self):
        wanted = os.environ.get("ACT_MIC_DEVICE", "")
        if wanted:
            yield _PortAudioSource(f"{wanted}", wanted)
        if shutil.which("parec"):
            label = _default_source_name() or "default microphone"
            yield _ProcessSource(label, ["parec", "--format=s16le", "--rate=16000", "--channels=1", "--latency-msec=40"])
        if shutil.which("arecord"):
            yield _ProcessSource("ALSA default", ["arecord", "-q", "-D", "default", "-f", "S16_LE", "-r", "16000", "-c", "1", "-t", "raw"])
        try:
            import sounddevice as sd
            devices = [(i, d["name"]) for i, d in enumerate(sd.query_devices()) if d["max_input_channels"] > 0]
        except Exception:
            devices = []
        preferred = sorted(devices, key=lambda x: not re.search(r"pipewire|pulse|default", x[1], re.I))
        for i, name in preferred:
            yield _PortAudioSource(name, i)

    # ---------- audio flow
    def _feeder(self):
        """Each connection gets its own feeder, so a closed one can never mix in old audio."""
        with self._lock:
            self._gen += 1
            gen = self._gen
            self._buf = np.zeros(0, dtype=np.int16)
        highpass = HighPass()

        def feed(samples):
            if gen != self._gen:
                return
            self._buf = np.concatenate([self._buf, samples])
            while len(self._buf) >= FRAME:
                frame, self._buf = self._buf[:FRAME], self._buf[FRAME:]
                now = time.time()
                self._last_frame = now
                peak = int(np.abs(frame).max())     # before the filter: pure digital zeros mean a muted device
                self._note_clipping(frame, now)      # 6.5: the live meter in Settings > Voice
                frame = highpass(frame)
                if peak > 0:
                    self._last_sound = now
                self.level = min(1.0, rms(frame) / 3000)
                floor = getattr(self, "_floor", 300.0)
                level = rms(frame)
                if level > max(220.0, 2.5 * floor):  # 6.5: how loud your speech arrives, in dBFS
                    db = 20 * np.log10(max(level, 1.0) / 32768)
                    self._speech_db = db if now - getattr(self, "_speech_at", 0) > 1.5 else 0.7 * self._speech_db + 0.3 * db
                    self._speech_at = now
                self._floor = max(20.0, 0.98 * floor + 0.02 * level) if level < floor * 2 else floor
                if level < self._floor * 1.3 and not self.muted.is_set():
                    AMBIENT.append(frame)  # a quiet moment: learn the room's noise from it
                self._peak = max(getattr(self, "_peak", 0), peak)
                self._frames = getattr(self, "_frames", 0) + 1
                if not self.muted.is_set():
                    self.q.put(frame)
                    self.recent.append((now, frame))
        return feed

    def _note_clipping(self, frame, now):
        """6.5: samples at full scale in the last 2 seconds (speech that distorts)."""
        win = self.__dict__.setdefault("_clipwin", collections.deque(maxlen=25))
        win.append((int(np.count_nonzero(np.abs(frame.astype(np.int32)) >= 32700)), len(frame)))

    def loudness(self):
        """6.5: for the live meter: {'dbfs': your speech level or None, 'clip': percent at full scale, 'advice'}.
        Too loud: more than 1 % of the samples at full scale. Too quiet: speech under -35 dBFS."""
        win = list(self.__dict__.get("_clipwin", ()))
        total = sum(n for _, n in win) or 1
        clip = 100.0 * sum(c for c, _ in win) / total
        speaking = time.time() - self.__dict__.get("_speech_at", 0) < 1.5
        dbfs = round(self._speech_db, 1) if speaking and hasattr(self, "_speech_db") else None
        advice = "too_loud" if clip > 1.0 else "too_quiet" if dbfs is not None and dbfs < -35 else "ok" if dbfs is not None else ""
        return {"dbfs": dbfs, "clip": round(clip, 2), "advice": advice}

    def _probe(self, seconds=1.5):
        """ok: sound arrives; silent: only digital zeros (muted or wrong device); no audio: nothing arrives."""
        self._peak, self._frames = 0, 0
        time.sleep(seconds)
        if self._frames == 0:
            return "no audio"
        return "ok" if self._peak > 0 else "silent"

    def stop(self):
        """Close the microphone for good (the watchdog won't reopen it)."""
        self._stopped = True
        if self.source:
            self.source.close()

    def _watchdog(self):
        """Reconnects when audio stops (dead stream) or turns into pure digital silence (muted, device switched)."""
        while not getattr(self, "_stopped", False):
            time.sleep(1)
            if getattr(self, "_stopped", False):
                return
            if self.paused:  # you switched listening off: leave the microphone closed
                continue
            now = time.time()
            dead = now - self._last_frame > 3
            muted_too_long = now - self._last_sound > 20 and not self.muted.is_set()
            if not (dead or muted_too_long):
                continue
            log("SYSTEM", "Microphone stopped delivering sound, reconnecting…" if dead else
                "Microphone is silent (muted?), reconnecting…")
            if self.source:
                self.source.close()
            while True:
                try:
                    self._connect()
                    self.reconnects += 1
                    log("SYSTEM", f"Microphone back: {self.device_name}")
                    break
                except Exception as e:
                    self.device_name = ""
                    self.level = 0.0
                    log("SYSTEM", f"Still no microphone ({str(e)[:80]}), trying again in 5 seconds")
                    time.sleep(5)

    @property
    def ok(self):
        return bool(self.device_name) and time.time() - self._last_frame < 3 and not self.paused

    @property
    def paused(self):
        return getattr(self, "_paused", False)

    def pause(self):
        """Stop listening: the microphone is closed (the system's microphone indicator goes off), not just ignored."""
        self._paused = True
        if self.source:
            self.source.close()
        log("WAKE", "Microphone closed (Stop listening)")
        self.level = 0.0
        self.drain()

    def resume(self):
        """Listen again: reopen the microphone."""
        if not self.paused:
            return
        self._paused = False
        log("WAKE", "Microphone open again")
        try:
            self._connect()
        except Exception as e:
            log("SYSTEM", f"Microphone didn't come back ({str(e)[:80]}); the watchdog keeps trying")
        self._last_frame = self._last_sound = time.time()

    def start(self):
        pass  # already recording since the check in __init__

    def drain(self):
        while True:
            try:
                self.q.get_nowait()
            except queue.Empty:
                return

    def since(self, t):
        """The sound from time t until now (at most the last ~5 s), for listening that starts at the tap."""
        return [f for when, f in list(self.recent) if when >= t]

    def get(self, timeout=0.2):
        try:
            return self.q.get(timeout=timeout)
        except queue.Empty:
            return None


def beep(freq=880, seconds=0.12, mic=None):
    """A short sound when ActOS starts listening, so you know it heard you."""
    path = Path(tempfile.gettempdir()) / f"actos-beep-{freq}.wav"
    if not path.exists():
        t = np.linspace(0, seconds, int(22050 * seconds), False)
        tone = np.sin(2 * np.pi * freq * t) * np.minimum(1, np.minimum(t, seconds - t) * 40) * 0.35
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(22050)
            w.writeframes((tone * 32767).astype(np.int16).tobytes())
    player = shutil.which("pw-play") or shutil.which("aplay")
    if player:
        # 3.6: played in the background, so listening starts at once; the microphone ignores the beep itself
        if mic is not None:
            mic.muted.set()
            threading.Timer(seconds + 0.18, mic.muted.clear).start()
        subprocess.Popen([player, str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def rms(frame):
    return float(np.sqrt(np.mean(frame.astype(np.float32) ** 2)))


def record_utterance(mic, wait_for_speech=5.0, max_len=25.0, silence_end=None, cancel=None, since=None):
    """Record until the speaker pauses. Returns int16 audio, or None if nobody spoke (or cancel was set).

    Three things keep words from disappearing (version 27):
    - the half second before speech is detected is kept, so soft first syllables aren't cut;
    - the noise level is learned from the quietest recent moments, not from the first few frames
      (which may already contain your voice and set the bar too high);
    - speech only ends after a real pause (1.4 s by default), so a soft word or a breath doesn't end it.
    """
    silence_end = silence_end or float(os.environ.get("ACT_SPEECH_END", "1.4"))
    mic.drain()
    backlog = mic.since(since) if since and hasattr(mic, "since") else []   # what you said since the tap
    recent = collections.deque(maxlen=50)          # the last 4 seconds of levels
    pre_roll = collections.deque(maxlen=6)         # about half a second before speech starts
    audio = []
    started, last_voice, t0 = False, 0.0, time.time()
    while True:
        if cancel is not None and cancel.is_set() and not started:
            return None
        frame = backlog.pop(0) if backlog else mic.get()
        now = time.time()
        if frame is None:
            if not started and now - t0 > wait_for_speech:
                return None
            continue
        level = rms(frame)
        recent.append(level)
        floor = _room_level(recent)
        threshold = max(220.0, 2.5 * floor)
        voiced = level > threshold
        if not started:
            pre_roll.append(frame)
            if voiced:
                started, last_voice = True, now
                audio.extend(pre_roll)
            elif now - t0 > wait_for_speech:
                return None
            continue
        audio.append(frame)
        if level > 0.6 * threshold:                 # softer sound still counts as speaking once you've started
            last_voice = now
        if now - last_voice > silence_end or now - t0 > max_len:
            break
    return np.concatenate(audio) if audio else None


def mic_check(mic, ears=None, seconds=6.0, save_to=None):
    """The microphone test (Settings > Voice): records a fixed time, measures it, and transcribes it.
    Says in plain words what is wrong: too quiet, distorted, or gaps (words dropping out)."""
    import wave
    mic.drain()
    frames, end = [], time.time() + seconds
    while time.time() < end:
        f = mic.get()
        if f is not None:
            frames.append(f)
    if not frames:
        return {"ok": False, "summary": "The microphone delivered no sound at all. Check that it isn't muted in Settings > Sound."}
    audio = np.concatenate(frames)
    if save_to:
        with wave.open(str(save_to), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(SAMPLE_RATE); w.writeframes(audio.tobytes())
    levels = np.array([rms(f) for f in frames])
    floor = float(np.percentile(levels, 5))
    speech = levels[levels > max(220.0, 2.5 * floor)]
    peak = int(np.abs(audio.astype(np.int32)).max())
    clipped = float(np.mean(np.abs(audio.astype(np.int32)) >= 32000)) * 100
    voiced = levels > max(220.0, 2.5 * floor)   # gaps: short silent holes between voiced frames while speaking
    idx = np.flatnonzero(voiced)
    holes = 0
    if len(idx) > 1:
        runs = np.diff(idx) - 1
        holes = int(np.sum((runs >= 2) & (runs <= 6)))   # 160 to 480 ms holes inside speech
    problems = []
    speech_level = float(np.median(speech)) if len(speech) else 0.0
    if len(speech) < 5:
        problems.append("I hardly heard any speech: the microphone is very quiet or not the one you speak into")
    elif speech_level < 900:
        problems.append(f"your voice arrives quiet (level {speech_level:.0f}; good is 1500 to 6000), ActOS raises it now")
    if clipped > 0.5:
        problems.append(f"{clipped:.1f}% of the sound is distorted (too loud): lower the boost")
    if floor > 400:
        problems.append(f"the room is noisy (background level {floor:.0f})")
    if holes >= 4:
        problems.append(f"{holes} short dropouts inside your speech: the sound may be breaking up")
    text = ""
    if ears is not None and len(speech) >= 5:
        try:
            text = ears.transcribe(audio)
        except Exception as e:
            text = f"(couldn't transcribe: {e})"
    summary = ("Microphone looks good." if not problems else "Found: " + "; ".join(problems) + ".")
    if text:
        summary += f" I understood: “{text}”"
    return {"ok": not problems, "summary": summary, "speech_level": round(speech_level), "background": round(floor),
            "peak": peak, "clipped_percent": round(clipped, 2), "dropouts": holes, "heard": text}


def room_check(mic, seconds=3.0):
    """6.5: a silent microphone test at every start: listens to the room for a few seconds (without taking any sound
    away from the wake listener), and measures the background noise, the loudest moment and how much is at full
    scale. Nothing is recorded to disk. Returns the result for the report ("Microphone test")."""
    start = time.time()
    time.sleep(seconds + 0.3)
    frames = [f for when, f in list(mic.recent) if when >= start]
    if not frames:
        return {"ok": False, "auto": True, "summary": "Room check at start: no sound arrived from the microphone."}
    audio = np.concatenate(frames).astype(np.int32)
    x = audio - int(audio.mean())
    noise = float(np.sqrt(np.mean(x.astype(np.float64) ** 2))) or 1.0
    db = lambda v: round(20 * float(np.log10(max(v, 1.0) / 32768)), 1)
    clipped = round(float(np.mean(np.abs(audio) >= 32700)) * 100, 2)
    problems = []
    if clipped > 0.1:
        problems.append(f"{clipped} % at full scale in a quiet moment (the level is far too high)")
    if db(noise) > -35:
        problems.append(f"background noise {db(noise)} dBFS (loud hiss or a noisy room)")
    return {"ok": not problems, "auto": True, "noise_dbfs": db(noise), "peak_dbfs": db(int(np.abs(audio).max())),
            "clipped_percent": clipped, "seconds": round(len(audio) / SAMPLE_RATE, 1),
            "summary": f"Room check at start: background {db(noise)} dBFS, loudest {db(int(np.abs(audio).max()))} dBFS, "
                       f"{clipped} % at full scale." + (" Found: " + "; ".join(problems) + "." if problems else " Looks fine.")}


def _room_level(recent):
    """How loud the room is without your voice: from the quiet moments the wake loop learned (AMBIENT),
    otherwise from the quietest recent frames, but never above 300, so speaking right away can't raise the bar."""
    if len(AMBIENT) >= 5:
        return float(np.median([rms(f) for f in list(AMBIENT)[-10:]]))
    if not recent:
        return 100.0
    return min(300.0, float(np.percentile(recent, 20)))


def level_out(audio, target=4000.0, max_gain=10.0):
    """Brings quiet speech to a steady loudness before recognition, without clipping (version 27).
    Windows does this in the driver; on Ubuntu the laptop microphone arrives quiet."""
    if audio is None or len(audio) == 0:
        return audio
    x = audio.astype(np.float32)
    loud = np.abs(x)
    speech = loud[loud > np.percentile(loud, 60)]
    level = float(np.sqrt(np.mean(speech ** 2))) if len(speech) else 0.0
    if level < 50:
        return audio
    gain = min(max_gain, target / level, 30000.0 / max(float(loud.max()), 1.0))
    if gain <= 1.05:
        return audio
    return np.clip(x * gain, -32768, 32767).astype(np.int16)


class WakeWord:
    def __init__(self):
        from openwakeword.model import Model
        name = CFG["wake_word"]
        custom = MODELS / "wakeword" / f"{name}.onnx"
        self.model = Model(wakeword_models=[str(custom)] if custom.exists() else [name],
                           inference_framework="onnx")
        self.lock = threading.Lock()

    def even_out(self, frame):
        """Quiet laptop microphones: raise the volume (up to 8x) so the detector hears the wake word.
        The gain adapts slowly, so a loud voice isn't distorted and background noise isn't boosted."""
        level = rms(frame)
        if level > 40:  # only adapt to sound, not to silence
            target = 2500 / max(level, 1)
            self.gain = 0.9 * getattr(self, "gain", 1.0) + 0.1 * min(8.0, max(1.0, target))
        gain = getattr(self, "gain", 1.0)
        if gain <= 1.05:
            return frame
        return np.clip(frame.astype(np.float32) * gain, -32768, 32767).astype(np.int16)

    def wait(self, mic, cancel=None, paused=None):
        """Block until the wake word is heard. Returns False if cancelled."""
        with self.lock:
            mic.drain()
            try:
                self.model.reset()
            except AttributeError:
                pass
            near = 0.0
            while True:
                if cancel is not None and cancel.is_set():
                    return False
                if paused is not None and paused.is_set():
                    time.sleep(0.05)
                    continue
                frame = mic.get()
                if frame is None:
                    continue
                score = max((self.model.predict(self.even_out(frame)) or {0: 0}).values())
                now = time.time()
                if score >= CFG["wake_threshold"]:
                    return True
                if score >= CFG["wake_threshold"] * 0.6:  # a near-hit: two of them close together count
                    if now - near < 1.5:
                        log("WAKE", f"Heard on a near-hit ({score:.2f})")
                        return True
                    near = now


GREETINGS = r"hey|hay|hi|hei|hello|okay|ok|a|yo"
NAME_VARIANTS = {"actos": r"act\s*-?\s*o\.?\s*s|actos|aktos|axos|actus|act\s+us|acts?\s+os|ax\s+os|axe\s+os|ac\s+tos|act\s+oss?|actoss|acto|acts",
                 # 3.9: "Okay Nova", the new default (12 of 12 in tests; "Hey ActOS" 0 of 12)
                 "nova": r"nova|novah|nover|noba|nava|no\s+va|novak?"}


ECHO = re.compile(r"(?:the |this )?assistant is called \w+")


def only_echo(text):
    """True when a wake transcript is nothing but the priming sentence coming back (5.9)."""
    t = re.sub(r"[^\w\s-]", " ", (text or "").lower())
    return bool(t.strip()) and not ECHO.sub(" ", t).strip()


class WakePhrase:
    """Listens for a spoken phrase, "Hey ActOS" by default, using speech recognition instead of a trained
    wake word model, so any name works without training. Only short bursts of speech are checked,
    with a tiny recognizer on the processor. Words said right after the phrase become the command:
    "Hey ActOS, open Firefox" works in one breath."""

    def __init__(self, phrase=None):
        from faster_whisper import WhisperModel
        self._fixed = phrase
        self.set_phrase(phrase or CFG["wake_phrase"])
        self.model = WhisperModel(CFG["wake_model"], device="cpu", compute_type="int8",
                                  download_root=str(MODELS / "whisper"), cpu_threads=2)
        self.lock = threading.Lock()
        self.last_command = ""
        self.last_audio = None
        self.last_heard = ""

    def set_phrase(self, phrase):
        """3.9: the phrase can change while ActOS runs (Settings > Voice)."""
        self.phrase = phrase.lower().strip()
        words = self.phrase.split()
        self.name = words[-1]
        self.display = " ".join(w.capitalize() for w in words[:-1]) + " " + ("ActOS" if self.name == "actos" else self.name.capitalize())
        names = NAME_VARIANTS.get(self.name, re.escape(self.name))
        # "a" stands for a misheard "hey" only for ActOS; with a real word ("a Nova") it would wake on normal talk
        self.greetings = GREETINGS if self.name == "actos" else GREETINGS.replace("|a|", "|")
        self.pattern = re.compile(rf"\b(?:{self.greetings})\s*,?\s+(?:{names})\b(.*)$")

    def prime(self):
        """The text the wake recognizer is primed with: the phrase as said, "Okay Nova." (7.1)."""
        return self.display.strip() + "."

    def refresh(self):
        if not self._fixed and CFG["wake_phrase"].lower().strip() != self.phrase:
            self.set_phrase(CFG["wake_phrase"])

    def transcribe(self, audio, primed=True):
        x = audio.astype(np.float32) / 32768.0  # short wake phrases are never filtered: it would damage the voice
        peak = float(np.abs(x).max()) or 1.0
        x = x * min(8.0, 0.6 / peak)  # quiet microphones: bring the voice up before recognizing it
        # 7.1: prime with the wake phrase itself ("Okay Nova."). On the owner's real voice the old sentence
        # ("The assistant is called Nova.") turned "Okay Nova" into "Open over" and "Okay, no word", and came back
        # as text on its own. Checked on 40 kept recordings and 45 noise clips: 2 of 2 wakes, no false wakes.
        segments, _ = self.model.transcribe(x, language="en", beam_size=1, without_timestamps=True,
                                            condition_on_previous_text=False, vad_filter=False,
                                            initial_prompt=self.prime() if primed else None)
        return " ".join(seg.text for seg in segments).strip()

    @staticmethod
    def head_cut(audio):
        """Where the first piece of speech ends: the first pause 0.4 to 2 s after speech starts, else 1.2 s in."""
        x = audio.astype(np.float32)
        n = len(x) // 1600
        if n < 4:
            return len(x)
        r = np.sqrt((x[:n * 1600].reshape(n, 1600) ** 2).mean(1))
        loud = r[r > np.percentile(r, 30)]
        ref = float(np.median(loud)) if len(loud) else 1.0
        start = int(np.argmax(r > 0.3 * ref))
        for i in range(start + 4, min(n, start + 20)):
            if r[i] < 0.25 * ref:
                return i * 1600
        return min(len(x), (start + 12) * 1600)

    def head_wake(self, audio, whole):
        """7.1: "Okay Nova, open the text editor" said in one breath. The small recognizer often writes only the
        command and leaves the phrase out (on the owner's voice, also at slightly different volumes). So the
        first piece, up to the first pause, is heard on its own. Returns (heard, command); the command is taken
        from the whole sentence, which is heard better than the cut-off rest."""
        if audio is None or len(audio) < 1.6 * SAMPLE_RATE:
            return False, ""
        head = self.transcribe(audio[:self.head_cut(audio)])
        ok, rest = self.match(head)
        if not ok:
            return False, ""
        t = re.sub(r"\s+", " ", re.sub(r"[^\w\s'-]", " ", (whole or "").lower())).strip()
        t = ECHO.sub(" ", t).strip()
        if rest:   # the head already holds the command's first words: start the command there
            at = t.find(" ".join(rest.split()[:3]))
            if at >= 0:
                return True, t[at:].strip()
        first = re.split(r"[.,!?]", whole or "", maxsplit=1)
        if len(first) == 2 and first[1].strip() and len(first[0].split()) <= 3:
            # a short misheard phrase first ("Open over, open Firefox"): leave it out of the command
            return True, re.sub(r"\s+", " ", re.sub(r"[^\w\s'-]", " ", first[1].lower())).strip()
        return True, t

    def match(self, text):
        """Returns (heard, rest): whether the phrase was said, and anything said after it."""
        t = re.sub(r"[^\w\s-]", " ", text.lower()).replace("-", " ")
        t = re.sub(r"\s+", " ", t).strip()
        # The recognizer repeating its priming text on noise is not you. 5.9: only the echoed sentence is removed; before,
        # "The assistant is called Nova. Okay Nova, open Firefox" was thrown away whole and your words with it.
        t = ECHO.sub(" ", t).strip()
        if not t:
            return False, ""
        m = self.pattern.search(t)
        if m:
            return True, m.group(1).strip()
        # close misspellings ("hey actress"?), stricter or looser with the sensitivity setting
        import difflib
        cutoff = 0.6 + 0.4 * CFG["wake_threshold"]
        tokens = t.split()
        for i in range(len(tokens) - 1):
            if re.fullmatch(self.greetings, tokens[i]):
                for j in (1, 2):  # the name may be split in two words ("act os")
                    cand = "".join(tokens[i + 1:i + 1 + j])
                    if difflib.SequenceMatcher(None, cand, self.name).ratio() >= cutoff:
                        return True, " ".join(tokens[i + 1 + j:])
        return False, ""

    def wait(self, mic, cancel=None, paused=None):
        """Block until the phrase is heard. Returns False if cancelled."""
        self.refresh()
        with self.lock:
            mic.drain()
            self.last_command = ""
            floor, speaking, seg, pre, quiet = 150.0, False, [], [], 0
            previous, previous_at, pending = "", 0.0, False
            while True:
                if cancel is not None and cancel.is_set():
                    return False
                if paused is not None and paused.is_set():
                    time.sleep(0.05)
                    continue
                frame = mic.get()
                if frame is None:
                    continue
                level = rms(frame)
                if not speaking:
                    if level < floor * 2:
                        floor = max(30.0, 0.97 * floor + 0.03 * level)  # follows the room's background noise
                    pre = (pre + [frame])[-4:]
                    if level > max(floor * 2.5, 120):
                        speaking, seg, quiet = True, pre[:], 0
                    continue
                seg.append(frame)
                quiet = quiet + 1 if level < max(floor * 1.8, 90) else 0
                if quiet < 10 and len(seg) < 70:  # until 0.8 s of quiet (a comma pause doesn't end it), at most 5.6 s
                    continue
                speaking = False
                if 5 <= len(seg):
                    self.last_audio = np.concatenate(seg)     # 3.9: checked against Sam's voiceprint
                    heard = self.transcribe(self.last_audio)
                    if not heard:
                        continue
                    now = time.time()
                    # speech right after the previous piece belongs to it: "Hey ActOS" ... "open Firefox"
                    joined = (previous + " " + heard) if previous and now - previous_at < 2.5 else heard
                    self.last_heard = joined
                    ok, rest = self.match(joined)
                    if not ok and len(seg) >= 15:  # longer speech: check once more without priming
                        again = self.transcribe(np.concatenate(seg), primed=False)
                        ok2, rest2 = self.match(again)
                        if ok2:
                            heard, joined, ok, rest = again, again, ok2, rest2
                            self.last_heard = again
                    if not ok and len(seg) >= 20:  # 7.1: the phrase and the command in one breath
                        ok3, rest3 = self.head_wake(self.last_audio, heard)
                        if ok3:
                            ok, rest, joined = True, rest3, heard
                    if ok and not rest and joined is heard:
                        # the phrase alone: wait briefly in case the command follows in the same breath
                        previous, previous_at, pending = heard, now, True
                        if self._more_speech_soon(mic):
                            continue
                        self.last_command = ""
                        return True
                    if ok:
                        self.last_command = rest
                        return True
                    if pending:  # the phrase came before, this piece is unrelated noise: still wake up
                        self.last_command = ""
                        return True
                    near = re.search(rf"\b({self.greetings.replace('|a|', '|')})\b|{self.name[:3]}", joined.lower())
                    if near and len(joined) < 60 and not only_echo(joined):   # 5.9: pure echoes aren't news
                        from .ui import log
                        log("WAKE", f"Not the wake phrase, heard: “{joined}”")   # 3.9: to find missed wake phrases
                        keep_recording(self.last_audio, joined, "wake phrase not matched", where="wake")   # 6.5
                    previous, previous_at = heard, now


def _more_speech_soon_impl(self, mic, seconds=0.7):
    """Peek whether speech continues within a moment, without losing that audio."""
    peeked, end = [], time.time() + seconds
    while time.time() < end:
        frame = mic.get(timeout=0.1)
        if frame is None:
            continue
        peeked.append(frame)
        if rms(frame) > 250:
            break
    for f in reversed(peeked):  # put the audio back so the next round hears it
        try:
            mic.q.queue.appendleft(f)
        except AttributeError:
            mic.unget(f)
    return bool(peeked) and max(rms(f) for f in peeked) > 250


WakePhrase._more_speech_soon = _more_speech_soon_impl


def make_wake():
    """The wake detector: a spoken phrase (default) or a trained openWakeWord model."""
    if CFG["wake_engine"] == "openwakeword":
        return WakeWord()
    return WakePhrase()


AMBIENT = collections.deque(maxlen=20)  # recent quiet moments (no speech): what the room's noise sounds like


def denoise(audio):
    """Removes steady background noise (fans, traffic, hum) before speech recognition.
    The noise is learned from quiet moments before you speak, never from your voice itself;
    without enough of those, the audio is left untouched. Off with ACT_DENOISE=0."""
    if os.environ.get("ACT_DENOISE", "1") == "0" or len(audio) < 8000 or len(AMBIENT) < 10:
        return audio
    try:
        import noisereduce as nr
        x = audio.astype(np.float32)
        noise = np.concatenate(list(AMBIENT)).astype(np.float32)
        y = nr.reduce_noise(y=x, y_noise=noise, sr=SAMPLE_RATE, stationary=True, prop_decrease=float(os.environ.get("ACT_DENOISE_STRENGTH", "0.5")), n_fft=512)
        return np.clip(y, -32768, 32767).astype(np.int16)
    except Exception:
        return audio


# 3.9: words Whisper should expect. Names it otherwise mishears ("anti-gravity").
# Add your own with ACT_STT_WORDS="Name one, Name two" in /etc/actos/actos.env, and (5.6) your own hint sentence
# with ACT_STT_SENTENCE (a natural sentence using those names works better than a list).
VOCABULARY = ["ActOS", "Claude Code", "Claude", "Antigravity", "Ollama", "Qwen", "Downloads"]
# What Whisper writes on silence or noise when nobody spoke (a known habit of the model)
PHANTOMS = re.compile(r"^\W*(you|thank you|thanks|thank you for watching|thanks for watching|bye|okay|"
                      r"please subscribe|subtitles by.*|\.+)\W*$", re.I)


# 5.9: the longer video endings Whisper invents on background sound ("Thanks for watching, please subscribe and hit
# that like button." was taken as an answer on 16 Dec 2026). A transcript made only of these pieces is not speech.
PHANTOM_PIECES = re.compile(
    r"thank(?:s| you)(?: so much)? for watching|(?:please |don'?t forget to |and )*(?:like(?:,)? (?:and|&) )?subscribe"
    r"(?: to (?:my|the|our) channel)?|(?:and )?(?:hit|smash|click) (?:that|the) (?:like|bell)(?: button| icon)?"
    r"|(?:i'?ll )?see you (?:in the |all )?next (?:video|time|one)|subtitles by[^.]*|transcribed by[^.]*|amara\.org[^.]*"
    r"|(?:thank you|thanks)(?: very much| so much)?|bye(?: bye)?|you", re.I)
FILLER = re.compile(r"\b(?:and|please|so|guys|everyone|everybody|for|the)\b", re.I)


def only_phantoms(text):
    """True when nothing but Whisper's invented video endings is left (5.9)."""
    rest = PHANTOM_PIECES.sub(" ", text or "")
    rest = FILLER.sub(" ", rest)
    return not re.search(r"[^\W_]", rest)   # 6.1: any letter counts (Hindi, Spanish), not only a to z


def _extra_words():
    return [w.strip() for w in os.environ.get("ACT_STT_WORDS", "").split(",") if w.strip()]


def vocabulary_prompt():
    """A natural sentence with the names Whisper otherwise mishears. (A plain list was sometimes repeated back by
    Whisper as if it had been said; a sentence is less likely to be, and an echo of it is caught below.)"""
    extra = _extra_words()
    sentence = os.environ.get("ACT_STT_SENTENCE", "").strip() or \
        "Okay Nova, open ActOS, ask Claude Code or Antigravity, and use Qwen in Ollama."
    return sentence + (" " + ", ".join(e for e in extra if e not in sentence) + "." if any(e not in sentence for e in extra) else "")


def _vocab_tokens():
    words = VOCABULARY + _extra_words() + ["nova", "okay", "ok"]
    return {w.lower() for v in words for w in re.findall(r"[a-zA-Z]+", v)}


def echo_of_prompt(text, prompt=""):
    """True when the transcript is the vocabulary hint coming back instead of what was said: mostly hint words,
    or very close to the hint sentence."""
    import difflib
    words = re.findall(r"[a-z]+", (text or "").lower())
    if not words:
        return False
    vocab = _vocab_tokens()
    share = sum(w in vocab for w in words) / len(words)
    distinct = len({w for w in words if w in vocab})
    if distinct >= 3 and share >= 0.75:        # a list of names, not a request that mentions one ("open Falcon Studio")
        return True
    return bool(prompt) and len(words) >= 5 and difflib.SequenceMatcher(None, text.lower(), prompt.lower()).ratio() > 0.6


def keep_segment(seg, strict=True):
    """False only for a stretch Whisper is nearly sure nobody spoke in (silence, noise). Version 3.9 first was
    too strict and dropped soft real speech; answers to a question are never dropped (strict=False)."""
    if not strict:
        return True
    no_speech = getattr(seg, "no_speech_prob", 0.0) or 0.0
    logprob = getattr(seg, "avg_logprob", 0.0) or 0.0
    return not (no_speech > 0.85 and logprob < -1.0)


def clean_transcript(text, prompt=""):
    """Drops what Whisper invents: the lone "You" or "Thank you" on silence, and the vocabulary hint repeated back."""
    text = (text or "").strip()
    if not text or PHANTOMS.match(text) or only_phantoms(text):
        return ""
    if echo_of_prompt(text, prompt) or "Words that may come up" in text:
        return ""
    if any(text.strip(" .।") == h.strip(" .।") for h in HINTS.values()):
        return ""   # 6.1: the Hindi or Spanish hint repeated back
    return text


# ------------------------------------------------------------------ what ActOS heard (3.9, for finding problems)
HEARD_DIR = DATA / "heard"
KEEP_HEARD = 40


def keep_recording(audio, text, verdict, **info):
    """Keeps the last 40 recordings with what was understood and why ActOS acted or not, so hearing problems can
    be looked at with the real sound. Only on this laptop, deleted after 2 days. Off with ACT_KEEP_RECORDINGS=0."""
    if os.environ.get("ACT_KEEP_RECORDINGS", "1") == "0" or audio is None or len(audio) == 0:
        return
    try:
        import json as _json
        import wave
        HEARD_DIR.mkdir(parents=True, exist_ok=True)
        os.chmod(HEARD_DIR, 0o700)
        stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{time.time_ns() % 10**9:09d}"
        with wave.open(str(HEARD_DIR / f"{stamp}.wav"), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(SAMPLE_RATE); w.writeframes(np.asarray(audio, np.int16).tobytes())
        level = float(np.sqrt(np.mean(np.asarray(audio, np.float32) ** 2)))
        entry = {"file": f"{stamp}.wav", "seconds": round(len(audio) / SAMPLE_RATE, 1), "level": round(level),
                 "peak": int(np.abs(np.asarray(audio, np.int32)).max()), "text": text, "verdict": verdict, **info}
        with open(HEARD_DIR / "heard.jsonl", "a") as f:
            f.write(_json.dumps(entry) + "\n")
        files = sorted(HEARD_DIR.glob("*.wav"))
        cutoff = time.time() - 2 * 86400
        for old in files[:-KEEP_HEARD] + [f for f in files[-KEEP_HEARD:] if f.stat().st_mtime < cutoff]:
            old.unlink(missing_ok=True)
    except Exception as e:
        from .ui import log
        log("ERROR", f"keeping the recording: {str(e)[:80]}")


# 6.1: speaking in several languages. "en+hi+es" finds the language of each sentence among these three.
SPEECH_SETS = {"en+hi+es": ("en", "hi", "es")}
# A hint in the language itself, so Hindi comes out in Hindi letters and Spanish with its accents
HINTS = {"hi": "ठीक है नोवा, मेरा ईमेल खोलो और आज के काम बताओ।",
         "es": "Vale Nova, abre mi correo y dime las tareas de hoy."}


# 6.3: models trained on one language. Tested 17 Dec 2026 on 20 FLEURS Hindi sentences: today's small model got
# 52.7 % of the words wrong, collabora's Hindi model 16.9 to 18.9 %, at the same speed (0.6 s per second of speech).
# Indian English: no candidate beat the small model by a real margin on lectures none was trained on (17.0 % vs
# 16.0 %), so English stays on it. Model: collabora/faster-whisper-small-hindi, CC-BY-4.0 (Collabora).
LANG_MODELS = {"hi": "collabora/faster-whisper-small-hindi"}
LANG_MODEL_IDLE = 300


def pick_language(probs, allowed):
    """The most likely of the allowed languages. English wins unless another one is clearly more likely
    (twice as likely): English spoken with an Indian accent is often scored partly as Hindi."""
    p = dict(probs)
    best = max(allowed, key=lambda code: p.get(code, 0.0))
    if best != "en" and "en" in allowed and p.get(best, 0.0) < 2 * p.get("en", 0.0):
        return "en"
    return best


class Ears:
    def __init__(self):
        from faster_whisper import WhisperModel
        # Speech recognition runs on the processor so the graphics card stays free for the brain.
        # 3.9: a better model when it's on the laptop; if it's missing (download failed), the small one as before
        root = str(MODELS / "whisper")
        try:
            self.model = WhisperModel(CFG["whisper_size"], device="cpu", compute_type="int8",
                                      download_root=root, local_files_only=CFG["whisper_size"] != "small")
            self.size = CFG["whisper_size"]
        except Exception as e:
            from .ui import log
            log("ERROR", f"speech model {CFG['whisper_size']} not available ({str(e)[:80]}); using small")
            self.model = WhisperModel("small", device="cpu", compute_type="int8", download_root=root)
            self.size = "small"

    def detector(self):
        """6.1: the tiny multilingual model finds the language in about 0.5 s (the main model took 2.6 s).
        If it isn't on the laptop, the main model does it."""
        if getattr(self, "_detector", None) is None:
            from faster_whisper import WhisperModel
            try:
                self._detector = WhisperModel("tiny", device="cpu", compute_type="int8",
                                              download_root=str(MODELS / "whisper"), local_files_only=True)
            except Exception:
                self._detector = self.model
        return self._detector

    def model_for(self, lang):
        """6.3: a model trained on that language when there is one (Hindi), loaded the first time you speak it.
        If it isn't on the laptop, the main model hears it as before."""
        name = LANG_MODELS.get(lang) if os.environ.get("ACT_LANG_MODELS", "1") != "0" else None
        if not name:
            return self.model
        if not hasattr(self, "_lang_models"):
            self._lang_models, self._lang_used = {}, {}
        model = self._lang_models.get(lang)
        if model is None:
            from faster_whisper import WhisperModel
            try:
                model = WhisperModel(name, device="cpu", compute_type="int8", download_root=str(MODELS / "whisper"),
                                     local_files_only=True)
            except Exception as e:
                if not getattr(self, "_lang_missing_said", False):
                    self._lang_missing_said = True
                    from .ui import log
                    log("ERROR", f"speech model for {lang} not available ({str(e)[:80]}); using the main one")
                return self.model
            self._lang_models[lang] = model
        self._lang_used[lang] = time.time()
        return model

    def drop_idle(self, now=None):
        """6.3: a language model unused for 5 minutes leaves the memory (about 250 to 500 MB)."""
        now = now or time.time()
        for lang, used in list(getattr(self, "_lang_used", {}).items()):
            if now - used > LANG_MODEL_IDLE:
                self._lang_models.pop(lang, None)
                self._lang_used.pop(lang, None)

    def transcribe(self, audio, strict=True):
        """Version 27: the voice filter (VAD) is gentle instead of strict, because it was removing soft words;
        beam search 5 instead of 1 for fewer misheard words; quiet speech is levelled out first.
        3.9: a vocabulary hint (names); stretches Whisper is nearly sure are silence are dropped (never for an
        answer to a question: strict=False); the hint repeated back is never taken as speech."""
        audio = level_out(denoise(audio))
        lang = CFG.get("speech_language") or CFG["language"]
        sound = audio.astype(np.float32) / 32768.0
        allowed = SPEECH_SETS.get(lang)
        if allowed:   # 6.1: several languages: find out which one this sentence is in
            try:
                _, _, probs = self.detector().detect_language(sound)
                lang = pick_language(probs, allowed)
            except Exception:
                lang = allowed[0]
        prompt = None
        if os.environ.get("ACT_STT_VOCABULARY", "1") != "0":
            prompt = HINTS.get(lang) or vocabulary_prompt()
        self.drop_idle()
        segments, _ = self.model_for(lang).transcribe(
            sound, language=None if lang == "auto" else lang,
            beam_size=int(os.environ.get("ACT_BEAM", "5")), condition_on_previous_text=False,
            initial_prompt=prompt,
            vad_filter=strict, vad_parameters={"threshold": 0.25, "min_silence_duration_ms": 1200, "speech_pad_ms": 500})
        segments = list(segments)
        kept = [s for s in segments if keep_segment(s, strict)]
        text = " ".join(s.text.strip() for s in kept).strip()
        self.last_info = {"language": lang, "segments": len(segments), "dropped": len(segments) - len(kept),
                          "no_speech": [round(getattr(s, "no_speech_prob", 0) or 0, 2) for s in segments],
                          "logprob": [round(getattr(s, "avg_logprob", 0) or 0, 2) for s in segments]}
        cleaned = clean_transcript(text, prompt or "")
        if text and not cleaned:
            self.last_info["dropped_text"] = text[:120]
        return cleaned


def _sentences(text, min_len=40):
    """Split text into sentences, joining very short ones, so speech can start after the first one."""
    text = re.sub(r"[*_#`>|]+", " ", text)
    text = re.sub(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", "", text)
    parts = [p.strip() for p in re.split(r"(?<=[.!?:;])\s+|\n+", text) if p.strip()]
    out = []
    for p in parts:
        if out and len(out[-1]) < min_len:
            out[-1] += " " + p
        else:
            out.append(p)
    return out


def speakable(text):
    """What is actually said aloud: never the model's reasoning, and in short mode at most two sentences
    (keeping a closing question, so you always hear what ActOS is asking)."""
    from .brain import strip_thinking
    text = strip_thinking(text)
    if CFG["talk"] != "short":
        return text
    parts = _sentences(text, min_len=0)
    if len(parts) <= 2:
        return " ".join(parts)
    keep = [parts[0]]
    if parts[-1].endswith("?"):
        keep.append(parts[-1])
    else:
        keep.append(parts[1])
    return " ".join(keep)


class Voice:
    """Speaks on the device: Kokoro (natural, English), Piper (other languages), or espeak-ng as a last resort."""
    interrupted = None

    def __init__(self, mic=None):
        self.interrupted = threading.Event()
        self.current = None
        self.mic = mic
        self.voice = None
        self.kokoro = None
        self.lock = threading.Lock()
        self.player = shutil.which("pw-play") or shutil.which("aplay")
        if CFG["tts"] == "kokoro" and CFG["language"] == "en":
            try:
                from kokoro_onnx import Kokoro
                if Path(CFG["kokoro_model"]).exists() and Path(CFG["kokoro_voices"]).exists():
                    self.kokoro = Kokoro(CFG["kokoro_model"], CFG["kokoro_voices"])
            except Exception as e:
                log("ERROR", f"Kokoro voice not loaded ({e}). Using Piper.")
        if self.kokoro is None:
            path = CFG["voice_de"] if CFG["language"] == "de" else CFG["voice_en"]
            try:
                from piper import PiperVoice
                if Path(path).exists():
                    self.voice = PiperVoice.load(path)
            except Exception as e:
                log("ERROR", f"Piper voice not loaded ({e}). Falling back to espeak-ng.")

    def _wav(self, samples, rate):
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            out = f.name
        with wave.open(out, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(rate)
            wf.writeframes((np.clip(samples, -1, 1) * 32767).astype(np.int16).tobytes())
        return out

    def stop_speaking(self):
        """Stops speaking at once (the Talk or Stop button, or a new request)."""
        self.interrupted.set()
        proc = getattr(self, "current", None)
        if proc is not None and proc.poll() is None:
            proc.terminate()

    def _speak_kokoro(self, text):
        """Synthesize sentence by sentence and play each while the next one is being made."""
        playing, playing_path = None, None
        for sentence in _sentences(text, min_len=0):
            if self.interrupted.is_set():
                break
            samples, rate = self.kokoro.create(sentence, voice=CFG["kokoro_voice"], speed=CFG["kokoro_speed"], lang="en-us")
            if len(samples) < rate * 0.1:  # rarely Kokoro returns silence: say it with the backup voice instead
                if playing:
                    playing.wait()
                    os.unlink(playing_path)
                    playing = None
                if shutil.which("espeak-ng"):
                    subprocess.run(["espeak-ng", "-v", "en-us", sentence], stderr=subprocess.DEVNULL)
                continue
            path = self._wav(samples, rate)
            if playing:
                playing.wait()
                os.unlink(playing_path)
            playing = subprocess.Popen([self.player, path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.current = playing
            playing_path = path
        if playing:
            playing.wait()
            os.unlink(playing_path)
        self.current = None

    def say(self, text):
        text = speakable(text)
        text = re.sub(r"(?m)^\s*[-*_=#|>`~]{2,}\s*$", "", text or "").strip()  # markdown lines like "---"
        if not re.search(r"\w", text):
            return
        log("SAY", text)
        with self.lock:
            self.interrupted.clear()
            if self.mic:
                self.mic.muted.set()
            try:
                if self.kokoro is not None and self.player:
                    self._speak_kokoro(text)
                elif self.voice is not None and self.player:
                    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
                        out = f.name
                    with wave.open(out, "wb") as wf:
                        if hasattr(self.voice, "synthesize_wav"):
                            self.voice.synthesize_wav(text, wf)
                        else:
                            self.voice.synthesize(text, wf)
                    subprocess.run([self.player, out], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    os.unlink(out)
                elif shutil.which("espeak-ng"):
                    subprocess.run(["espeak-ng", "-v", "de" if CFG["language"] == "de" else "en-us", text],
                                   stderr=subprocess.DEVNULL)
            except Exception as e:
                log("ERROR", f"speaking failed: {e}")
            finally:
                if self.mic:
                    time.sleep(0.25)
                    self.mic.drain()
                    self.mic.muted.clear()
