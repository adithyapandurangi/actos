"""The brain shared by every OS built on this engine.

A small local model can't hold a long task in its head, so the work is split:

  route    one quick decision: answer, act, plan, or reuse a learned skill
  act      simple requests: normal tool calling, at most a few rounds
  plan     complex requests: the model (optionally reasoning first) writes a
           step list in a fixed JSON format, shown on screen as a checklist
  execute  the steps run one by one; outputs pass between steps as {{stepN}};
           text-writing steps (compose) get a fresh, focused model call
  repair   if a step fails, the model rewrites only the remaining steps
  learn    a successful plan is generalized into a skill with {{params}},
           so next time the same kind of task runs without planning
"""
import contextlib
import json
import re
import threading
from datetime import datetime

import requests

from . import memguard
from .config import is_big, CFG, OS_NAME, choose_context, quiet_night
from .tools import CTX, REGISTRY, openai_tools, anthropic_tools, run_tool, select_tools, signatures
from .ui import ThinkStream, log, show_plan

THINK_TAGS = re.compile(r"<think>.*?</think>", re.S)


def strip_thinking(text):
    """Remove the model's reasoning from a reply, also when only the closing tag is present
    (some Qwen3 versions write their reasoning, then </think>, then the answer)."""
    text = THINK_TAGS.sub("", text or "")
    if "</think>" in text:
        text = text.rsplit("</think>", 1)[1]
    if "<think>" in text:
        text = text.split("<think>", 1)[0]
    return text.strip()
REF = re.compile(r"\{\{\s*(step\d+|[a-zA-Z_]\w*)\s*\}\}")
MAX_STEPS = 8


def lang_name():
    return "German" if CFG["language"] == "de" else "English"


def now_text():
    return datetime.now().strftime("%A %d %B %Y, %H:%M")


# ------------------------------------------------------------------ local model client
class ThinkUnsupported(Exception):
    pass


def tokens(text):
    """A cautious estimate: about 3.5 characters per token for English and German."""
    return int(len(text) / 3.5) + 4


def fit_messages(messages, tools, num_ctx, reserve):
    """Keep a request inside the model's working memory ourselves, instead of letting the engine silently
    cut the beginning (which removes the instructions and the conversation first). Shortens long tool
    results, then drops the oldest conversation turns; the instructions and the newest request always stay."""
    budget = num_ctx - reserve - tokens(json.dumps(tools or [])) - 150
    msgs = [dict(m) for m in messages]

    def total():
        return sum(tokens(str(m.get("content") or "")) + tokens(json.dumps(m.get("tool_calls", ""))) for m in msgs)
    for limit in (2500, 1500, 800, 400):  # long results (web pages, emails) shrink first
        if total() <= budget:
            break
        for m in msgs:
            if m["role"] == "tool" and len(m["content"]) > limit:
                m["content"] = m["content"][:limit] + " …(shortened)"
    while total() > budget and len(msgs) > 3:
        drop = next((i for i in range(1, len(msgs) - 1) if msgs[i]["role"] in ("user", "assistant")
                     and not msgs[i].get("tool_calls")), None)  # the oldest plain conversation turn
        if drop is None:
            break
        msgs.pop(drop)
    return msgs


