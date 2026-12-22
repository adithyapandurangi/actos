"""Version 7.4: the task list, as the owner asked on 22 Dec 2026. The tick box sits beside the title, "Select all" and
"Delete all" are on the line of "Urgent" and "Later", and the email line is beside the filters (F-44, D11)."""
import json
import re
from pathlib import Path

import pytest

from test_v65 import _window_state

HTML = (Path(__file__).resolve().parents[1] / "app" / "web" / "index.html").read_text(encoding="utf-8")


@pytest.fixture
def window():
    pytest.importorskip("playwright")
    from playwright.sync_api import sync_playwright
    state, posts, answer = _window_state(12), [], {"ok": True}
    state["mail_line"] = "Email checked 23:23 · nothing new"
    for t in state["tasks"][6:]:
        t.update(section="later", group="past", overdue=True)
    state["tasks"][0]["title"] = "Send the signed insurance form back to the health insurance company before the deadline"

    def handle(route):
        url, req = route.request.url, route.request
        if url.split("#")[0].rstrip("/") == "http://localhost:9911":
            return route.fulfill(body=HTML, content_type="text/html")
        if req.method == "POST":
            posts.append((url.split(":9911")[1], json.loads(req.post_data or "{}")))
            return route.fulfill(body=json.dumps(answer), content_type="application/json")
        return route.fulfill(body=json.dumps(state) if url.endswith("/state") else "{}", content_type="application/json")
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as e:
            pytest.skip(f"no browser here: {e}")
        pg = browser.new_page(viewport={"width": 1600, "height": 900}, reduced_motion="reduce")
        pg.set_default_timeout(5000)
        pg.route("**/*", handle)
        pg.goto("http://localhost:9911/#t=x")
        pg.wait_for_selector("#tasks .item")
        yield pg, posts, answer
        browser.close()


def _middle(box):
    return box["y"] + box["height"] / 2


@pytest.mark.parametrize("width,height", [(1920, 1080), (1600, 900), (1280, 720), (1000, 700), (390, 844)])
def test_the_tick_box_is_beside_the_title_at_every_size(window, width, height):
    pg = window[0]
    pg.set_viewport_size({"width": width, "height": height})
    if width <= 860:
        pg.click('[data-page="tasks"]')
    for row in pg.query_selector_all("#tasks .item, #later .item"):
        tick, main, buttons = row.evaluate("""r => ['.sel', '.itemmain', '.ticks'].map(q => {   // all at one moment
            const b = r.querySelector(q).getBoundingClientRect(); return {x: b.x, y: b.y, width: b.width, height: b.height}; })""")
        assert tick["x"] + tick["width"] <= main["x"] and main["x"] + main["width"] <= buttons["x"]
        assert abs(_middle(tick) - _middle(main)) < 3 and abs(_middle(buttons) - _middle(main)) < 3
        assert tick["width"] <= 24
    for name in ("urgent", "later"):
        title, box = pg.evaluate("""n => [`#${n}-head`, `[data-selall="${n}"]`].map(q => {   // both at one moment
            const b = document.querySelector(q).getBoundingClientRect(); return {x: b.x, y: b.y, width: b.width, height: b.height}; })""", name)
        assert abs(_middle(title) - _middle(box)) < 4 and box["x"] > title["x"] + title["width"]
    assert pg.evaluate("document.querySelector('.taskcard').scrollWidth <= document.querySelector('.taskcard').clientWidth")


def test_the_email_line_is_beside_the_filters(window):
    pg = window[0]
    chips, mail = pg.locator("#groupchips").bounding_box(), pg.locator("#mailline").bounding_box()
    assert mail["x"] >= chips["x"] + chips["width"] and abs(_middle(chips) - _middle(mail)) < 3


def test_select_all_then_delete_all_only_touches_its_own_list(window):
    pg, posts, answer = window
    assert pg.is_hidden('[data-del="urgent"]') and pg.is_hidden('[data-del="later"]')
    pg.click('[data-sel="1"]')                                  # one task ticked in Urgent
    assert pg.inner_text('[data-del="urgent"]') == "Delete 1"
    assert pg.evaluate("document.querySelector('[data-selall=\"urgent\"]').indeterminate")
    pg.click('[data-selall="later"]')
    assert pg.inner_text('[data-del="later"]') == "Delete all"
    answer["ids"] = [7, 8, 9, 10, 11, 12]
    pg.click('[data-del="later"]')
    pg.wait_for_selector("#undobar.show span")   # the text, not only the bar
    assert ("/tasks/clear", {"ids": [7, 8, 9, 10, 11, 12]}) in posts
    assert "Deleted 6 tasks." in pg.inner_text("#undobar")
    assert pg.is_checked('[data-sel="1"]')                      # the tick in the other list stays
    pg.click("#undobtn")
    pg.wait_for_timeout(200)
    assert posts[-1][0] == "/tasks/undo_clear"


def test_when_deleting_fails_the_window_says_so_and_offers_no_undo(window):
    pg, _, answer = window
    answer["ok"] = False
    pg.click('[data-selall="urgent"]')
    pg.click('[data-del="urgent"]')
    pg.wait_for_selector("#undobar.show span")   # the text, not only the bar
    assert "Nothing was deleted" in pg.inner_text("#undobar") and pg.is_hidden("#undobtn")
    assert pg.is_checked('[data-sel="1"]') and pg.evaluate("document.querySelector('.item[data-id]').style.opacity") == ""


