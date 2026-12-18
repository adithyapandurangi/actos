#!/usr/bin/env python3
"""Reads and operates the window in front through the desktop's accessibility layer (AT-SPI),
the same layer screen readers use. Every button, field and menu has a name there, so ActOS can
click "Send" without guessing positions on the screen.

  atspi_helper.py list                 controls of the active window, as JSON
  atspi_helper.py elements             6.7: the same with their places on the screen (x, y, width, height)
  atspi_helper.py click NAME           click a button, link, menu item or checkbox
  atspi_helper.py fill FIELD TEXT      put text into a field (empty FIELD = the focused field)

Runs with the system Python (python3-gi and gir1.2-atspi-2.0). Prints JSON.
"""
import json
import sys


def out(**kw):
    print(json.dumps(kw, ensure_ascii=False))
    sys.exit(0)


try:
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi
except (ImportError, ValueError) as e:
    out(error=f"the accessibility library isn't installed ({e})")

CLICKABLE = {"push button", "toggle button", "check box", "radio button", "menu item", "check menu item",
             "radio menu item", "link", "page tab", "list item", "menu", "combo box", "tree item", "icon", "button"}
EDITABLE = {"entry", "text", "password text", "search box", "editbar", "spin button", "paragraph", "document text"}
MAX_NODES = 5000


def role(obj):
    try:
        return obj.get_role_name()
    except Exception:
        return ""


def name(obj):
    try:
        return (obj.get_name() or "").strip()
    except Exception:
        return ""


def visible(obj):
    try:
        states = obj.get_state_set()
        return states.contains(Atspi.StateType.SHOWING) and states.contains(Atspi.StateType.VISIBLE)
    except Exception:
        return False


def active_window():
    desktop = Atspi.get_desktop(0)
    fallback = None
    for i in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(i)
        if app is None:
            continue
        for j in range(app.get_child_count()):
            win = app.get_child_at_index(j)
            if win is None:
                continue
            try:
                if win.get_state_set().contains(Atspi.StateType.ACTIVE):
                    return win
            except Exception:
                continue
            if fallback is None and name(win) and "actos" not in name(win).lower():
                fallback = win
    return fallback


def walk(root):
    stack, seen = [root], 0
    while stack and seen < MAX_NODES:
        obj = stack.pop()
        seen += 1
        yield obj
        try:
            n = obj.get_child_count()
        except Exception:
            continue
        for k in range(min(n, 400) - 1, -1, -1):
            try:
                child = obj.get_child_at_index(k)
            except Exception:
                child = None
            if child is not None:
                stack.append(child)


def label_of(obj):
    """A field's name, or the label that describes it."""
    n = name(obj)
    if n:
        return n
    try:
        for rel in obj.get_relation_set() or []:
            if rel.get_relation_type() == Atspi.RelationType.LABELLED_BY:
                target = rel.get_target(0)
                if target is not None and name(target):
                    return name(target)
    except Exception:
        pass
    return ""


def controls(win):
    items = []
    for obj in walk(win):
        r = role(obj)
        if (r in CLICKABLE or r in EDITABLE) and visible(obj):
            n = label_of(obj)
            if n or r in EDITABLE:
                items.append((obj, r, n or "(unnamed field)"))
    return items


def extents(obj, kind=None):
    """6.7: where a control is: [x, y, width, height], or None. kind is Atspi.CoordType.WINDOW (inside the window,
    which works on Wayland too) or SCREEN (on Wayland GTK 4 gives 0, 0 for everything there)."""
    try:
        comp = obj.get_component_iface()
        if comp is None:
            return None
        r = comp.get_extents(Atspi.CoordType.WINDOW if kind is None else kind)
        if r.width <= 0 or r.height <= 0:
            return None
        return [r.x, r.y, r.width, r.height]
    except Exception:
        return None


def app_name(win):
    try:
        return win.get_application().get_name() or ""
    except Exception:
        return ""


def best_match(items, wanted, roles):
    wanted = wanted.lower().strip()
    candidates = [(o, r, n) for o, r, n in items if r in roles]
    for test in (lambda n: n.lower() == wanted, lambda n: n.lower().startswith(wanted), lambda n: wanted in n.lower()):
        found = [c for c in candidates if test(c[2])]
        if found:
            return found[0]
    return None


def do_click(obj):
    try:
        action = obj.get_action_iface()
    except Exception:
        action = None
    if action is not None and action.get_n_actions() > 0:
        action.do_action(0)
        return True
    try:
        if obj.get_n_actions() > 0:
            obj.do_action(0)
            return True
    except Exception:
        pass
    try:
        sel = obj.get_parent().get_selection_iface()
        if sel is not None:
            sel.select_child(obj.get_index_in_parent())
            return True
    except Exception:
        pass
    return False


def main():
    if len(sys.argv) < 2:
        out(error="usage: list | click NAME | fill FIELD TEXT")
    win = active_window()
    if win is None:
        out(error="no window is open in front (or accessibility is off)")
    title = name(win) or role(win)
    items = controls(win)
    cmd = sys.argv[1]
    if cmd == "list":
        out(window=title, items=[{"role": r, "name": n} for _, r, n in items[:80]])
    if cmd == "elements":
        found = []
        for o, r, n in items[:150]:
            found.append({"role": r, "name": n, "box": extents(o), "screen": extents(o, Atspi.CoordType.SCREEN),
                          "kind": "field" if r in EDITABLE else "control"})
        # screen places are only real when they differ from one control to the next (Wayland gives 0, 0 to all)
        real = len({tuple(f["screen"][:2]) for f in found if f["screen"]}) > 1
        for f in found:
            if not real:
                f["screen"] = None
        out(window=title, app=app_name(win), window_size=(extents(win) or [0, 0, 0, 0])[2:], screen_places=real,
            items=found)
    if cmd == "click":
        target = best_match(items, sys.argv[2], CLICKABLE)
        if not target:
            out(error=f"no button or link called '{sys.argv[2]}' in {title}")
        if not do_click(target[0]):
            out(error=f"'{target[2]}' can't be clicked")
        out(result=f"Clicked {target[2]}")
    if cmd == "fill":
        wanted, text = sys.argv[2], sys.argv[3]
        if wanted:
            target = best_match(items, wanted, EDITABLE)
        else:
            target = next(((o, r, n) for o, r, n in items if r in EDITABLE and
                           o.get_state_set().contains(Atspi.StateType.FOCUSED)), None)
            target = target or next(((o, r, n) for o, r, n in items if r in EDITABLE), None)
        if not target:
            out(error=f"no field called '{wanted}' in {title}" if wanted else f"no text field in {title}")
        obj = target[0]
        try:
            comp = obj.get_component_iface()
            if comp is not None:
                comp.grab_focus()
        except Exception:
            pass
        edit = obj.get_editable_text_iface()
        if edit is None:
            out(error=f"'{target[2]}' can't be typed into")
        edit.set_text_contents(text)
        out(result=f"Entered text into {target[2]}")
    out(error=f"unknown command {cmd}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # never crash ActOS; report instead
        out(error=f"accessibility error: {e}")
