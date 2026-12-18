"""Helpers (6.2): ActOS splits work into several agents that run at the same time.

"Download VS Code, check my email and find the train times to Munich" becomes three helpers working at once
while you keep talking to ActOS. Each helper:
- is its own task: its approvals, the outside material it read and its Stop are its own (engine/tools.task_scope);
- has every tool ActOS has, except paying and starting more helpers;
- follows the same asking rules as ActOS (6.1): it asks only before deleting, unsafe sites or downloads, sending or posting, paying
  and shutting down. Questions come one at a time and say which helper asks;
- shares the screen, keyboard and ActOS's browser with the others one at a time (whoever uses them first keeps
  them until it's done);
- reports in the conversation when it's done. Everything is in the ledger.
At most 4 helpers run at once; more jobs wait for a free place. The brain is shared, so the thinking steps take
turns; downloads, installs, commands and web pages really run side by side."""
import re
import threading
from datetime import datetime

import json

from engine.tools import BEFORE_ACT, CTX, PROMPT_HINTS, REGISTRY, S, TOOL_GROUPS, run_tool, task_scope, tool
from engine.ui import log

MAX_AT_ONCE = 4
MAX_JOBS = 8
PAYMENT_WORDS = re.compile(r"(pay|purchase|checkout|order|bank|transfer|card|wallet|invoice_pay)", re.I)
HELPER_TOOLS_DENIED = {"start_helpers", "stop_helpers", "list_helpers", "create_worker"}
SLOTS = threading.BoundedSemaphore(MAX_AT_ONCE)
HELPERS = []          # this session's helpers, newest last
_LOCK = threading.Lock()
_next_id = [1]
BRAIN = [None]        # function() -> a brain with ask(text, stop); set at start, replaceable in tests


def denied_for_helpers():
    return frozenset(HELPER_TOOLS_DENIED | {n for n in REGISTRY if PAYMENT_WORDS.search(n)})


def split_jobs(jobs):
    """The jobs as a list: given as a list, or as text with one job per line, or separated by ';'."""
    if isinstance(jobs, (list, tuple)):
        parts = [str(j) for j in jobs]
    else:
        parts = re.split(r"\n|;|\s*\d+[.)]\s+", str(jobs or ""))
    out = []
    for p in parts:
        p = re.sub(r"^\s*[-*•]\s*", "", p).strip(" .,")
        if len(p) >= 3 and p.lower() not in (j.lower() for j in out):
            out.append(p)
    return out[:MAX_JOBS]


def _brain():
    if BRAIN[0] is not None:
        return BRAIN[0]()
    from engine.brain import LocalBrain
    return LocalBrain()   # its own brain object (same Ollama), so helpers never share a conversation


FILLER_START = re.compile(r"^\s*((please|kindly|also|and|then|now|can you|could you|would you|tell me|show me|"
                          r"let me know|find out|i want you to|i need you to|go and)\b[\s,]*)+", re.I)


def _name(job):
    words = re.findall(r"[\w'’-]+", FILLER_START.sub("", job) or job)
    return " ".join(words[:4]) or "job"


class Helper:
    def __init__(self, job, group, origin):
        with _LOCK:
            self.id = _next_id[0]
            _next_id[0] += 1
        self.job, self.group, self.origin = job, group, origin
        self.name = _name(job)
        self.status, self.result = "waiting", ""
        self.started = datetime.now().strftime("%H:%M")
        self.stop = threading.Event()
        self.thread = None

    def run(self, report):
        from engine import ledger
        with SLOTS:
            if self.stop.is_set():
                self.status, self.result = "stopped", "stopped before it began"
                report(self)
                return
            self.status = "working"
            log("TASK", f"Helper {self.id} “{self.name}” started: {self.job}")
            ledger.LEDGER.write("helper", action="start", id=self.id, job=self.job)
            with task_scope(untrusted=self.origin, helper=self.name, stop=self.stop, denied_tools=denied_for_helpers(),
                            run_records=[]):
                try:
                    reply = _brain().ask(
                        f"{self.job}\n(You are one of several helpers working at the same time. Do only this job. "
                        "When done, say in one or two sentences what you did or found.)", self.stop)
                    self.status, self.result = "done", (reply or "Done.").strip()
                except Exception as e:
                    stopped = self.stop.is_set() or type(e).__name__ == "Interrupted"
                    self.status = "stopped" if stopped else "failed"
                    self.result = "stopped" if stopped else f"didn't finish: {str(e)[:200]}"
                finally:
                    if CTX.has_hands:
                        from engine.tools import HANDS
                        CTX.has_hands = False
                        HANDS.release()
            ledger.LEDGER.write("helper", action=self.status, id=self.id, result=self.result[:500])
            log("TASK", f"Helper {self.id} “{self.name}”: {self.status}: {self.result[:140]}")
        report(self)


def _tell(text):
    if CTX.notify:
        CTX.notify(text)
    else:
        log("TASK", text)


