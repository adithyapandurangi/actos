"""The screen: a live, thread-safe log of everything the OS hears, thinks and does."""
import re
import threading
from datetime import datetime

from rich.console import Console

from .config import CFG
from rich.panel import Panel
from rich.text import Text

console = Console(highlight=False)
_lock = threading.RLock()

STYLES = {
    "SYSTEM": "bold #93A1BA",
    "WAKE":   "bold #B9A7FF",
    "HEARD":  "bold #E8ECF4",
    "ROUTE":  "bold #93A1BA",
    "THINK":  "bold #93A1BA",
    "PLAN":   "bold #B9A7FF",
    "STEP":   "bold #7FD1C7",
    "TOOL":   "bold #7FD1C7",
    "RESULT": "#7FD1C7",
    "SEARCH": "bold #7FD1C7",
    "SKILL":  "bold #F4C9E8",
    "LEARN":  "bold #F4C9E8",
    "UNDO":   "bold #F4C9E8",
    "TIMER":  "bold #B9A7FF",
    "STOP":   "bold #F08F72",
    "SAY":    "bold #F4C9E8",
    "ASK":    "bold #F4C9E8",
    "TASK":   "bold #B9A7FF",
    "MAIL":   "bold #7FD1C7",
    "CAL":    "bold #7FD1C7",
    "DOC":    "bold #7FD1C7",
    "ERROR":  "bold #F08F72",
}


def _stamp():
    return datetime.now().strftime("%H:%M:%S")


# Internal details, only shown when ACT_SHOW_DETAILS=1
DETAIL_KINDS = {"THINK", "ROUTE", "PLAN", "STEP", "SKILL", "LEARN", "MEMORY", "INDEX"}


LISTENERS = []  # functions(kind, message), e.g. the activity feed on the home screen


# 4.2: the private calendar link carries a secret token; it never reaches a log, the activity feed or a report
SECRET_LINKS = re.compile(r"private-[^/\s'\"<>]+|(?:https?|webcal)://[^\s'\"<>]*\.ics[^\s'\"<>]*|"
                          r"(?:https?|webcal)://[^\s'\"<>]*calendar/ical/[^\s'\"<>]*", re.I)


def redact(text):
    return SECRET_LINKS.sub("[calendar link hidden]", str(text))


def log(kind, message):
    message = redact(message)
    for listener in LISTENERS:
        try:
            listener(kind, str(message))
        except Exception:
            pass
    if kind in DETAIL_KINDS and not CFG["show_details"]:
        return
    line = Text()
    line.append(f"{_stamp()}  ", style="#5D6B85")
    line.append(f"{kind:<7}", style=STYLES.get(kind, "bold"))
    line.append(" " + str(message))
    with _lock:
        console.print(line)


def show_plan(goal, steps, title="PLAN"):
    if not CFG["show_details"]:
        return
    body = Text()
    body.append(goal + "\n", style="bold #E8ECF4")
    for i, step in enumerate(steps, 1):
        body.append(f"\n{i}. ", style="#B9A7FF")
        body.append(step.get("say") or step.get("tool", ""), style="#E8ECF4")
        body.append(f"   {step.get('tool', '')}", style="#5D6B85")
    with _lock:
        console.print(Panel(body, title=title, title_align="left", border_style="#243652"))


class ThinkStream:
    """Prints the model's reasoning live, dimmed, so the user can watch it think."""
    MAX_CHARS = 1500

    def __init__(self):
        self.started = False
        self.shown = 0

    def write(self, chunk):
        if not CFG["show_details"] or self.shown >= self.MAX_CHARS:
            return
        text = chunk.replace("\n", " ")
        text = text[: self.MAX_CHARS - self.shown]
        self.shown += len(text)
        with _lock:
            if not self.started:
                self.started = True
                head = Text()
                head.append(f"{_stamp()}  ", style="#5D6B85")
                head.append(f"{'THINK':<7} ", style=STYLES["THINK"])
                console.print(head, end="")
            console.print(text, end="", style="#5D6B85", soft_wrap=True)
            if self.shown >= self.MAX_CHARS:
                console.print(" …", end="", style="#5D6B85")

    def end(self):
        if self.started:
            with _lock:
                console.print()


def banner(wake_word, brain_label, name="ActOS", tagline="your proactive assistant"):
    with _lock:
        console.clear()
        console.print(Panel.fit(
            Text.assemble((name, "bold #B9A7FF"), (f"   {tagline}\n", "#93A1BA"),
                          (f"Brain: {brain_label}\n", "#93A1BA"),
                          (f"Say “{wake_word.replace('_', ' ').title()}” to start. Say it again during a task to stop. "
                           "Every action appears below.", "#E8ECF4")),
            border_style="#243652"))


def ask_input(prompt):
    return console.input(prompt)
