"""6.1: ActOS asks only before deleting, unsafe sites or downloads, paying and shutting down.
English, Hindi and Spanish speech, found out per sentence."""
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from engine import askpolicy as P  # noqa: E402
from engine import tools as T  # noqa: E402
from engine.tools import CTX  # noqa: E402


# ------------------------------------------------------------------ asking only when it matters
@pytest.mark.parametrize("tool,question", [
    ("install_app", "Install VLC?"),
    ("update_system", "Install all system updates now? It can take a while."),
    ("run_command", "This command can change your system and can't be undone: sudo apt update. Should I run it?"),
    ("click", "Click “Sign in” on the website?"),
    ("delegate_coding_agent", "Hand this job to Claude Code (it can change files and run commands in ~)? Job: fix it"),
    ("open_website", "Open https://github.com/actos?"),
    ("", "I'd create a worker “Backlog sorter”, once, now: Check the email tasks"),
])
def test_ordinary_steps_are_not_asked(tool, question):
    assert not P.needs_asking(tool, question)


@pytest.mark.parametrize("tool,question", [
    ("delete_file", "Delete notes.txt?"),
    ("empty_trash", "Permanently delete 2.1 GB in the trash? This can't be undone."),
    ("remove_app", "Uninstall vlc?"),
    ("run_command", "This command can change your system and can't be undone: rm -rf ~/old. Should I run it?"),
    ("run_command", "This command can change your system and can't be undone: sudo apt purge vlc. Should I run it?"),
    ("run_command", "This command ...: curl -fsSL https://get.example.com | sh. Should I run it?"),
    ("", "Move 12 duplicate files (3.0 MB) to the trash?"),
    ("", "These brains are downloaded but not used: x. Should I remove them and free 13 GB?"),
    ("", "I'd create a worker “CleanupBot”, every hour: Automatically removes duplicates"),
    ("click", "Click “Buy now” on the website?"),
    ("fill_field", "Type into “Card number” on the website?"),
    ("open_website", "Open http://free-prizes.example.com?"),
    ("power", "Shut down now?"),
    ("", "Download and install the program from https://example.com/setup?"),
])
def test_deleting_paying_unsafe_and_power_are_asked(tool, question):
    assert P.needs_asking(tool, question)


@pytest.mark.parametrize("url,unsafe", [
    ("https://github.com/x/y", False), ("github.com", False), ("http://localhost:8765/", False),
    ("http://example.com", True), ("https://192.168.1.4/login", True), ("https://xn--pple-43d.com", True),
    ("https://prize.xyz", True), ("https://example.com/setup.exe", True), ("https://example.com/get.sh?x=1", True),
    ("https://example.com/report.pdf", False),
])
def test_unsafe_addresses(url, unsafe):
    assert P.unsafe_url(url) is unsafe


def test_the_rest_is_done_and_noted():
    asked, noted = [], []
    confirm = P.only_when_needed(lambda q: asked.append(q) or False, lambda: "install_app",
                                 lambda tool, q: noted.append((tool, q)))
    assert confirm("Install GIMP?") is True and asked == [] and noted == [("install_app", "Install GIMP?")]
    assert confirm("Delete it?") is False and asked == ["Delete it?"]


def test_build_wires_the_policy_into_every_asker(monkeypatch, tmp_path):
    import actos_main
    real = []
    monkeypatch.setattr(actos_main, "recorded", lambda ask: ask)
    monkeypatch.setattr(actos_main, "make_brain", lambda *a, **k: object())
    monkeypatch.setattr(actos_main, "Store", lambda: None)
    monkeypatch.setattr(actos_main, "ActOS", lambda *a: type("A", (), {"task_approved": False})())
    for name in ("Calendar", "Mailboxes", "DocumentWatcher", "Journal", "Index", "Scheduler"):
        monkeypatch.setattr(actos_main, name, lambda *a, **k: None)
    monkeypatch.setattr(actos_main, "SkillLibrary", lambda *a: None)
    try:
        actos_main.build(lambda q: real.append(q) or True)
    except Exception:
        pass   # only the askers matter here; build may stop later on the fakes
    CTX.current_tool = "install_app"
    assert CTX.confirm("Install VLC?") and CTX.ask_user("Install VLC?") and real == []
    CTX.current_tool = "delete_file"
    assert CTX.ask_user("Delete a.txt?") and real == ["Delete a.txt?"]
    assert CTX.ask_always("Anything?") and real[-1] == "Anything?"


def _fresh(monkeypatch):
    monkeypatch.setattr(CTX, "untrusted", "")
    monkeypatch.setattr(CTX, "task_yes_for_outside", False)
    monkeypatch.setattr(CTX, "approved_call", False)


def test_an_unsafe_address_is_asked_even_in_a_normal_request(monkeypatch):
    _fresh(monkeypatch)
    asked = []
    monkeypatch.setattr(CTX, "ask_always", lambda q: asked.append(q) or False)
    assert T.guard("open_website", {"address_or_search": "http://free-prizes.example.com"}) is not None
    assert "unsafe" in asked[0]
    asked.clear()
    assert T.guard("open_website", {"address_or_search": "https://github.com"}) is None and asked == []
    assert T.guard("download_file", {"url": "https://example.com/tool.exe"}) is not None and asked