def test_a_later_group_still_needs_two_taps(window):
    pg, posts, answer = window
    answer["count"] = 6
    pg.click('[data-clear="past"]')
    assert pg.inner_text('[data-clear="past"]') == "Tap again to delete" and not posts
    pg.click('[data-clear="past"]')
    pg.wait_for_selector("#undobar.show span")   # the text, not only the bar
    assert posts == [("/tasks/clear_group", {"group": "past"})] and "Deleted 6 tasks." in pg.inner_text("#undobar")


def _drag(pg, source, target, drop=True):
    pg.locator(source).scroll_into_view_if_needed()
    a, b = pg.locator(source).bounding_box(), pg.locator(target).bounding_box()
    pg.mouse.move(a["x"] + a["width"] / 2, a["y"] + 8)
    pg.mouse.down()
    pg.mouse.move(b["x"] + b["width"] / 2, b["y"] + 12, steps=6)
    if drop:
        pg.mouse.up()


def test_drag_a_task_to_later_and_undo(window):
    pg, posts, _ = window
    _drag(pg, '[data-id="1"] .itemmain', "#later-head")
    pg.wait_for_selector("#undobar.show span")   # the text, not only the bar
    assert posts == [("/tasks/move", {"ids": [1], "section": "later"})]       # moved, and the task was not opened
    assert pg.locator('#later [data-id="1"]').count() == 1 and pg.locator('#tasks [data-id="1"]').count() == 0
    assert "Moved to Later." in pg.inner_text("#undobar")
    pg.click("#undobtn")
    pg.wait_for_timeout(200)
    assert posts[-1][0] == "/tasks/undo_move"
    pg.click('[data-id="2"] .itemmain')                                       # a plain tap still opens a task
    pg.wait_for_timeout(100)
    assert posts[-1] == ("/offer", {"task_id": 2})


def test_ticked_tasks_move_together_and_groups_and_filters_take_drops(window):
    pg, posts, _ = window
    pg.click('[data-sel="7"]'); pg.click('[data-sel="8"]')
    _drag(pg, '[data-id="7"] .itemmain', "#urgent-head")
    pg.wait_for_selector("#undobar.show span")   # the text, not only the bar
    assert posts[-1] == ("/tasks/move", {"ids": [7, 8], "section": "urgent"}) and "Moved 2 tasks to Urgent." in pg.inner_text("#undobar")
    _drag(pg, '[data-id="1"] .itemmain', '#groupchips [data-g="personal"]')   # task 1 is work
    pg.wait_for_timeout(100)
    assert posts[-1] == ("/tasks/move", {"ids": [1], "area": "personal"})
    _drag(pg, '[data-id="2"] .itemmain', '#later [data-group="past"] .grouphead span')
    pg.wait_for_timeout(100)
    assert posts[-1] == ("/tasks/move", {"ids": [2], "section": "later", "group": "past"})


def test_escape_or_the_same_place_moves_nothing(window):
    pg, posts, _ = window
    _drag(pg, '[data-id="1"] .itemmain', "#later-head", drop=False)
    assert pg.locator(".ghost").count() == 1
    pg.wait_for_timeout(1300)                                                 # a refresh doesn't end the drag
    assert pg.locator(".ghost").count() == 1
    pg.keyboard.press("Escape")
    assert pg.locator(".ghost").count() == 0
    pg.mouse.up()
    _drag(pg, '[data-id="1"] .itemmain', "#urgent-head")
    pg.wait_for_timeout(150)
    assert not [x for x in posts if x[0] == "/tasks/move"]


def test_the_keyboard_moves_a_task_too(window):
    pg, posts, _ = window
    pg.focus('[data-id="1"] .grip')
    pg.keyboard.press("Enter")
    pg.wait_for_selector("#undobar.show span")   # the text, not only the bar
    assert posts == [("/tasks/move", {"ids": [1], "section": "later"})]


def test_a_move_that_fails_puts_the_task_back(window):
    pg, _, answer = window
    answer["ok"] = False
    _drag(pg, '[data-id="1"] .itemmain', "#later-head")
    pg.wait_for_selector("#undobar.show span")   # the text, not only the bar
    assert "Nothing was moved" in pg.inner_text("#undobar") and pg.locator('#tasks [data-id="1"]').count() == 1


def test_the_new_colours_are_easy_to_read():
    """Text at least 4.5 to 1 on the solid rows, in both themes; white on every gradient colour of the buttons and Today."""
    look = HTML[HTML.index("7.4: colour and graphics"):HTML.index("</style>")]

    def light(c):
        v = [int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        v = [x / 12.92 if x <= .03928 else ((x + .055) / 1.055) ** 2.4 for x in v]
        return .2126 * v[0] + .7152 * v[1] + .0722 * v[2]

    def ratio(a, b):
        a, b = sorted((light(a), light(b)), reverse=True)
        return (a + .05) / (b + .05)
    blocks = [look[look.index(":root{"):], look[look.index(':root[data-theme="light"]{'):]]
    for block in blocks:
        v = dict(re.findall(r"--([a-z0-9]+):(#[0-9a-f]{6});", block[:block.index("}")]))
        for name in ("muted", "accent", "purple", "warn", "ok", "work", "personal", "hot"):
            assert ratio(v[name], v["solid"]) >= 4.5, name
    today = re.search(r"\.todaycard\{[^}]*\}", look).group(0)
    for c in re.findall(r"#[0-9a-f]{6}", today) + ["#6a3df0", "#b5268f", "#a3258f"]:
        assert ratio(c, "#ffffff") >= 4.5, c


def test_the_graphics_are_quiet_for_screen_readers_and_less_motion():
    assert '<div class="aura" aria-hidden="true">' in HTML
    assert ".aura .rings,.aura .core{animation:none !important}" in HTML