class Ollama:
    def __init__(self, model=None):
        self.url = CFG["ollama_url"]
        self.model = model or CFG["local_model"]
        self.num_ctx = choose_context(self.model)
        self.think_ok = True

    def chat(self, messages, tools=None, fmt=None, think=False, stream_thinking=False,
             num_predict=1024, temperature=0.2):
        big = is_big(self.model)
        body = {"model": self.model, "messages": messages, "stream": bool(stream_thinking),
                # 4.2: a big brain used to stay for 4 hours and filled the memory: now 10 minutes (ACT_KEEP_ALIVE_LARGE)
                "keep_alive": CFG["keep_alive_large"] if big else CFG["keep_alive"],
                "options": {"temperature": temperature, "num_ctx": self.num_ctx, "num_predict": num_predict}}
        if tools:
            body["tools"] = tools
        if fmt:
            body["format"] = fmt
        if "gpt-oss" in self.model:
            body["think"] = "medium" if think else "low"  # gpt-oss always reasons a little; "low" keeps it quick
        elif "inkling" in self.model.lower():
            # Inkling can get stuck in long reasoning loops: keep its thinking off, cap every answer, and discourage
            # repeating itself (its model card warns about this)
            body["think"] = bool(think)
            body["options"]["num_predict"] = min(num_predict, 900)
            body["options"]["repeat_penalty"] = 1.1
        elif self.think_ok:
            body["think"] = bool(think)
        try:
            return self._send(body, stream_thinking)
        except ThinkUnsupported:
            self.think_ok = False
            body.pop("think", None)
            return self._send(body, stream_thinking)

    def _send(self, body, stream):
        with memguard.busy(self.model):   # 4.2: the memory guard never unloads a brain that is answering
            return self._send_inner(body, stream)

    def _send_inner(self, body, stream):
        r = requests.post(self.url + "/api/chat", json=body, timeout=600, stream=stream)
        if r.status_code == 400 and "think" in r.text.lower() and "think" in body:
            raise ThinkUnsupported()
        if r.status_code >= 400 and re.search(r"architecture|error loading model|unable to load|failed to load|"
                                              r"not supported|does not support tools|model requires more system memory", r.text, re.I):
            raise ModelBroken(r.text[:200])
        r.raise_for_status()
        if not stream:
            msg = r.json()["message"]
            msg["content"] = strip_thinking(msg.get("content"))
            return msg
        msg = {"role": "assistant", "content": "", "thinking": ""}
        shown = ThinkStream()
        for line in r.iter_lines():
            if not line:
                continue
            chunk = json.loads(line)
            m = chunk.get("message", {})
            if m.get("thinking"):
                msg["thinking"] += m["thinking"]
                shown.write(m["thinking"])
            if m.get("content"):
                msg["content"] += m["content"]
            if m.get("tool_calls"):
                msg.setdefault("tool_calls", []).extend(m["tool_calls"])
            if chunk.get("done"):
                break
        shown.end()
        msg["content"] = strip_thinking(msg["content"])
        return msg

    def json(self, system, user, schema, think=False, stream_thinking=False, num_predict=1200):
        msg = self.chat([{"role": "system", "content": system}, {"role": "user", "content": user}],
                        fmt=schema, think=think, stream_thinking=stream_thinking, num_predict=num_predict,
                        temperature=0.1)
        text = msg.get("content", "").strip()
        if text.startswith("```"):
            text = text.strip("`").split("\n", 1)[-1]
        return json.loads(text)


# ------------------------------------------------------------------ prompts
ROUTER_PROMPT = """You are the router of OSNAME, a voice-controlled operating system. Decide how to handle the user's newest request. Reply with JSON only.

Modes:
- "answer": small talk, opinions, or general knowledge that needs nothing from the device. Put the spoken reply in "answer" (one short sentence, in LANG).
- "act": one simple action or question about the device, files, memory, reminders or undo, needing one or two tools.
- "plan": a task with three or more steps or several different tools, for example find something, read it, write something new from it, then open or save it.
- "skill": the request is the same kind of task as one of the learned skills below. Put the skill name in "skill" and the values for all its parameters in "skill_args".

Learned skills:
SKILLS

What you remember about the user:
MEMORY

Recent conversation:
RECENT

Examples:
"how are you" -> {"mode":"answer","answer":"I'm doing well, thanks. What can I do for you?"}
"open the browser" -> {"mode":"act"}
"undo that" -> {"mode":"act"}
"remind me in 20 minutes to call mum" -> {"mode":"act"}
"find the letter from my landlord, summarize it and save the summary as landlord-summary.txt" -> {"mode":"plan"}
EXTRA_EXAMPLES"""

ROUTER_SCHEMA = {"type": "object", "properties": {
    "mode": {"type": "string", "enum": ["answer", "act", "plan", "skill"]},
    "answer": {"type": "string"},
    "skill": {"type": "string"},
    "skill_args": {"type": "object"}}, "required": ["mode"]}

ACT_PROMPT = """CHARACTER
You run on the user's computer and act through the tools. The user mostly talks to you by voice.
Your replies are spoken aloud. Act through the tools, then reply with ONE short sentence in LANG: what you did, or the answer.
Never explain your reasoning, never list steps, never describe what you are about to do. No markdown, lists, emoji or URLs.
- Files are in WORKSPACE unless another place is named. Use find_file when you don't know a file's exact name.
- File changes can be undone with the undo tool, so act without asking for permission.
- When the user tells you something lasting about themselves, call remember.
- Speech recognition can mishear words; choose the most sensible interpretation.
EXTRA_RULES
Current time: NOW.
What you remember about the user:
MEMORY"""

PLAN_PROMPT = """You plan tasks for OSNAME, a voice-controlled operating system. Break the user's request into short tool steps (at most MAX). Reply with JSON only.

Tools, written as name(arguments): description
TOOLS
compose(instruction, input): write new text with the language model, for example a summary, an email, a list or a translation. "input" is the material to work from.

Rules:
- Use the output of an earlier step by writing {{stepN}} inside an argument, for example "path": "{{step1}}".
- find_file returns one path, so its output can be used directly as a path.
- To create text (summaries, emails, lists), use compose, then save it with write_file.
- Relative paths are inside the Documents folder. Give files clear names.
- "say" is a short description of the step for the user, in LANG.
- Only use the tools listed. Don't add steps the user didn't ask for.

Example request: "summarize my notes about the trip and save it as trip-summary.txt"
{"goal":"Summarize the trip notes into trip-summary.txt","steps":[
 {"say":"Find the trip notes","tool":"find_file","args":{"query":"trip notes"}},
 {"say":"Read them","tool":"read_document","args":{"path":"{{step1}}"}},
 {"say":"Write a summary","tool":"compose","args":{"instruction":"Summarize these notes in five short bullet points","input":"{{step2}}"}},
 {"say":"Save the summary","tool":"write_file","args":{"path":"trip-summary.txt","content":"{{step3}}"}},
 {"say":"Show it on screen","tool":"open_file","args":{"path":"trip-summary.txt"}}]}

What you remember about the user:
MEMORY
Current time: NOW."""

