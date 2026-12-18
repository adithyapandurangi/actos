"""Version 3.9: ActOS hands a big job to a coding agent on this laptop.

"Hey ActOS, ask Claude Code to tidy up my scripts folder" runs Claude Code without a window (claude -p) in that
folder and reads its answer back. When Claude is at its usage limit (or not set up), Antigravity's agent (agy -p)
does the job instead. The rules:
- ActOS asks once per kind of action (remembered); a job steered by an email or web page is asked every task.
- The agents never pay, order or enter card or bank details (they're told so, and ActOS's own tools refuse it).
- Confidential projects (ACT_CONFIDENTIAL_WORDS, rule 6) never go to a cloud agent: their folders and requests about
  their design are refused here.
- The Stop button ends a running job.
"""
import json
from datetime import datetime
import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path

from engine.config import HOME
from engine.tools import CONFIDENTIAL, CTX, S, confidential_dirs, tool
from engine.ui import log

from .abilities import confirm as _remembering_confirm

TIMEOUT_S = 45 * 60
EXTRA_PATHS = [HOME / ".local" / "bin"]
NO_PAY = ("Rules from the user: never pay, order, buy or enter card or bank details; if the job needs that, stop and "
          "say so. Finish with a short plain summary of what you did and anything the user must do.")
# Claude Code tools the delegated job may use without asking (the user approved the job once through ActOS)
CLAUDE_TOOLS = "Bash,Read,Edit,Write,Glob,Grep,WebFetch,WebSearch"

# when one agent can't do it now, the next one tries
LIMIT = re.compile(r"usage limit|limit (?:reached|exceeded)|rate.?limit|quota|credit balance|too many requests|\b429\b|"
                   r"resource.?exhausted|out of (?:credits|usage)", re.I)
NOT_SET_UP = re.compile(r"not logged in|please (?:log ?in|sign ?in)|/login|authenticat|unauthori[sz]ed|no api key|"
                        r"invalid api key", re.I)
# rule 6: a confidential project's design data stays on this laptop
DESIGN = re.compile(r"\b(design|geometry|channels?|dimensions?|spec|panel|manifold|depth|width|flow regime|cfd)\b", re.I)


def _find(binary):
    path = os.pathsep.join([os.environ.get("PATH", "")] + [str(p) for p in EXTRA_PATHS])
    return shutil.which(binary, path=path)


AGENTS = [("Claude Code", "claude"), ("Antigravity", "agy")]


# 4.2: places the agent may never read or change (rule 6: confidential projects stay here; and ActOS's own secrets)
DENIED_PLACES = ["~/.actos", "~/.ssh", "~/.config/actos-release", "/etc/actos"]


def denied_places():
    """5.6: the fixed places plus the confidential projects' folders (ACT_CONFIDENTIAL_DIRS)."""
    home = str(HOME)
    extra = ["~" + d[len(home):] if d.startswith(home) else d for d in confidential_dirs()]
    return extra + DENIED_PLACES


def claude_deny():
    return ",".join(f"{tool}({place}/**)" for place in denied_places() for tool in ("Read", "Edit", "Write"))


def confirm(question):
    """4.2: handing a job to a coding agent is asked every time; a remembered yes doesn't count."""
    ask = CTX.ask_user
    return bool(ask(question)) if ask else _remembering_confirm(question)


def _command(binary_name, exe, task):
    if binary_name == "claude":
        return [exe, "-p", task, "--output-format", "json", "--permission-mode", "acceptEdits",
                "--allowedTools", CLAUDE_TOOLS, "--disallowedTools", claude_deny(), "--append-system-prompt", NO_PAY]
    return [exe, "-p", f"{task}\n\n{NO_PAY}", "--output-format", "json", "--dangerously-skip-permissions"]


def _stopped():
    return CTX.stop is not None and CTX.stop.is_set()


# an agent that isn't signed in waits for a sign-in code instead of failing: seen as soon as it asks
WANTS_LOGIN = re.compile(r"authori[sz]ation code|paste the code|visit this url|open this url|sign in at|log ?in at|"
                         r"authentication (?:failed|required)", re.I)


def _run(cmd, folder, timeout=TIMEOUT_S):
    """Runs the agent; returns (exit code or None when it ended early, output text, why it ended early:
    "stopped", "timeout", "login" or "")."""
    import threading
    p = subprocess.Popen(cmd, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, errors="replace", start_new_session=True)
    lines = []
    reader = threading.Thread(target=lambda: lines.extend(iter(p.stdout.readline, "")), daemon=True)
    reader.start()
    end = time.time() + timeout
    why = ""
    while p.poll() is None:
        time.sleep(0.3)
        why = ("stopped" if _stopped() else "timeout" if time.time() > end else
               "login" if WANTS_LOGIN.search("".join(lines[-20:])) else "")
        if why:
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(p.pid, sig)
                except OSError:
                    pass
                try:
                    p.wait(timeout=5)
                    break
                except subprocess.TimeoutExpired:
                    continue
            break
    reader.join(timeout=5)
    out = "".join(lines)
    return (None if why else p.returncode), out, why


