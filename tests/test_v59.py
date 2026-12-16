"""Version 5.9: the new look. Only styles changed; these checks keep it that way and keep it usable."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = (ROOT / "app" / "web" / "index.html").read_text(encoding="utf-8")
STYLE = PAGE[PAGE.index("<style>"):PAGE.index("</style>")]
LOOK = STYLE[STYLE.index("5.9: the new look"):]


def test_new_look_is_one_layer_after_the_old_styles():
    assert STYLE.count("5.9: the new look") == 1
    assert ":root[data-theme=\"light\"]" in LOOK          # both themes are designed
    for part in (".top", ".card", ".question", ".msg.you", ".item", ".composer", ".talk", ".snav"):
        assert part in LOOK, part


def test_new_look_respects_less_motion():
    reduced = LOOK[LOOK.index("@media (prefers-reduced-motion:reduce)"):]
    assert ".talk.live{animation:none}" in reduced and "transform:none" in reduced


def test_logo_is_the_actos_tick_and_hidden_from_screen_readers():
    logos = re.findall(r'<(?:span|div) class="logo" aria-hidden="true"[^>]*>(.*?)</(?:span|div)>', PAGE)
    assert len(logos) == 3 and all("M39 63.5 L56.5 81 L90 46.5" in l for l in logos)
    assert ">A</span>" not in PAGE and ">A</div>" not in PAGE


def test_narrow_screens_never_scroll_sideways():
    assert ".app{grid-template-columns:minmax(0,1fr)}" in LOOK
    assert ".top,.composer,.main{min-width:0}" in LOOK


def test_focus_stays_visible():
    assert ":focus-visible{outline-color:var(--purple)}" in LOOK
    assert "box-shadow:0 0 0 4px" in LOOK[LOOK.index("input:focus,textarea:focus,select:focus"):][:200]


def test_starting_screen_uses_the_same_logo():
    win = (ROOT / "app" / "window.py").read_text()
    assert "M39 63.5 L56.5 81 L90 46.5" in win and '">A</div>' not in win


def test_filter_chips_keep_their_height_when_lists_are_empty():
    assert ".groupchips{gap:8px;align-self:start;align-items:center}" in LOOK and ".taskcols{align-content:start}" in LOOK