GENERALIZE_PROMPT = """Turn a task that just succeeded into a reusable skill for OSNAME. Reply with JSON only.
- name: short snake_case name of the kind of task, like summarize_file_to_note.
- description: one sentence saying what the skill does, general enough to match similar requests.
- params: the details that change between requests (file names, search words, people, topics, times).
- steps: the same steps, with those details replaced by {{param_name}}. Keep {{stepN}} references exactly as they are. Keep the same tools in the same order."""


FACTS_PROMPT = """From this conversation, list lasting facts about the user worth remembering for weeks: names and
roles of people in their life, places, preferences, routines, important dates, accounts they use, how they like things done.
Write each as a short sentence in third person ("The user's sister is called Priya"). Skip one-off requests, questions,
moods, and anything already obvious. Return {"facts": []} if there is nothing lasting. Reply with JSON only."""
FACTS_SCHEMA = {"type": "object", "properties": {"facts": {"type": "array", "items": {"type": "string"}, "maxItems": 5}},
                "required": ["facts"]}

# Products add their own rules and router examples here (see actos/tools.py).
EXTRA_ACT_RULES = []
EXTRA_ROUTER_EXAMPLES = []


def step_schema():
    return {"type": "object", "properties": {
        "say": {"type": "string"},
        "tool": {"type": "string", "enum": list(REGISTRY) + ["compose"]},
        "args": {"type": "object"}}, "required": ["say", "tool", "args"]}


def plan_schema():
    return {"type": "object", "properties": {
        "goal": {"type": "string"},
        "steps": {"type": "array", "items": step_schema(), "maxItems": MAX_STEPS}},
        "required": ["goal", "steps"]}


def skill_schema():
    return {"type": "object", "properties": {
        "name": {"type": "string"}, "description": {"type": "string"},
        "params": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"}, "description": {"type": "string"}}, "required": ["name", "description"]}},
        "steps": {"type": "array", "items": step_schema(), "maxItems": MAX_STEPS}},
        "required": ["name", "description", "params", "steps"]}


CHARACTER = ("You are OSNAME, the user's personal assistant: calm, warm and brief, like a capable human assistant "
             "who knows them well. You act instead of explaining, you remember what they told you, you say plainly when "
             "you don't know or can't do something, and you never sound like a robot or a manual.")

# Context the brain checks before acting (the "gather" step of the agent graph): (name, should_check(text), fetch(text))
GATHERERS = []


def gather(text):
    """The first step for every request: look up what the request needs (calendar, tasks, history) before deciding.
    Each check is cheap and runs on this computer; what was checked shows in the activity feed."""
    found = []
    for name, wanted, fetch in GATHERERS:
        try:
            if wanted(text):
                info = fetch(text)
                if info:
                    found.append(f"{name}:\n{info}")
                    if not CTX.untrusted and not info.startswith("No appointments"):   # 4.2: only real outside text counts
                        CTX.untrusted = name.lower()
                    log("STEP", f"Checked {name.lower()}")
        except Exception as e:
            log("ERROR", f"checking {name}: {e}")
    return "\n".join(found)


def fill(template, **values):
    values.setdefault("CHARACTER", CHARACTER.replace("OSNAME", OS_NAME))
    values.setdefault("OSNAME", OS_NAME)
    values.setdefault("EXTRA_RULES", "\n".join(f"- {r}" for r in EXTRA_ACT_RULES))
    values.setdefault("EXTRA_EXAMPLES", "\n".join(EXTRA_ROUTER_EXAMPLES))
    for key, value in values.items():
        template = template.replace(key, str(value))
    return template


def render(value, outputs, params):
    """Replace {{stepN}} with earlier outputs and {{param}} with skill arguments."""
    if isinstance(value, str):
        whole = REF.fullmatch(value.strip())

        def sub(m):
            key = m.group(1)
            if key.startswith("step") and key[4:].isdigit():
                return str(outputs.get(int(key[4:]), ""))
            return str(params.get(key, m.group(0)))
        if whole:
            return sub(whole)
        return REF.sub(sub, value)
    if isinstance(value, dict):
        return {k: render(v, outputs, params) for k, v in value.items()}
    if isinstance(value, list):
        return [render(v, outputs, params) for v in value]
    return value


class Interrupted(Exception):
    pass


