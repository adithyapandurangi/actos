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


def test_nothing_actos_sends_with_every_request_holds_a_confidential_word():
    """7.1: a rule sent to the cloud with every request said "a name like Falcon Studio", so every request
    counted as confidential and the cloud brain was never used. Rules, router examples, tool descriptions and the
    cloud's system prompt must hold no confidential word (the tests set the example project's words)."""
    import importlib
    import json
    import pkgutil
    for pkg in ("engine", "actos"):
        for m in pkgutil.iter_modules([str(ROOT / "app" / pkg)]):
            try:
                importlib.import_module(f"{pkg}.{m.name}")
            except Exception:
                pass
    from engine import brain as B
    from engine import cloud as C
    from engine import tools as T
    assert T.CONFIDENTIAL.search("open Falcon Studio")   # the words are set, so the check below means something
    sent = {
        "rules": "\n".join(B.EXTRA_ACT_RULES),
        "router examples": "\n".join(B.EXTRA_ROUTER_EXAMPLES),
        "tools": json.dumps(C.openai_tools(list(T.REGISTRY)), ensure_ascii=False),
        "cloud system prompt": C.CloudBrain()._system("\n".join(B.EXTRA_ACT_RULES)),
    }
    for where, text in sent.items():
        assert not T.CONFIDENTIAL.search(text), f"{where}: {T.CONFIDENTIAL.search(text)}"


def test_writing_in_an_app_types_into_it():
    from actos import abilities  # noqa: F401
    from engine import brain as B
    rule = next(r for r in B.EXTRA_ACT_RULES if "write in an app" in r)
    assert "type_text" in rule and "write_file only when the user asks for a file" in rule


def _breath(phrase_s=0.8, pause_s=0.3, cmd_s=2.5):
    """Speech, a short pause, more speech: "Okay Nova ... open the text editor and write hello"."""
    rng = np.random.default_rng(1)
    part = lambda s, amp: (rng.standard_normal(int(s * 16000)) * amp).astype(np.int16)
    return np.concatenate([part(0.2, 5), part(phrase_s, 2000), part(pause_s, 20), part(cmd_s, 2000), part(0.3, 5)])


def test_one_breath_wake_hears_the_first_piece_on_its_own():
    w = _wake("okay nova")
    audio = _breath()
    cut = w.head_cut(audio)
    assert 0.9 * 16000 <= cut <= 1.4 * 16000          # at the pause after "Okay Nova"
    w.transcribe = lambda a, primed=True: "Okay Nova." if len(a) < 1.6 * 16000 else "Open the text editor and write hello."
    assert w.head_wake(audio, "Open the text editor and write hello.") == (True, "open the text editor and write hello")


def test_one_breath_wake_drops_a_misheard_phrase_from_the_command():
    w = _wake("okay nova")
    audio = _breath()
    w.transcribe = lambda a, primed=True: "Okay Nova, open the text." if len(a) < 1.6 * 16000 else ""
    assert w.head_wake(audio, "Open over, open the text editor and write hello.") == (True, "open the text editor and write hello")
    w.transcribe = lambda a, primed=True: "Okay Nova." if len(a) < 1.6 * 16000 else ""
    assert w.head_wake(audio, "Open over, open the text editor and write hello.") == (True, "open the text editor and write hello")


def test_one_breath_wake_needs_the_phrase_and_enough_speech():
    w = _wake("okay nova")
    w.transcribe = lambda a, primed=True: "Open the text."
    assert w.head_wake(_breath(), "Open the text editor and write hello.") == (False, "")
    w.transcribe = lambda a, primed=True: "Okay Nova."
    assert w.head_wake(_breath(0.3, 0.1, 0.5), "Okay.") == (False, "")      # under 1.6 s: not checked
    assert w.head_wake(None, "") == (False, "")
