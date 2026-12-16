"""Version 4.2: the window's markup. Static checks on app/web/index.html (no browser needed)."""
import re
from pathlib import Path

PAGE = (Path(__file__).resolve().parents[1] / "app" / "web" / "index.html").read_text(encoding="utf-8")
SCRIPT = PAGE[PAGE.index("<script>"):PAGE.index("</script>")]
STYLE = PAGE[PAGE.index("<style>"):PAGE.index("</style>")]


def test_no_em_dash_anywhere_in_the_page():
    assert "—" not in PAGE and "&mdash;" not in PAGE and "&#8212;" not in PAGE


def test_task_ticks_are_real_buttons_with_names():
    card = SCRIPT[SCRIPT.index("const card = t =>"):]
    card = card[:card.index("\n")]
    assert '<button type="button" class="tick yes" data-act="done"' in card
    assert '<button type="button" class="tick no" data-act="drop"' in card
    assert 'aria-label="Done: ${esc(t.title)}"' in card
    assert 'aria-label="Not needed: ${esc(t.title)}"' in card
    # the row is no longer a button, so no button sits inside another button
    assert card.split("`")[1].startswith('<div class="item')
    assert 'class="itemmain"' in card and 'data-id="${t.id}"' in card


def test_reduced_motion_is_respected():
    assert "@media (prefers-reduced-motion:reduce)" in STYLE
    assert "prefers-reduced-motion: reduce" in SCRIPT          # glide() and the theme fade check it too
    glide = SCRIPT[SCRIPT.index("function glide("):]
    assert "reduceMotion.matches" in glide[:glide.index("const before")]


def test_phone_tasks_tab():
    assert re.search(r'<button type="button" data-page="tasks" class="phoneonly">Tasks</button>', PAGE)
    assert ".phoneonly{display:none}" in STYLE
    phone = STYLE[STYLE.index("@media (max-width:860px)"):]
    assert ".main.showside .side{display:flex}" in phone
    assert ".main.showside>.col:first-child{display:none}" in phone
    assert 'classList.toggle("showside", tab === "tasks")' in SCRIPT


def test_one_focus_ring_and_no_outline_none_on_fields():
    assert ":focus-visible,input:focus,textarea:focus,select:focus{outline:3px solid var(--accent)" in STYLE
    fields = re.search(r"\ninput,textarea,select\{[^}]*\}", STYLE).group(0)
    assert "outline:none" not in fields


def test_light_theme_contrast_colours_and_solid_primary():
    light = STYLE[STYLE.index(':root[data-theme="light"]{'):]
    light = light[:light.index("}")]
    for value in ("--accent:#1a7566", "--ok:#1a7566", "--warn:#b24521", "--on-accent:#ffffff"):
        assert value in light
    assert ".btn.primary{background:var(--accent);color:var(--on-accent)" in STYLE
    assert ".chip.primary{background:var(--accent);color:var(--on-accent)" in STYLE
    assert "var(--grad)" in STYLE.split(".logo{")[1].split("}")[0]      # the gradient stays on the logo


def test_landmarks_labels_and_live_regions():
    assert '<h1 class="brand">' in PAGE
    assert '<nav class="tabs" id="tabs" aria-label="Main">' in PAGE
    assert '<main class="main" id="main" tabindex="-1">' in PAGE
    assert 'href="#main">Skip to content</a>' in PAGE
    assert 'id="statusText" role="status"' in PAGE
    assert 'id="say"' in PAGE and 'aria-label="Type a message to ActOS"' in PAGE
    assert 'aria-label="6-digit pairing code" autocomplete="one-time-code"' in PAGE
    assert 'id="sr" class="sr" aria-live="polite"' in PAGE
    assert '<div id="undobar" role="status"></div>' in PAGE
    assert 'aria-label="Talk"' in PAGE and 'aria-label="Upload a file"' in PAGE


def test_ids_the_app_relies_on_are_still_there():
    for i in ("app", "pair", "orb", "statusText", "brain", "stopbtn", "themebtn", "tabs", "main", "ucard", "utext",
              "ubtn", "qcard", "qtext", "qdetail", "chips", "chat", "today", "groupchips", "tasks", "later",
              "urgent-head", "later-head", "mini", "talk", "clip", "pick", "say", "send", "next", "listenbtn", "rec",
              "timeline", "snav", "sbody", "about", "pcode", "pbtn", "pres", "micName", "meter", "clock"):
        assert f'id="{i}"' in PAGE, i
