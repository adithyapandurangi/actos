"""7.1: the wake recognizer is primed with the wake phrase itself ("Okay Nova."), not "The assistant is called Nova."
Found on the owner's real voice: "Okay Nova" came out as "Open over" and "Okay, no word"."""
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))


def _wake(phrase):
    from engine.audio import WakePhrase
    w = WakePhrase.__new__(WakePhrase)
    w._fixed = phrase
    w.set_phrase(phrase)
    return w


def test_prime_is_the_phrase_as_said():
    assert _wake("okay nova").prime() == "Okay Nova."
    assert _wake("hey actos").prime() == "Hey ActOS."
    assert _wake("hey jarvis").prime() == "Hey Jarvis."


def test_transcribe_uses_the_phrase_and_unprimed_stays_unprimed():
    w = _wake("okay nova")
    calls = []

    class Seg:
        text = " Okay Nova, open Firefox."

    class Model:
        def transcribe(self, x, **kw):
            calls.append(kw)
            return [Seg()], None

    w.model = Model()
    audio = (np.sin(np.arange(16000) / 5) * 3000).astype(np.int16)
    assert w.transcribe(audio) == "Okay Nova, open Firefox."
    assert calls[-1]["initial_prompt"] == "Okay Nova."
    w.transcribe(audio, primed=False)
    assert calls[-1]["initial_prompt"] is None
    assert w.match(w.transcribe(audio)) == (True, "open firefox")


def test_the_old_priming_sentence_is_gone():
    src = (ROOT / "app" / "engine" / "audio.py").read_text()
    assert 'initial_prompt=f"The assistant is called' not in src


def test_tests_never_show_real_desktop_notices():
    """The email tests used to pop "New task from email" notices for made-up emails on the real desktop."""
    import subprocess
    from actos import core
    calls = []
    real_popen = subprocess.Popen
    subprocess.Popen = lambda *a, **k: calls.append(a)
    try:
        core.notify_desktop("New task from email", "Pay invoice 42 (from Anna Weber)")
    finally:
        subprocess.Popen = real_popen
    assert calls == []
    import conftest
    assert ("New task from email", "Pay invoice 42 (from Anna Weber)") in conftest.DESKTOP_NOTICES