def _answer(out):
    """The agent's final answer from its JSON output (or the plain text). Returns (text, is_error)."""
    text = (out or "").strip()
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict):
            ans = d.get("result") or d.get("response") or d.get("text") or d.get("message") or ""
            return str(ans).strip(), bool(d.get("is_error") or d.get("error"))
    try:
        d = json.loads(text)
        if isinstance(d, dict):
            ans = d.get("result") or d.get("response") or d.get("text") or ""
            return str(ans).strip(), bool(d.get("is_error") or d.get("error"))
    except ValueError:
        pass
    return text, False


def confidential(task, folder):
    """Rule 6: a confidential project's design data (its folders, or a request about its design) stays here."""
    if CONFIDENTIAL.search(str(folder)):   # any folder of it: its runs, specs, imported designs, the unpacked app
        return True
    for d in confidential_dirs():
        if os.path.realpath(str(folder)).startswith(os.path.realpath(d)):
            log("CLOUD", f"Confidential folder matched: {d}")   # 6.5: local log only
            return True
    return bool(CONFIDENTIAL.search(task) and DESIGN.search(task))


@tool("delegate_coding_agent", "Hand a big job to a coding agent on this laptop: Claude Code, or Antigravity when "
      "Claude has reached its usage limit. Use it when the user asks for Claude Code, Claude, Antigravity or a coding "
      "agent, or for a large multi-step job on files or code (write or fix a program or script, tidy up a project, "
      "research and write a report into a folder). It works in the given folder, can change files and run commands "
      "there, and returns its summary. Asks first.",
      {"task": S("the job, in the user's words, with every detail the agent needs"),
       "folder": S("the folder to work in, like ~/Projects/site (default: the home folder)")}, ["task"])
def t_delegate_coding_agent(task, folder=""):
    task = (task or "").strip()
    if not task:
        return "Not done: say what the job is."
    if not (folder and folder.strip()):
        # 4.2: no folder named: the agent gets a new folder of its own, never the whole home folder
        where = HOME / "Documents" / "agent-jobs" / datetime.now().strftime("%Y-%m-%d-%H%M")
        where.mkdir(parents=True, exist_ok=True)
    else:
        where = Path(os.path.expanduser(folder.strip().strip('"').strip("'"))).resolve()
    if where == HOME.resolve() or where == Path("/"):
        return "Not done: the agent needs a project folder, not the whole home folder. Say which folder to use."
    if not where.is_dir():
        return f"Not done: the folder {where} doesn't exist."
    if confidential(task, where):
        return (f"Not done: {CONFIDENTIAL.label(task + ' ' + str(where))} design details stay on this laptop, so I won't send them to a cloud agent. "
                "I can do it with my local brain instead.")
    agents = [(name, b, _find(b)) for name, b in AGENTS]
    ready = [(name, b, exe) for name, b, exe in agents if exe]
    if not ready:
        return "Not done: neither Claude Code nor Antigravity is installed on this laptop."
    first = ready[0][0]
    shown = str(where).replace(str(HOME), "~")
    if not confirm(f"Hand this job to {first} (it can change files and run commands in {shown})? Job: {task[:1500]}"):
        return "The user did not approve handing the job to a coding agent."
    notes = []
    for name, b, exe in ready:
        log("TASK", f"{name} is working on: {task[:120]}")
        code, out, why = _run(_command(b, exe, task), where)
        if why == "stopped":
            return f"Stopped. {name} had not finished the job."
        if why == "timeout":
            return f"{name} took longer than {TIMEOUT_S // 60} minutes, so I stopped it. Part of the job may be done."
        if why == "login":
            notes.append(f"{name} is not signed in (run {b} once in a terminal to sign in)")
            log("CLOUD", f"{name} asked for a sign-in; trying the next agent")
            continue
        answer, is_error = _answer(out)
        failed = code != 0 or is_error
        if failed and (LIMIT.search(out) or NOT_SET_UP.search(out)):
            reason = "at its usage limit" if LIMIT.search(out) else "not signed in"
            notes.append(f"{name} is {reason}")
            log("CLOUD", f"{name} {reason}; trying the next agent")
            continue
        if failed:
            return f"{name} couldn't do it: {(answer or out).strip()[-400:] or f'exit code {code}'}"
        head = (". ".join(notes) + f", so {name} did it. ") if notes else ""
        return f"{head}{name} finished. {answer[:1500] or 'It gave no summary.'}"
    return "Not done: " + ", and ".join(notes) + ". Try again later."