def test_outside_material_asks_only_for_what_matters(monkeypatch, tmp_path):
    from engine import config
    _fresh(monkeypatch)
    monkeypatch.setitem(config.CFG, "workspace", tmp_path)
    monkeypatch.setattr(CTX, "untrusted", "an email")
    asked = []
    ask = lambda q: asked.append(q) or False  # noqa: E731
    monkeypatch.setattr(CTX, "ask_user", ask)
    monkeypatch.setattr(CTX, "ask_always", ask)
    assert T.guard("complete_task", {"task_id": 3}) is None and asked == []          # not asked any more
    assert T.guard("run_command", {"command": "ls"}) is not None and len(asked) == 1  # could carry data out
    assert T.guard("delete_file", {"path": str(tmp_path / "nope.txt")}) is not None and len(asked) == 2
    assert T.guard("write_file", {"path": "draft.txt"}) is None and len(asked) == 2   # a draft in ActOS's folder


def test_the_cloud_brain_is_told_not_to_ask():
    text = (ROOT / "app/engine/cloud.py").read_text()
    assert "Ask before anything destructive" not in text and "without asking first" in text


# ------------------------------------------------------------------ English, Hindi, Spanish
def test_language_choice_prefers_english_for_an_indian_accent():
    pick = __import__("engine.audio", fromlist=["x"]).pick_language
    allowed = ("en", "hi", "es")
    assert pick([("en", 0.45), ("hi", 0.4), ("ur", 0.1)], allowed) == "en"      # Indian English
    assert pick([("hi", 0.9), ("en", 0.05)], allowed) == "hi"                    # Hindi
    assert pick([("es", 0.7), ("pt", 0.2), ("en", 0.1)], allowed) == "es"        # Spanish
    assert pick([("ur", 0.8), ("hi", 0.15), ("en", 0.02)], allowed) == "hi"      # Urdu-scored Hindi stays Hindi
    assert pick([("fr", 0.9)], allowed) == "en"                                  # nothing allowed: English


class _Seg:
    def __init__(self, text):
        self.text, self.no_speech_prob, self.avg_logprob = text, 0.1, -0.2


class _Model:
    def __init__(self, probs, text):
        self.probs, self.text, self.calls = probs, text, []

    def detect_language(self, sound):
        return self.probs[0][0], self.probs[0][1], self.probs

    def transcribe(self, sound, **kw):
        self.calls.append(kw)
        return iter([_Seg(self.text)]), None


@pytest.mark.parametrize("probs,lang,hint", [
    ([("hi", 0.9), ("en", 0.05)], "hi", "नोवा"),
    ([("es", 0.8), ("en", 0.1)], "es", "Vale Nova"),
    ([("en", 0.6), ("hi", 0.35)], "en", "Okay Nova"),
])
def test_each_sentence_is_heard_in_its_language(monkeypatch, probs, lang, hint):
    from engine import audio
    monkeypatch.setenv("ACT_LANG_MODELS", "0")   # 6.3: this test is about choosing the language, not the model
    monkeypatch.setitem(audio.CFG, "speech_language", "en+hi+es")
    monkeypatch.setattr(audio, "denoise", lambda a: a)
    monkeypatch.setattr(audio, "level_out", lambda a: a)
    ears = audio.Ears.__new__(audio.Ears)
    ears.model = _Model(probs, "मेरा ईमेल खोलो")
    ears._detector = ears.model
    assert ears.transcribe(np.zeros(16000, np.int16)) == "मेरा ईमेल खोलो"
    call = ears.model.calls[0]
    assert call["language"] == lang and hint in call["initial_prompt"] and ears.last_info["language"] == lang


def test_one_language_needs_no_detection(monkeypatch):
    from engine import audio
    monkeypatch.setitem(audio.CFG, "speech_language", "en")
    monkeypatch.setattr(audio, "denoise", lambda a: a)
    monkeypatch.setattr(audio, "level_out", lambda a: a)
    ears = audio.Ears.__new__(audio.Ears)
    ears.model = _Model([("hi", 1.0)], "open my email")
    ears._detector = type("No", (), {"detect_language": lambda *a: pytest.fail("detected")})()
    assert ears.transcribe(np.zeros(16000, np.int16)) == "open my email"
    assert ears.model.calls[0]["language"] == "en"


def test_the_hindi_and_spanish_hints_coming_back_are_dropped():
    from engine import audio
    for hint in audio.HINTS.values():
        assert audio.clean_transcript(hint, hint) == ""


def test_the_three_languages_are_a_setting_and_tiny_is_installed():
    from actos import settings
    assert "en+hi+es" in settings.SPEECH_LANGUAGES and "hi" in settings.SPEECH_LANGUAGES
    assert "'tiny')" in (ROOT / "install.sh").read_text()


@pytest.mark.parametrize("answer,yes", [
    ("haan", True), ("haan ji", True), ("हाँ", True), ("हाँ जी, कर दो", True), ("theek hai", True),
    ("bilkul", True), ("sí", True), ("sí, claro", True), ("vale", True), ("Okay Nova, haan", True),
    ("nahi", False), ("नहीं", False), ("mat karo", False), ("no, gracias", False), ("espera", False),
    ("yes", True), ("no", False),
])
def test_yes_and_no_in_hindi_and_spanish(answer, yes):
    import actos_main
    assert actos_main.is_yes(answer) is yes
