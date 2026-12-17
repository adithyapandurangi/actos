"""6.4: the banner and the panel name the wake phrase that is really in use ("Okay Nova", not "Hey Jarvis")."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from engine import config, ui  # noqa: E402


def test_phrase_engine_shows_the_phrase(monkeypatch):
    monkeypatch.setitem(config.CFG, "wake_engine", "phrase")
    monkeypatch.setitem(config.CFG, "wake_phrase", "okay nova")
    assert config.wake_display() == "Okay Nova"
    monkeypatch.setitem(config.CFG, "wake_phrase", "hey actos")
    assert config.wake_display() == "Hey ActOS"


def test_openwakeword_engine_shows_the_model_name(monkeypatch):
    monkeypatch.setitem(config.CFG, "wake_engine", "openwakeword")
    monkeypatch.setitem(config.CFG, "wake_word", "hey_jarvis")
    assert config.wake_display() == "Hey Jarvis"


def test_banner_prints_the_phrase(monkeypatch):
    monkeypatch.setitem(config.CFG, "wake_engine", "phrase")
    monkeypatch.setitem(config.CFG, "wake_phrase", "okay nova")
    with ui.console.capture() as cap:
        ui.banner(config.wake_display(), "test brain")
    out = cap.get()
    assert "Okay Nova" in out and "Jarvis" not in out


def test_startup_and_panel_use_the_helper():
    main = (ROOT / "app" / "actos_main.py").read_text()
    core = (ROOT / "app" / "actos" / "core.py").read_text()
    assert 'banner(CFG["wake_word"]' not in main and main.count("banner(wake_display()") == 2
    assert '"wake_word": wake_display()' in core
