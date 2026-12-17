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


SOURCE_ONLY = not (ROOT / "public").is_dir()   # the public copy has no public/ folder


def test_public_claude_guide_is_added_and_private_one_left_out(tmp_path):
    import importlib.util
    import pytest
    if SOURCE_ONLY:
        pytest.skip("only in the private source")
    spec = importlib.util.spec_from_file_location("make_public", ROOT / "tools" / "make-public.py")
    mp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mp)
    dest = tmp_path / "public"
    mp.build(dest, [("ActOS", "ActOS")])
    guide = (dest / "CLAUDE.md").read_text()
    assert guide == (ROOT / "public" / "CLAUDE.md").read_text()
    assert guide != (ROOT / "CLAUDE.md").read_text()
    assert "cleaned copy" in guide and "never pays" in guide
    assert "—" not in guide


def test_cleaned_reports_are_copied(tmp_path):
    import importlib.util
    import pytest
    if SOURCE_ONLY:
        pytest.skip("only in the private source")
    spec = importlib.util.spec_from_file_location("make_public", ROOT / "tools" / "make-public.py")
    mp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mp)
    dest = tmp_path / "public"
    mp.build(dest, [])
    names = sorted(p.name for p in (ROOT / "public" / "reports").glob("*.txt"))
    assert names and sorted(p.name for p in (dest / "reports").glob("*.txt")) == names
    for name in names:
        text = (dest / "reports" / name).read_text()
        assert "@gmail.com" not in text and "Cleaned for GitHub" in text
