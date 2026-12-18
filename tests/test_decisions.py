"""ACTOS-SPEC.md section 3: one test per owner decision, named test_dNN_... A commit that breaks one is refused.
Started in 7.2 with the decisions changed or added that day; the others follow when TASKS.md asks for them."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))


def test_d2_memory_never_blocks_only_the_request_or_a_confidential_folder_does(monkeypatch):
    from engine import cloud
    from engine import tools as T
    from engine.tools import CTX
    CTX.confidential = False
    h = cloud.HybridBrain.__new__(cloud.HybridBrain)
    CTX.rag = type("R", (), {"search": lambda s, q, k=6, kinds=None: [("Falcon notes", {"source": "/x/Falcon/a.pdf"}, 0.9)]})()
    try:
        assert h.confidential("plan my week") is False
        assert h.confidential("check the Falcon panel")
    finally:
        CTX.rag = None
        CTX.confidential = False
    assert T.leave_out_confidential("a\nFalcon b\nc") == "a\n(left out: confidential)\nc"
    assert "Falcon" not in (ROOT / "app" / "actos" / "software.py").read_text().split("EXTRA_ACT_RULES")[-1]


def test_d20_listening_goes_on_until_20_seconds_of_silence(monkeypatch):
    from engine import config
    assert config.LISTEN_AT_LEAST >= 20 and config.CFG["follow_up_seconds"] >= 20
    # an old, shorter setting (ACT_FOLLOW_UP=6 was on the laptop) can't bring it under 20 s
    assert 'max(LISTEN_AT_LEAST, float(_env("FOLLOW_UP"' in (ROOT / "app" / "engine" / "config.py").read_text()
    main = (ROOT / "app" / "actos_main.py").read_text()
    assert 'wait = 9 if app.pending else CFG["follow_up_seconds"]' in main


def test_d20_wake_phrase_default_is_hey_nova():
    src = (ROOT / "app" / "engine" / "config.py").read_text()
    assert '_env("WAKE_PHRASE", "hey nova")' in src
