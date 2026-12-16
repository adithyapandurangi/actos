"""Version 27: words no longer disappear on Ubuntu's quiet laptop microphone."""
import numpy as np

from engine import audio

RATE, FRAME = 16000, 1280


def tone(level, frames=1, freq=220):
    n = FRAME * frames
    t = np.arange(n) / RATE
    return (np.sin(2 * np.pi * freq * t) * level * 1.414).astype(np.int16)


def noise(level, frames=1, seed=0):
    return (np.random.default_rng(seed).normal(0, level, FRAME * frames)).astype(np.int16)


class FakeMic:
    """Plays a prepared recording frame by frame, then silence."""
    def __init__(self, *parts):
        a = np.concatenate(parts)
        self.frames = [a[i:i + FRAME] for i in range(0, len(a) - FRAME + 1, FRAME)]
        self.paused = False

    def drain(self):
        pass

    def get(self, timeout=0.08):
        return self.frames.pop(0) if self.frames else None


def run(mic, **kw):
    # time advances one frame (80 ms) per call, so the test runs instantly
    audio.AMBIENT.clear()   # other tests feed the shared room-noise memory
    clock = {"t": 0.0}
    real = audio.time.time
    audio.time.time = lambda: clock.__setitem__("t", clock["t"] + 0.08) or clock["t"]
    try:
        return audio.record_utterance(mic, **kw)
    finally:
        audio.time.time = real


def test_the_soft_first_syllable_is_kept():
    room = noise(60, 10)
    soft_start = tone(180, 3)          # below the speech threshold, like a soft "h" or "m"
    voice = tone(1500, 10)
    out = run(FakeMic(room, soft_start, voice, noise(60, 30)), wait_for_speech=3, silence_end=1.4)
    assert out is not None
    assert len(out) >= FRAME * (10 + 3)    # the half second before detection is included


def test_a_soft_word_in_the_middle_does_not_end_the_sentence():
    room = noise(60, 10)
    sentence = [tone(1500, 8), tone(400, 10), tone(1500, 8)]   # loud, soft word (0.8 s), loud
    out = run(FakeMic(room, *sentence, noise(60, 30)), wait_for_speech=3, silence_end=0.6)
    assert out is not None and len(out) >= FRAME * 26           # the second loud part was not cut off


def test_speaking_right_away_does_not_raise_the_bar():
    # before: the noise level came from the first 4 frames, which here are already speech
    out = run(FakeMic(tone(900, 6), tone(500, 6), noise(60, 30)), wait_for_speech=3)
    assert out is not None and len(out) >= FRAME * 10


def test_quiet_speech_is_levelled_out_without_clipping():
    quiet = np.concatenate([noise(30, 5), tone(500, 10)])
    out = audio.level_out(quiet)
    loud_part = out[FRAME * 5:]
    assert np.sqrt(np.mean(loud_part.astype(np.float32) ** 2)) > 3000
    assert np.abs(out).max() < 32767
    loud = tone(8000, 5)
    assert np.array_equal(audio.level_out(loud), loud)     # already loud: untouched


def test_the_microphone_test_names_the_problems():
    quiet_with_gaps = []
    for _ in range(12):
        quiet_with_gaps += [tone(600, 3), noise(20, 3)]          # speech that keeps dropping out
    mic = FakeMic(noise(20, 10), *quiet_with_gaps)
    clock = {"t": 0.0}
    real = audio.time.time
    audio.time.time = lambda: clock.__setitem__("t", clock["t"] + 0.08) or clock["t"]
    try:
        r = audio.mic_check(mic, None, seconds=6.0)
    finally:
        audio.time.time = real
    assert not r["ok"] and "quiet" in r["summary"] and "dropouts" in r["summary"], r


def test_a_good_microphone_passes():
    mic = FakeMic(noise(40, 10), tone(3000, 60))
    clock = {"t": 0.0}
    real = audio.time.time
    audio.time.time = lambda: clock.__setitem__("t", clock["t"] + 0.08) or clock["t"]
    try:
        r = audio.mic_check(mic, None, seconds=5.0)
    finally:
        audio.time.time = real
    assert r["ok"] and r["summary"].startswith("Microphone looks good"), r