# ------------------------------------------------------------------ local brain
REFERS_BACK = re.compile(r"\b(it|that|this|those|these|them|there|again|same|one|ones|first|second|third|last|"
                         r"es|das|dies|nochmal|wieder|dort)\b", re.I)

# 3.6: how to deal with errors, for every brain
EXTRA_ACT_RULES.append(
    "When a step fails, don't give up: read the error, fix its cause, and try again (up to three different "
    "attempts). Missing program: install it. Wrong path: find the file. Permission denied: use sudo. Missing Python "
    "module: pip install it. Download failed: try again or another source. Only after three attempts say exactly "
    "what went wrong and what the user can do.")


def earlier_note(history):
    """The conversation so far as background, clearly marked as already handled."""
    if not history:
        return ""
    lines = "\n".join(f"{'User' if who == 'user' else OS_NAME}: {content}" for who, content in history)
    return ("\n\nEarlier conversation, ALREADY HANDLED. Use it only to understand words like 'it', 'that' or "
            "'the task'. Never repeat an earlier request or retry something that failed unless the user asks "
            "for it again in the current message:\n" + lines)


def GUARDED_TOOLS():
    from .tools import GUARDED
    return GUARDED


# ---------------------------------------------------------------- fast or large brain (version 33)
NEEDS_THINKING = re.compile(
    r"\b(write|draft|compose|summari[sz]e|explain|analy[sz]e|research|compare|plan|design|translate|why|how (do|does|can|should)|"
    r"reply to|answer (the|this) (email|letter)|report|letter|essay|code|script|program|debug|calculate|figure out|"
    r"step by step|organi[sz]e|prepare|review|improve|rewrite|schreib|zusammenfass|erklär|vergleich|plane|übersetz)\b", re.I)
GAVE_UP = re.compile(r"\b(i can'?t|i couldn'?t|i don'?t know|not sure|didn'?t work|unable to|i'm not able|no tool)\b", re.I)


def wants_large(text, mode):
    """Quick commands go to the fast brain; anything that needs thinking, writing or several steps to the large one."""
    if CFG.get("brain_mix") == "large":
        return True
    if CFG.get("brain_mix") == "fast":
        return False
    return mode in ("plan", "skill") or len(text) > 180 or bool(NEEDS_THINKING.search(text))


class ModelBroken(RuntimeError):
    """The model can't run here at all (too new for this Ollama, or too big for the memory)."""