def start(jobs):
    """Starts one helper per job, now. Returns what to tell the user."""
    jobs = split_jobs(jobs)
    if len(jobs) < 1:
        return "Tell me the jobs, one per line."
    if CTX.helper:
        return "Not done: a helper can't start more helpers."
    origin = CTX.untrusted   # started while an email or web page was in play: the helpers stay careful too
    group = [Helper(j, None, origin) for j in jobs]
    left = {"n": len(group)}

    def report(h):
        _tell(f"Helper “{h.name}”: {h.result}" if h.status == "done" else f"Helper “{h.name}” {h.result}.")
        with _LOCK:
            left["n"] -= 1
            last = left["n"] == 0
        if last and len(group) > 1:
            done = sum(1 for g in group if g.status == "done")
            _tell(f"All {len(group)} helpers have finished: {done} done"
                  + (f", {len(group) - done} not." if done < len(group) else "."))

    with _LOCK:
        HELPERS.extend(group)
        del HELPERS[:-30]
    for h in group:
        h.thread = threading.Thread(target=h.run, args=(report,), daemon=True, name=f"actos-helper-{h.id}")
        h.thread.start()
    waiting = max(0, len(group) - MAX_AT_ONCE)
    names = "; ".join(f"{h.id}: {h.job}" for h in group)
    return (f"Started {len(group)} helper(s) working at the same time: {names}. "
            + (f"{waiting} wait for a free place (at most {MAX_AT_ONCE} at once). " if waiting else "")
            + "Each one reports here when it's done; you can keep talking to me meanwhile.")


def running():
    return [h for h in HELPERS if h.status in ("waiting", "working")]


@tool("start_helpers", "Do several jobs at the same time: start one helper agent per job, working in parallel in the "
      "background, while the user keeps talking. Use it when the user asks for two or more separate things at once "
      "('and meanwhile', 'at the same time', 'in parallel', 'also'), or a long job should not block the conversation. "
      "Each helper reports when done.",
      {"jobs": S("the separate jobs, one per line, each a complete instruction")}, ["jobs"])
def t_start_helpers(jobs):
    return start(jobs)


@tool("list_helpers", "List the helper agents working right now or recently, and what they found.")
def t_list_helpers():
    if not HELPERS:
        return "No helpers yet."
    return "\n".join(f"#{h.id} {h.job} ({h.status}" + (f": {h.result[:150]}" if h.result else "") + ")"
                     for h in HELPERS[-10:])


@tool("stop_helpers", "Stop helper agents: one by its number or words from its job, or all of them.",
      {"match": S("the helper's number or words from its job; empty or 'all' stops all")})
def t_stop_helpers(match=""):
    match = (match or "").strip().lower()
    hits = [h for h in running() if not match or match == "all" or (match.isdigit() and h.id == int(match))
            or (not match.isdigit() and match in h.job.lower())]
    for h in hits:
        h.stop.set()
    return f"Stopping {len(hits)} helper(s)." if hits else "No helper like that is working."


# The router offers these tools whenever a request asks for things at the same time (or names the helpers)
PARALLEL = re.compile(r"\b(at the same time|simultaneous\w*|in parallel|parallel\w*|meanwhile|in the meantime|while you|"
                      r"several (things|jobs)|multiple (things|jobs|agents)|helpers?|agents?|ek saath|saath mein|"
                      r"al mismo tiempo|mientras|a la vez)\b", re.I)
TOOL_GROUPS.append((PARALLEL, ["start_helpers", "list_helpers", "stop_helpers"]))
PROMPT_HINTS.append((PARALLEL, "The user wants several jobs done at the same time: call start_helpers ONCE with every "
                     "job, one per line, each a complete instruction. Don't do the jobs yourself."))


SPLIT = ("Split the user's request into the separate jobs it asks for, to be done at the same time by different "
         "helpers. Each job must be a complete instruction on its own, in the user's words (keep names, places and "
         "files). Reply with JSON only: {\"jobs\": [\"...\", \"...\"]}. If it is really only one job, reply {\"jobs\": []}.")


def split_with_brain(llm, text):
    msg = llm.chat([{"role": "system", "content": SPLIT}, {"role": "user", "content": text}],
                   num_predict=300, temperature=0.1)
    content = (msg or {}).get("content", "")
    m = re.search(r"\{.*\}", content, re.S)
    try:
        jobs = json.loads(m.group(0)).get("jobs", []) if m else []
    except ValueError:
        return []
    return [j for j in split_jobs([str(x) for x in jobs if isinstance(x, (str, int, float))])]


def parallel_first(text, llm, records):
    """6.2: a request that asks for things at the same time is split into jobs, one helper each."""
    if not PARALLEL.search(text or "") or re.search(r"\b(stop|list|show|how are|what are)\b.{0,20}\bhelpers?\b", text, re.I):
        return None
    try:
        jobs = split_with_brain(llm, text)
    except Exception as e:
        log("ERROR", f"splitting into helpers: {str(e)[:120]}")
        return None
    if len(jobs) < 2:
        return None
    out, _ = run_tool("start_helpers", {"jobs": "\n".join(jobs)}, records)
    return out


BEFORE_ACT.append(parallel_first)
