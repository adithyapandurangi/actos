"""6.3: Hindi is heard by a model trained on Hindi; English and Spanish stay on the main model."""
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from engine import audio  # noqa: E402


class _Seg:
    def __init__(self, text):
        self.text, self.no_speech_prob, self.avg_logprob = text, 0.1, -0.2


class _Model:
    def __init__(self, name, probs=None):
        self.name, self.probs, self.calls = name, probs or [("hi", 0.9), ("en", 0.05)], []

    def detect_language(self, sound):
        return self.probs[0][0], self.probs[0][1], self.probs

    def transcribe(self, sound, **kw):
        self.calls.append(kw)
        return iter([_Seg(f"heard by {self.name}")]), None


def _ears(monkeypatch, probs, loaded):
    import faster_whisper
    monkeypatch.setitem(audio.CFG, "speech_language", "en+hi+es")
    monkeypatch.setattr(audio, "denoise", lambda a: a)
    monkeypatch.setattr(audio, "level_out", lambda a: a)

    def fake_model(name, **kw):
        assert kw.get("local_files_only") is True   # never downloads while you talk
        loaded.append(name)
        return _Model(name)
    monkeypatch.setattr(faster_whisper, "WhisperModel", fake_model)
    ears = audio.Ears.__new__(audio.Ears)
    ears.model = _Model("main", probs)
    ears._detector = ears.model
    return ears


def test_hindi_goes_to_the_hindi_model(monkeypatch):
    loaded = []
    ears = _ears(monkeypatch, [("hi", 0.9), ("en", 0.05)], loaded)
    assert ears.transcribe(np.zeros(16000, np.int16)) == "heard by collabora/faster-whisper-small-hindi"
    assert loaded == ["collabora/faster-whisper-small-hindi"]
    ears.transcribe(np.zeros(16000, np.int16))
    assert loaded == ["collabora/faster-whisper-small-hindi"]   # loaded once, then kept


def test_english_and_spanish_stay_on_the_main_model(monkeypatch):
    for probs in ([("en", 0.9)], [("es", 0.9), ("en", 0.05)]):
        loaded = []
        ears = _ears(monkeypatch, probs, loaded)
        assert ears.transcribe(np.zeros(16000, np.int16)) == "heard by main" and loaded == []


def test_missing_hindi_model_falls_back_and_says_so_once(monkeypatch):
    import faster_whisper
    ears = _ears(monkeypatch, [("hi", 0.9)], [])
    monkeypatch.setattr(faster_whisper, "WhisperModel", lambda *a, **k: (_ for _ in ()).throw(OSError("not here")))
    said = []
    monkeypatch.setattr("engine.ui.log", lambda kind, text: said.append(text))
    assert ears.transcribe(np.zeros(16000, np.int16)) == "heard by main"
    ears.transcribe(np.zeros(16000, np.int16))
    assert len([s for s in said if "speech model for hi" in s]) == 1


def test_the_hindi_model_leaves_memory_after_five_quiet_minutes(monkeypatch):
    loaded = []
    ears = _ears(monkeypatch, [("hi", 0.9)], loaded)
    ears.model_for("hi")
    ears.drop_idle(now=ears._lang_used["hi"] + 299)
    assert "hi" in ears._lang_models
    ears.drop_idle(now=ears._lang_used["hi"] + 301)
    assert "hi" not in ears._lang_models


def test_language_models_can_be_turned_off(monkeypatch):
    loaded = []
    ears = _ears(monkeypatch, [("hi", 0.9)], loaded)
    monkeypatch.setenv("ACT_LANG_MODELS", "0")
    assert ears.transcribe(np.zeros(16000, np.int16)) == "heard by main" and loaded == []


def test_installer_gets_the_hindi_model_without_failing_the_install():
    text = (ROOT / "install.sh").read_text()
    line = next(l for l in text.splitlines() if "faster-whisper-small-hindi" in l and "WhisperModel(" in l)
    assert line.rstrip().endswith("\\")
    assert "|| echo \"The Hindi speech model couldn't be downloaded" in text