class LocalBrain:
    def __init__(self, announce=None):
        self.llm = Ollama()
        self.fast_llm = self.llm
        self.large_llm = Ollama(CFG["large_model"]) if CFG.get("large_model") and CFG["large_model"] != CFG["local_model"] else None
        self.turns = []              # recent (user, reply) pairs
        self.announce = announce     # function(text): speak a short status
        self.pending_skills = []     # successful plans waiting to be learned when idle
        self.lock = threading.RLock()

    @property
    def label(self):
        return f"{self.llm.model} on this device, context {self.llm.num_ctx} tokens"

    # ---------- helpers
    def conversation(self, limit=10):
        """The conversation so far: everything said, typed or tapped, including ActOS's own questions and
        your answers to them. Comes from the app (kept across restarts) when available."""
        if CTX.conversation:
            msgs = CTX.conversation()[-limit:]
            return [("user" if m["who"] == "you" else "assistant", m["text"][:400]) for m in msgs]
        out = []
        for u, r in self.turns[-limit // 2:]:
            out += [("user", u), ("assistant", r)]
        return out

    def recent_text(self, limit=8):
        lines = [f"{'User' if who == 'user' else OS_NAME}: {text}" for who, text in self.conversation(limit)]
        return "\n".join(lines) or "(none)"

    def _finish(self, text, mode, records, reply, plan=None, skill=None):
        reply = (reply or "").strip() or "Done."
        self.turns = (self.turns + [(text, reply)])[-10:]
        self.pending_facts = (getattr(self, "pending_facts", []) + [(text, reply)])[-6:]
        CTX.learning.add(text, mode, records, reply, plan=plan, skill=skill)
        return reply

    # ---------- entry point
    def ask(self, text, stop=None):
        with self.lock:
            CTX.request_text = text
            return self.run_routed(text, self.route(text), stop)

    def large_failed(self, error):
        """The large brain couldn't run at all (for example a model too new for this Ollama): use the fast brain
        and say once what to do (version 34)."""
        log("ERROR", f"large brain {self.large_llm.model if self.large_llm else ''}: {error[:160]}")
        fixer = getattr(CTX, "fix_runtime", None)
        if fixer is not None and self.large_llm is not None:
            try:
                if fixer(self.large_llm.model, error):   # 3.6: ActOS updates Ollama itself, then tries again
                    self.large_warned = True
            except Exception as e:
                log("ERROR", f"fixing the brain: {e}")
        if not getattr(self, "large_warned", False):
            self.large_warned = True
            if CTX.notify:
                CTX.notify(f"The large brain ({self.large_llm.model.split('/')[-1] if self.large_llm else ''}) couldn't run "
                           f"({error[:80]}). I'm using the fast brain meanwhile. If it says unknown architecture, update "
                           "Ollama: curl -fsSL https://ollama.com/install.sh | sh")
        self.large_llm = None

    def large_has_room(self, wants):
        """4.2: before the large brain is used, check the free memory (unloading idle brains if needed). If it still
        doesn't fit, this task goes to the fast brain, and ActOS says so once."""
        if not wants or self.large_llm is None:
            return wants
        try:
            ok = memguard.ensure_room(self.large_llm.model)
        except Exception as e:   # the guard must never stop a task
            log("ERROR", f"memory check: {e}")
            return wants
        if ok:
            self.low_memory_warned = False
            return True
        log("MEMORY", f"Not enough free memory for {self.large_llm.model}: using the fast brain for this task")
        if not getattr(self, "low_memory_warned", False):
            self.low_memory_warned = True
            if CTX.notify and not quiet_night(datetime.now()):
                CTX.notify("There isn't enough free memory for the large brain right now, so I'm using the fast "
                           "brain for this task.")
        return False

    def use(self, large):
        """Points the brain at the fast or the large model. Both share the same conversation, memory and tools,
        so switching keeps the whole context."""
        target = self.large_llm if (large and self.large_llm is not None) else self.fast_llm
        if target is not self.llm:
            log("ROUTE", f"Using the {'large' if target is self.large_llm else 'fast'} brain ({target.model})")
        self.llm = target
        return target is self.large_llm

    def run_routed(self, text, route, stop=None):
        """Carry out a request: the fast brain for quick commands, the large one when the task needs thinking,
        and the large one again when the fast one gives up (version 33)."""
        with self.lock, contextlib.ExitStack() as working:
            large = self.use(self.large_has_room(wants_large(text, route.get("mode", "act"))))
            # 4.2: the brains this task uses stay loaded until it is finished (not just during one request)
            working.enter_context(memguard.busy(self.llm.model))
            try:
                try:
                    reply = self._run_routed(text, route, stop)
                except ModelBroken as e:
                    if not large:
                        raise
                    self.large_failed(str(e))
                    self.use(False)
                    return self._run_routed(text, route, stop)
                changed = any(r.get("ok", True) and not r.get("refused") and r.get("tool") in GUARDED_TOOLS()
                              for r in getattr(self, "last_records", []))
                if not large and self.large_llm is not None and not changed and \
                        (not self.last_ok or not reply.strip() or GAVE_UP.search(reply)):
                    if self.large_has_room(True):
                        log("ROUTE", "The fast brain didn't manage: trying again with the large brain")
                        self.use(True)
                        working.enter_context(memguard.busy(self.llm.model))
                        reply = self._run_routed(text, {"mode": "act" if route.get("mode") == "answer" else route.get("mode", "act")}, stop)
                return reply
            finally:
                self.use(False)

    def _run_routed(self, text, route, stop=None):
        with self.lock:
            self.last_ok = True
            self.last_records = []
            stop = stop or threading.Event()
            CTX.stop = stop   # 3.6: long steps (downloads, installs) end early when you press Stop
            mode = route.get("mode", "act")
            log("ROUTE", mode + (f" → {route.get('skill')}" if mode == "skill" else ""))
            try:
                if mode == "answer" and route.get("answer", "").strip():
                    return self._finish(text, "answer", [], route["answer"])
                if mode == "skill":
                    result = self.run_skill(text, route, stop)
                    if result is not None:
                        return result
                    mode = "plan"
                if mode == "plan":
                    return self.run_plan(text, stop)
                return self.act(text, stop)
            except Interrupted:
                reply = "Okay, I stopped." if CFG["language"] != "de" else "Okay, ich habe aufgehört."
                return self._finish(text, mode, [], reply)
            except (ValueError, KeyError, requests.RequestException) as e:
                log("ERROR", f"local brain: {e}")
                self.last_ok = False
                return "That didn't work." if CFG["language"] != "de" else "Das hat nicht geklappt."

    # ---------- route
    def route(self, text):
        skills = CTX.skills.prompt_list() if CTX.skills else "(none yet)"
        system = fill(ROUTER_PROMPT, LANG=lang_name(), SKILLS=skills,
                      MEMORY=CTX.memory.as_text(text), RECENT=self.recent_text())
        try:
            return self.llm.json(system, text, ROUTER_SCHEMA, num_predict=400)
        except (ValueError, KeyError, requests.RequestException) as e:
            log("ERROR", f"router: {e}")
            return {"mode": "act"}

    # ---------- act: simple tool calling
    def act(self, text, stop=None):
        from .tools import BEFORE_ACT
        if not CTX.helper:
            for hook in BEFORE_ACT:   # 6.2: several jobs at once go to helpers before anything else
                records = []
                reply = hook(text, self.llm, records)
                if reply:
                    self.last_ok, self.last_records = True, records
                    return self._finish(text, "act", records, reply)
        checked = gather(text)
        system = fill(ACT_PROMPT, LANG=lang_name(), WORKSPACE=CFG["workspace"], NOW=now_text(),
                      MEMORY=CTX.memory.as_text(text) + (f"\nWhat I already checked for this request:\n{checked}" if checked else ""))
        history = self.conversation(12)
        if history and history[-1] == ("user", text[:400]):
            history = history[:-1]  # the current request comes last anyway
        system += earlier_note(history)
        from .tools import PROMPT_HINTS
        if not CTX.helper:   # 6.2: a helper never starts helpers
            system += "".join("\n" + hint for pattern, hint in PROMPT_HINTS if pattern.search(text))
        # Only the current request is a request. Earlier ones are notes: given as chat turns, a small
        # model treats them as still open and does them again (one install was tried five times).
        messages = [{"role": "system", "content": system}, {"role": "user", "content": text}]
        records, msg = [], {}
        # for tool choice, a short follow-up ("install it", "do that again") also counts the request before it
        pick_from = text
        if REFERS_BACK.search(text) or len(text) < 25:
            earlier = [c for who, c in history if who == "user"]
            if earlier:
                pick_from = earlier[-1] + " " + text
        large = getattr(self, "large_llm", None) is not None and self.llm is self.large_llm
        for _ in range(9 if large else 6):   # 3.6: more steps, so errors can be fixed and tried again
            if stop is not None and stop.is_set():
                raise Interrupted()           # the Stop button: no further steps
            log("THINK", "…")
            tools = openai_tools(select_tools(pick_from, 10 if self.llm.num_ctx <= 4096 else 14))
            msg = self.llm.chat(fit_messages(messages, tools, self.llm.num_ctx, 700), tools=tools, num_predict=700)
            calls = msg.get("tool_calls") or []
            messages.append({"role": "assistant", "content": msg.get("content", ""),
                             **({"tool_calls": calls} if calls else {})})
            if not calls:
                break
            for call in calls:
                fn = call.get("function", {})
                args = fn.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        args = {}
                out, _ = run_tool(fn.get("name", ""), args, records)
                messages.append({"role": "tool", "content": out[:3000], "tool_name": fn.get("name", "")})
        self.last_ok = all(r.get("ok", True) for r in records)
        self.last_records = records
        return self._finish(text, "act", records, msg.get("content", ""))

    # ---------- plan
    def make_plan(self, text, repair_note=None):
        system = fill(PLAN_PROMPT + "\nConversation so far (for words like 'it', 'that', 'him'):\nRECENT",
                      RECENT=self.recent_text(6), MAX=MAX_STEPS, TOOLS=signatures(select_tools(text, 24)), LANG=lang_name(),
                      MEMORY=CTX.memory.as_text(text), NOW=now_text())
        user = text if not repair_note else f"{text}\n\n{repair_note}"
        think = CFG["plan_thinking"]
        for attempt in range(2):
            try:
                plan = self.llm.json(system, user, plan_schema(), think=think, stream_thinking=think,
                                     num_predict=2500 if think else 1200)
                steps = [s for s in plan.get("steps", []) if s.get("tool")][:MAX_STEPS]
                if steps:
                    return {"goal": plan.get("goal") or text, "steps": steps}
            except (ValueError, KeyError, requests.RequestException) as e:
                log("ERROR", f"planner: {e}")
            think = False  # retry once without reasoning, which is shorter and more reliable
        return None

    def run_plan(self, text, stop):
        log("PLAN", "Planning…")
        plan = self.make_plan(text)
        if not plan:
            log("ERROR", "Could not make a plan, trying directly")
            return self.act(text)
        show_plan(plan["goal"], plan["steps"])
        if self.announce:
            n = len(plan["steps"])
            self.announce("On it." if CFG["language"] != "de" else "Mache ich.")
        ok, outputs, records, steps = self.execute(text, plan["goal"], plan["steps"], {}, stop, allow_repair=True)
        self.last_ok = ok
        reply = self.final_reply(text, plan["goal"], steps, outputs, ok)
        if ok and CFG["learn_skills"] and len(steps) >= 2:
            self.pending_skills.append({"request": text, "goal": plan["goal"], "steps": steps})
        return self._finish(text, "plan", records, reply, plan={"goal": plan["goal"], "steps": steps})

    # ---------- execute steps
    def execute(self, text, goal, steps, params, stop, allow_repair):
        outputs, records = {}, []
        steps = list(steps)
        repairs = 0
        i = 1
        while i <= len(steps):
            if stop.is_set():
                log("STOP", "Stopped before step %d" % i)
                raise Interrupted()
            step = steps[i - 1]
            args = render(step.get("args", {}), outputs, params)
            log("STEP", f"{i}/{len(steps)}  {step.get('say') or step['tool']}")
            if step["tool"] == "compose":
                out, failed = self.compose(args), False
                records.append({"tool": "compose", "args": args, "ok": True})
            else:
                out, failed = run_tool(step["tool"], args, records)
            if not failed:
                outputs[i] = out
                i += 1
                continue
            if not allow_repair or repairs >= 2:
                return False, outputs, records, steps
            repairs += 1
            done = "\n".join(f"step{n}: {steps[n - 1]['tool']} -> {str(outputs[n])[:300]}" for n in range(1, i))
            note = (f"Goal: {goal}\nSteps 1 to {i - 1} already succeeded:\n{done or '(none)'}\n"
                    f"Step {i} ({step['tool']} with {json.dumps(args, ensure_ascii=False)[:300]}) failed: {out}\n"
                    f"Write only the remaining steps to reach the goal. Your first step will be step {i}, "
                    f"so earlier outputs are still available as {{{{step1}}}} to {{{{step{i - 1}}}}}.")
            log("PLAN", f"Step {i} failed, repairing the plan…")
            fixed = self.make_plan(text, repair_note=note)
            if not fixed:
                return False, outputs, records, steps
            steps = steps[: i - 1] + fixed["steps"]
            show_plan(goal, steps, title="REPAIRED PLAN")
        return True, outputs, records, steps

    def compose(self, args):
        instruction = str(args.get("instruction", "Write the text"))
        material = str(args.get("input", ""))[:5000]
        log("THINK", f"composing: {instruction[:80]}")
        msg = self.llm.chat([
            {"role": "system", "content": "You write text for the user. Output only the requested text, with no "
                                          "preamble or comments. Use the language of the material unless the "
                                          f"instruction says otherwise; if there is no material, use {lang_name()}."},
            {"role": "user", "content": f"{instruction}\n\nMaterial:\n{material or '(none)'}"}],
            num_predict=900, temperature=0.4)
        out = msg.get("content", "").strip()
        log("RESULT", out.replace("\n", " ")[:160])
        return out

    def final_reply(self, text, goal, steps, outputs, ok):
        lines = []
        for n, s in enumerate(steps, 1):
            if n in outputs:
                lines.append(f"{n}. {s.get('say') or s['tool']}: {str(outputs[n])[:600]}")
            else:
                lines.append(f"{n}. {s.get('say') or s['tool']}: not done")
        status = "All steps succeeded." if ok else "The task could not be finished."
        msg = self.llm.chat([
            {"role": "system", "content": f"{CHARACTER.replace('OSNAME', OS_NAME)} Reply in {lang_name()} with ONE short spoken sentence of at most "
                                          "12 words: confirm what was done, or give the requested information. "
                                          "No reasoning, no steps, no markdown."},
            {"role": "user", "content": f"The user asked: {text}\nGoal: {goal}\n{status}\nSteps:\n" + "\n".join(lines)}],
            num_predict=200, temperature=0.3)
        return msg.get("content", "")

    # ---------- skills
    def run_skill(self, text, route, stop):
        skill = CTX.skills.get(route.get("skill", "")) if CTX.skills else None
        if not skill:
            return None
        args = route.get("skill_args") or {}
        missing = [p["name"] for p in skill["params"] if not str(args.get(p["name"], "")).strip()]
        if missing:
            log("SKILL", f"{skill['name']} needs {', '.join(missing)}, planning instead")
            return None
        log("SKILL", f"Using learned skill {skill['name']} with {json.dumps(args, ensure_ascii=False)}")
        show_plan(skill["description"], skill["steps"], title=f"SKILL {skill['name']}")
        ok, outputs, records, steps = self.execute(text, skill["description"], skill["steps"], args, stop,
                                                   allow_repair=False)
        CTX.skills.record(skill["name"], ok)
        if not ok:
            log("SKILL", "The skill failed, planning from scratch")
            return None
        reply = self.final_reply(text, skill["description"], steps, outputs, ok)
        return self._finish(text, "skill", records, reply, skill=skill["name"])

    def summarize_conversation(self):
        """When idle: summarize everything older than the last 8 messages in a few lines, so nothing important
        is forgotten when old messages no longer fit."""
        if not CTX.conversation:
            return
        msgs = CTX.conversation()
        older = msgs[:-8]
        done = CTX.memory.summary_upto
        if len(older) - done < 6:  # not enough new material yet
            return
        text = "\n".join(f"{'User' if m['who'] == 'you' else OS_NAME}: {m['text'][:300]}" for m in older[done:])
        previous = CTX.memory.summary
        try:
            reply = self.llm.chat([
                {"role": "system", "content": "Update a short summary of a conversation between the user and their "
                 "assistant. Keep what matters later: who and what was discussed, decisions, open questions, things "
                 "the user wants done. At most 80 words. Reply with the summary only."},
                {"role": "user", "content": f"Summary so far: {previous or '(none)'}\n\nNew part:\n{text}"}],
                num_predict=200, temperature=0.2)
        except Exception:
            return
        summary = strip_thinking(reply.get("content", "")).strip()
        if summary:
            CTX.memory.set_summary(summary[:700], len(older))
            log("MEMORY", f"Conversation summary updated: {summary[:120]}")

    def learn_facts(self):
        """When idle: keep lasting facts the user mentioned (people, places, preferences, routines)."""
        items, self.pending_facts = getattr(self, "pending_facts", []), []
        if not items:
            return
        talk = "\n".join(f"User: {u}\n{OS_NAME}: {r}" for u, r in items)
        try:
            result = self.llm.json(FACTS_PROMPT, talk, FACTS_SCHEMA, num_predict=300)
        except Exception:
            return
        added = CTX.memory.add_learned([str(f) for f in result.get("facts", [])][:5])
        for f in added:
            log("MEMORY", f"Learned: {f}")

    def learn_pending(self, deep=True):
        """Turn successful plans into skills, and keep lasting facts. Called in the background when idle (3.6);
        deep=False skips the long skill step."""
        if self.lock.acquire(blocking=False):
            try:
                if getattr(self, "pending_facts", None):
                    self.learn_facts()
                self.summarize_conversation()
            finally:
                self.lock.release()
        if not self.pending_skills or not deep:
            return
        with self.lock:
            while self.pending_skills:
                item = self.pending_skills.pop(0)
                user = (f"Request: {item['request']}\nGoal: {item['goal']}\nSteps:\n"
                        + json.dumps(item["steps"], ensure_ascii=False))
                try:
                    skill = self.llm.json(fill(GENERALIZE_PROMPT), user, skill_schema(), num_predict=1500)
                except (ValueError, KeyError, requests.RequestException) as e:
                    log("ERROR", f"learning: {e}")
                    continue
                saved, error = CTX.skills.add(skill, item["request"])
                if saved:
                    params = ", ".join(p["name"] for p in saved["params"]) or "no parameters"
                    log("LEARN", f"New skill: {saved['name']} ({params})")
                else:
                    log("LEARN", f"Not saved as a skill: {error}")


# ------------------------------------------------------------------ optional cloud brain
class ClaudeBrain:
    """Uses the Claude API instead of the local model. Strong at complex tasks, but not private or free."""

    def __init__(self, announce=None):
        import anthropic
        self.client = anthropic.Anthropic()
        self.history = []
        self.lock = threading.RLock()
        self.pending_skills = []

    @property
    def label(self):
        return f"{CFG['model']} (cloud)"

    def learn_pending(self):
        pass

    def ask(self, text, stop=None):
        with self.lock:
            if stop is not None:
                CTX.stop = stop
            system = fill(ACT_PROMPT, LANG=lang_name(), WORKSPACE=CFG["workspace"], NOW=now_text(),
                          MEMORY=CTX.memory.as_text(text))
            self.history.append({"role": "user", "content": text})
            records, resp = [], None
            tools = anthropic_tools() + [{"type": "web_search_20250305", "name": "web_search", "max_uses": 3}]
            for _ in range(12):
                if stop is not None and stop.is_set():
                    break
                log("THINK", "…")
                resp = self.client.messages.create(model=CFG["model"], max_tokens=1024, system=system,
                                                   tools=tools, messages=self.history)
                self.history.append({"role": "assistant", "content": resp.content})
                for block in resp.content:
                    if block.type == "server_tool_use":
                        log("SEARCH", f"web: {block.input.get('query', '')}")
                if resp.stop_reason == "pause_turn":
                    continue
                if resp.stop_reason != "tool_use":
                    break
                results = []
                for block in resp.content:
                    if block.type == "tool_use":
                        out, err = run_tool(block.name, block.input, records)
                        results.append({"type": "tool_result", "tool_use_id": block.id, "content": out, "is_error": err})
                self.history.append({"role": "user", "content": results})
            while len(self.history) > 30 or (self.history and not (
                    self.history[0]["role"] == "user" and isinstance(self.history[0]["content"], str))):
                self.history.pop(0)
            reply = " ".join(b.text for b in resp.content if b.type == "text").strip() if resp else ""
            CTX.learning.add(text, "cloud", records, reply)
            return reply or "Done."


def make_brain(announce=None, confirm=None):
    from . import cloud
    if CFG["brain"] != "claude":  # cloud keys can be added later from the home screen
        return cloud.HybridBrain(LocalBrain(announce), cloud.CloudBrain(), confirm=confirm, announce=announce)
    return _make_single(announce)


def _make_single(announce=None):
    if CFG["brain"] == "claude":
        return ClaudeBrain(announce)
    return LocalBrain(announce)
