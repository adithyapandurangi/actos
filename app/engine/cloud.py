"""The cloud brain, for tasks too hard for the local model. Free by default.

Free providers, used in this order, switching automatically when one reaches its limit:
  Groq        free account, open models (GPT-OSS 120B, Qwen), about 1,000 requests a day
  OpenRouter  free account (email only), "openrouter/free" picks a free model that can use tools, 50 a day
  Gemini      free Google account; ActOS picks the best free Flash model itself. Free for your own use in the EU too,
              but a product sold to people in the EU, Switzerland or the UK must use Google's paid tier.
Optional: Cerebras, or any other OpenAI-compatible service, or Anthropic, through
ACT_CLOUD_URL / ACT_CLOUD_MODEL / ACT_CLOUD_KEY / ACT_CLOUD_PROVIDER.
The provider chosen as "use first" in Settings is tried first; the others are backups.

Keys are entered on the home screen (Settings) and stored in ~/.actos/cloud.json, readable only by you.
The cloud brain uses the same tools as the local one, so everything still happens on this laptop;
only the conversation (and, for screen questions, a screenshot) goes to the provider.
"""
import base64
import json
import os
import re
import socket
import threading
import time
from datetime import datetime
from pathlib import Path

import requests

from .config import CFG, DATA, OS_NAME, env, quiet_night
from .tools import CTX, anthropic_tools, openai_tools, run_tool, select_tools
from .ui import log

CONFIG = DATA / "cloud.json"
PRESETS = {
    "groq": {"url": "https://api.groq.com/openai/v1", "key_page": "https://console.groq.com/keys",
             "models": ["openai/gpt-oss-120b", "qwen/qwen3.6-27b", "moonshotai/kimi-k2-instruct", "llama-3.3-70b-versatile"]},
    "openrouter": {"url": "https://openrouter.ai/api/v1", "key_page": "https://openrouter.ai/keys", "models": ["openrouter/free"]},
    "cerebras": {"url": "https://api.cerebras.ai/v1", "key_page": "https://cloud.cerebras.ai",
                 "models": ["gpt-oss-120b", "qwen-3-235b-a22b-instruct-2507", "llama-3.3-70b"]},
    "gemini": {"url": "https://generativelanguage.googleapis.com/v1beta/openai", "key_page": "https://aistudio.google.com/apikey",
               "models": ["gemini-flash-latest", "gemini-2.5-flash", "gemini-2.5-flash-lite"]},
    # Claude (Anthropic): paid per use with prepaid credits from the Claude Console; Max and Team plans include monthly API credit
    "claude": {"url": "https://api.anthropic.com", "key_page": "https://platform.claude.com/settings/keys",
               "models": ["claude-haiku-5-5"], "format": "anthropic"},
}
ORDER = ["groq", "openrouter", "cerebras", "gemini", "claude", "custom"]
PREFERRED = ("gpt-oss-120b", "qwen", "kimi", "llama-3.3-70b", "llama")

SYSTEM = """{character}
You are the cloud brain of {name}, helping with a bigger task. You act on the user's laptop
through the tools; the laptop runs Ubuntu. Work step by step until the task is done, using as many tool calls as needed.
Your final message is spoken aloud: ONE short sentence in {lang} saying what you did or giving the answer.
Just do what is asked, without asking first. Only deleting or uninstalling, unsafe sites or downloads, payments, and sending or posting something (an email, a message, a post, an upload, a form) need the user's yes; the tools ask for those themselves.
{rules}
Current time: {now}."""


def load_settings():
    """Settings from the home screen (cloud.json), plus anything set in /etc/actos/actos.env."""
    data = {}
    try:
        data = json.loads(CONFIG.read_text())
    except (OSError, ValueError):
        pass
    mode = data.get("mode") or env("CLOUD", "auto")
    providers = []
    for name in ORDER:
        if name == "custom":
            key, model = env("CLOUD_KEY", ""), env("CLOUD_MODEL", "")
            if key and model:
                fmt = env("CLOUD_PROVIDER", "openai")
                url = env("CLOUD_URL", "") or ("https://api.anthropic.com" if fmt == "anthropic" else "https://api.openai.com/v1")
                providers.append({"name": "custom", "url": url.rstrip("/"), "key": key, "models": [model], "format": fmt})
            continue
        key = data.get(f"{name}_key") or env(f"{name.upper()}_KEY", "")
        if key:
            p = PRESETS[name]
            models = [data["claude_model"]] if name == "claude" and data.get("claude_model") else p["models"]
            providers.append({"name": name, "url": p["url"], "key": key, "models": models, "format": p.get("format", "openai")})
    first = data.get("first") or env("CLOUD_FIRST", "")
    providers.sort(key=lambda p: p["name"] != first)  # the chosen provider first, the rest keep their order
    return {"mode": mode, "providers": providers, "first": first}


def save_settings(mode=None, first=None, **keys):
    data = {}
    try:
        data = json.loads(CONFIG.read_text())
    except (OSError, ValueError):
        pass
    if mode:
        data["mode"] = mode
    if first is not None:
        data["first"] = first
    for name, key in keys.items():
        if key is not None:
            data[f"{name}_key"] = key.strip()
    write_private(CONFIG, json.dumps(data, indent=1))


def write_private(path, text):
    """4.2: the file is created with mode 0600 from the first byte (no moment where others could read the keys)."""
    tmp = Path(str(path) + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def configured():
    s = load_settings()
    return s["mode"] != "off" and bool(s["providers"])


def mode():
    return load_settings()["mode"]


def readable_error(r):
    """The provider's own explanation, in plain words, instead of raw JSON."""
    try:
        data = r.json()
        if isinstance(data, list) and data:
            data = data[0]
        err = data.get("error", data)
        msg = err.get("message") if isinstance(err, dict) else str(err)
    except ValueError:
        msg = r.text
    msg = re.sub(r"\s+", " ", str(msg or "")).strip()
    hints = [(r"api key not valid|invalid api key|api_key_invalid|pass a valid api key", "the key is wrong; copy it again"),
             (r"permission|not authorized|denied", "the key isn't allowed to use this; create it in Google AI Studio"),
             (r"location is not supported|region", "not offered in your country; use Groq instead"),
             (r"quota|exhausted|rate", "the free limit is used up for now")]
    hint = next((h for pattern, h in hints if re.search(pattern, msg, re.I)), "")
    return f"{r.status_code} {msg[:160]}" + (f" ({hint})" if hint else "")


def gemini_model(session, p):
    """Google renames its free models often: ask which ones this key can use and take the newest Flash."""
    try:
        r = session.get(p["url"] + "/models", headers={"Authorization": f"Bearer {p['key']}"}, timeout=20)
        r.raise_for_status()
        ids = [m.get("id", "").split("/")[-1] for m in r.json().get("data", [])]
    except Exception:
        return p["models"][0]
    skip = re.compile(r"image|tts|audio|live|embed|vision|thinking|exp|learnlm|computer|robotics|native|omni|transcribe|translate", re.I)

    def version(name):
        m = re.search(r"gemini-(\d+(?:\.\d+)?)", name)
        return float(m.group(1)) if m else 0.0
    chat = [i for i in ids if i.startswith("gemini-") and "flash" in i and not skip.search(i)]
    ranked = sorted(chat, key=lambda i: ("lite" in i, "preview" in i or "latest" in i, -version(i), len(i)))
    return ranked[0] if ranked else p["models"][0]


_ONLINE = {"at": 0.0, "ok": True}


def online(timeout=2.0):
    """Can this laptop reach the internet right now? Checked by looking up a provider's name (the step that
    failed in reports), at most every 30 seconds, and never waiting longer than two seconds."""
    if time.time() - _ONLINE["at"] < 30:
        return _ONLINE["ok"]
    result = {"ok": False}

    def look_up():
        try:
            socket.getaddrinfo("api.groq.com", 443)
            result["ok"] = True
        except OSError:
            pass
    worker = threading.Thread(target=look_up, daemon=True)
    worker.start()
    worker.join(timeout)
    if result["ok"] != _ONLINE["ok"]:
        log("CLOUD", "Internet is back." if result["ok"] else "No internet connection: the cloud brain is paused.")
    _ONLINE.update(at=time.time(), ok=result["ok"])
    return result["ok"]


OFFLINE_NOTE = {"en": " (There's no internet connection right now, so I couldn't use the cloud brain. "
                      "Check Wi-Fi in the top-right corner.)",
                "de": " (Gerade gibt es keine Internetverbindung, also konnte ich die Cloud nicht nutzen. "
                      "Prüfe das WLAN oben rechts.)"}


def recent_turns(text, limit=10):
    if not CTX.conversation:
        return []
    msgs = [("user" if m["who"] == "you" else "assistant", m["text"][:500]) for m in CTX.conversation()[-limit:]]
    if msgs and msgs[-1] == ("user", text[:500]):
        msgs = msgs[:-1]
    return msgs


def memory_note(text):
    facts = CTX.memory.as_text(text) if CTX.memory else ""
    return f"\nWhat you know about the user:\n{facts}" if facts and "nothing yet" not in facts else ""


class CloudBrain:
    def __init__(self):
        self.session = requests.Session()
        self.lock = threading.RLock()
        self.model_for = {}       # provider -> model found to work
        self.cooldown = {}        # provider -> time until which it is over its limit
        self.last_provider = ""
        self.notify = None        # 3.8: tells Sam when every cloud brain is at its limit, and when one is back
        self.all_limited = False

    @property
    def label(self):
        names = [p["name"] for p in load_settings()["providers"]]
        return "cloud: " + (", ".join(names) or "not set up")

    def _system(self, rules):
        from .brain import lang_name, now_text
        from .brain import CHARACTER
        return SYSTEM.format(name=OS_NAME, lang=lang_name(), rules=rules, now=now_text(),
                             character=CHARACTER.replace("OSNAME", OS_NAME))

    def _model(self, p):
        """The first preferred model this account can use (asked from the provider once)."""
        if p["name"] in self.model_for:
            return self.model_for[p["name"]]
        model = p["models"][0]
        if p["name"] == "gemini":
            self.model_for["gemini"] = gemini_model(self.session, p)
            return self.model_for["gemini"]
        if p["name"] not in ("openrouter", "custom") and p["format"] == "openai":
            try:
                r = self.session.get(p["url"] + "/models", headers={"Authorization": f"Bearer {p['key']}"}, timeout=20)
                ids = [m.get("id", "") for m in r.json().get("data", [])]
                found = next((m for m in p["models"] if m in ids), None)
                found = found or next((i for pref in PREFERRED for i in ids if pref in i.lower()), None)
                model = found or model
            except Exception:
                pass
        self.model_for[p["name"]] = model
        return model

    def _providers(self):
        now = time.time()
        providers = load_settings()["providers"]
        ready = [p for p in providers if self.cooldown.get(p["name"], 0) <= now]
        if not ready:
            back = min(self.cooldown.get(p["name"], now) for p in providers) if providers else now
            if not self.all_limited and self.notify:
                names = ", ".join(p["name"].capitalize() for p in providers)
                self.notify(f"The cloud brains ({names}) have reached their limit until about "
                            f"{time.strftime('%H:%M', time.localtime(back))}. I'm using the brains on this laptop meanwhile.")
            self.all_limited = True
            raise RuntimeError("all cloud brains have reached their limit for now; using the local brains")
        if self.all_limited:
            self.all_limited = False
            if self.notify:
                self.notify(f"The cloud brain is back ({ready[0]['name'].capitalize()}).")
        return ready

    def _post(self, p, path, body, headers):
        r = self.session.post(p["url"] + path, json=body, headers=headers, timeout=180)
        if r.status_code == 429 or r.status_code >= 500:
            wait = float(r.headers.get("retry-after", "0") or 0)
            self.cooldown[p["name"]] = time.time() + max(60, wait)
            raise LimitReached(f"{p['name']} {r.status_code}")
        if r.status_code >= 400:
            raise RuntimeError(f"{p['name']}: {readable_error(r)}")
        return r.json()

    def _chat(self, messages, tools=None):
        """One step with the first provider that answers; on a limit, the next one takes over."""
        from .tools import why_confidential   # 4.2: the whole prompt is checked right before it is sent, every step
        if CTX.confidential or why_confidential("the prompt for the cloud brain",
                                                json.dumps(messages, default=str, ensure_ascii=False)):
            CTX.confidential = True
            log("CLOUD", "Confidential material is in this request: it stays on this computer")
            raise Confidential("confidential material")
        last_error = None
        for p in self._providers():
            try:
                if p["format"] == "anthropic":
                    system = messages[0]["content"] if messages and messages[0]["role"] == "system" else ""
                    resp = self._post(p, "/v1/messages", {"model": self._model(p), "max_tokens": 1500, "system": system,
                                                          "messages": to_anthropic(messages[1:]),
                                                          **({"tools": anthropic_tools()} if tools else {})},
                                      {"x-api-key": p["key"], "anthropic-version": "2023-06-01"})
                    msg = from_anthropic(resp)
                else:
                    if p["name"] == "gemini":  # it refuses tool steps another provider made earlier in the task
                        messages = [_with_signature(m) for m in messages]
                    body = {"model": self._model(p), "messages": messages, "max_tokens": 1500}
                    if tools:
                        body["tools"] = tools
                    resp = self._post(p, "/chat/completions", body, {"Authorization": f"Bearer {p['key']}"})
                    msg = resp["choices"][0]["message"]
                if self.last_provider != p["name"]:
                    log("CLOUD", f"Cloud brain: {p['name']} ({self._model(p)})")
                self.last_provider = p["name"]
                return msg
            except LimitReached as e:
                log("CLOUD", f"{e}: switching to the next free provider")
                last_error = e
            except requests.RequestException as e:
                self.cooldown[p["name"]] = time.time() + 30
                last_error = e
        raise RuntimeError(f"no cloud brain available ({last_error})")

    def ask(self, text, stop=None, rules=""):
        """Agent loop: the cloud model calls tools on this laptop until the task is done."""
        with self.lock:
            records, reply = [], ""
            if stop is not None:
                CTX.stop = stop
            tools = openai_tools(select_tools(text, 22))  # fewer tokens per step: free tiers limit tokens per minute
            from .brain import earlier_note
            # the conversation so far as notes, so "it" and "that" make sense without redoing old requests
            messages = [{"role": "system", "content": self._system(rules) + memory_note(text) + earlier_note(recent_turns(text))},
                        {"role": "user", "content": text}]
            for _ in range(15):
                if stop is not None and stop.is_set():
                    break
                msg = self._chat(messages, tools)
                calls = msg.get("tool_calls") or []
                messages.append({"role": "assistant", "content": msg.get("content") or "", **({"tool_calls": calls} if calls else {})})
                reply = (msg.get("content") or "").strip()
                if not calls:
                    break
                for call in calls:
                    fn = call.get("function", {})
                    raw = fn.get("arguments")
                    try:
                        args = json.loads(raw or "{}") if isinstance(raw, str) else (raw or {})
                    except ValueError:
                        args = {}
                    out, _ = run_tool(fn.get("name", ""), args, records)
                    messages.append({"role": "tool", "tool_call_id": call.get("id", ""), "content": out[:3000]})
            if CTX.learning:
                CTX.learning.add(text, "cloud", records, reply)
            from .brain import strip_thinking
            return strip_thinking(reply) or ("Done." if CFG["language"] != "de" else "Erledigt.")

    def look(self, image_path, question):
        """Answer a question about a screenshot (needs a provider whose model can see images)."""
        data = base64.b64encode(open(image_path, "rb").read()).decode()
        msg = self._chat([{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{data}"}},
            {"type": "text", "text": f"This is the user's screen. {question} Answer in one or two short sentences."}]}])
        return (msg.get("content") or "").strip()

    def test(self):
        """Checks each provider with a tiny request. Returns one line per provider."""
        lines = []
        for p in load_settings()["providers"]:
            try:
                self.cooldown.pop(p["name"], None)
                self.model_for.pop(p["name"], None)
                if p["format"] == "anthropic":
                    self._post(p, "/v1/messages", {"model": self._model(p), "max_tokens": 5,
                                                   "messages": [{"role": "user", "content": "Say OK"}]},
                               {"x-api-key": p["key"], "anthropic-version": "2023-06-01"})
                else:
                    self._post(p, "/chat/completions", {"model": self._model(p), "max_tokens": 5,
                                                        "messages": [{"role": "user", "content": "Say OK"}]},
                               {"Authorization": f"Bearer {p['key']}"})
                lines.append(f"{p['name']}: works ({self._model(p)})")
            except Exception as e:
                lines.append(f"{p['name']}: not working: {str(e).removeprefix(p['name'] + ': ')[:220]}")
        return "\n".join(lines) or "No cloud key entered yet."


class LimitReached(Exception):
    pass


class Confidential(Exception):
    """Rule 6: confidential material (ACT_CONFIDENTIAL_WORDS) is in what would be sent. Nothing goes out; the local brain takes over."""


def _with_signature(m):
    """Gemini needs a 'thought signature' on every earlier tool step; steps made by another provider
    get Google's documented placeholder, so Gemini can take over a task halfway (version 30)."""
    if m.get("role") != "assistant" or not m.get("tool_calls"):
        return m
    calls = []
    for c in m["tool_calls"]:
        if not (c.get("extra_content") or {}).get("google", {}).get("thought_signature"):
            c = {**c, "extra_content": {"google": {"thought_signature": "skip_thought_signature_validator"}}}
        calls.append(c)
    return {**m, "tool_calls": calls}


def to_anthropic(messages):
    """OpenAI-style history to Anthropic's format (for a custom Anthropic provider)."""
    out = []
    for m in messages:
        if m["role"] == "tool":
            block = {"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m["content"]}
            if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
                out[-1]["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
        elif m["role"] == "assistant" and m.get("tool_calls"):
            blocks = [{"type": "text", "text": m["content"]}] if m.get("content") else []
            for c in m["tool_calls"]:
                args = c["function"].get("arguments")
                blocks.append({"type": "tool_use", "id": c["id"], "name": c["function"]["name"],
                               "input": json.loads(args) if isinstance(args, str) else (args or {})})
            out.append({"role": "assistant", "content": blocks})
        else:
            out.append({"role": m["role"], "content": m["content"]})
    return out


def from_anthropic(resp):
    text = " ".join(b.get("text", "") for b in resp.get("content", []) if b.get("type") == "text").strip()
    calls = [{"id": b["id"], "type": "function", "function": {"name": b["name"], "arguments": json.dumps(b.get("input") or {})}}
             for b in resp.get("content", []) if b.get("type") == "tool_use"]
    return {"content": text, **({"tool_calls": calls} if calls else {})}


class HybridBrain:
    """The local brain for everyday requests; the cloud brain for big multi-step tasks, when you ask for it
    ("use the cloud"), and when the local brain couldn't finish. Keys can be added at any time."""

    ASK_CLOUD = ("use the cloud", "cloud brain", "think harder", "ask the cloud", "nutze die cloud")

    def __init__(self, local, cloud, confirm=None, announce=None):
        self.local, self.cloud = local, cloud
        if getattr(cloud, "notify", "absent") is None:
            cloud.notify = lambda text: log("CLOUD", text) or (announce and not quiet_night(datetime.now()) and announce(text))
        self.confirm, self.announce = confirm, announce
        self.lock = local.lock
        self.llm = local.llm
        self.last_used = "local"

    @property
    def label(self):
        return f"{self.local.label} + {self.cloud.label}" if configured() else self.local.label

    def learn_pending(self, deep=True):
        self.local.learn_pending(deep)

    def _use_cloud(self, text, stop):
        from .brain import EXTRA_ACT_RULES
        self.last_used = "cloud"
        if self.announce:
            self.announce("Using the cloud." if CFG["language"] != "de" else "Ich nutze die Cloud.")
        return self.cloud.ask(text, stop, rules="\n".join(f"- {r}" for r in EXTRA_ACT_RULES))

    def confidential(self, text):
        """Rule 6: one check for everything that would be sent: the request, the conversation, what the last steps
        found, remembered facts, and anything a tool touched in this request (also paths with a confidential name)."""
        from .tools import RECENT_RESULTS, why_confidential
        if CTX.confidential or why_confidential("the request", text):
            return True
        parts = [("what the last steps found", r) for r in RECENT_RESULTS]
        try:
            parts += [("the conversation", m["text"]) for m in (CTX.conversation() if CTX.conversation else [])[-10:]]
            parts += [("remembered facts", f) for f in CTX.memory.relevant(text or "")]
            if CTX.rag is not None:   # what memory would bring up, with the files it came from
                for t_, meta, sim in CTX.rag.search(text or "", k=6):
                    if sim >= 0.3:
                        parts += [("memory search", t_),
                                  ("a remembered file", " ".join(str(v) for v in (meta or {}).values()))]
        except Exception:
            pass
        return any(why_confidential(where, str(p)) for where, p in parts)

    def cloud_blocked(self, text):
        if self.confidential(text):
            log("CLOUD", "Confidential material is part of this request: it stays on this computer")
            return True
        return False

    def _cloud_allowed(self, why, text=""):
        if not configured() or not online() or self.cloud_blocked(text):
            return False
        if mode() == "auto":
            return True
        ask = CTX.ask_user or self.confirm   # 4.2: asks every time, a remembered yes doesn't count
        return bool(mode() == "ask" and ask and ask(why))

    def ask(self, text, stop=None):
        with self.lock:
            self.last_used = "local"
            CTX.confidential = False
            CTX.request_text = text
            stop = stop or threading.Event()
            CTX.stop = stop   # 3.6: long steps (downloads, installs) end early when you press Stop
            mode = CFG.get("brain_mode", "hybrid")
            if mode == "local":
                return self.local.ask(text, stop)
            if mode == "cloud_first" and configured() and online() and not self.cloud_blocked(text):
                try:
                    return self._use_cloud(text, stop)
                except Exception as e:  # offline or at the free limit: the local brain takes over
                    log("CLOUD", f"Cloud not available ({str(e)[:80]}), using the local brain")
                    self.last_used = "local"
                    return self.local.ask(text, stop)
            if any(phrase in text.lower() for phrase in self.ASK_CLOUD) and configured() and online() \
                    and not self.cloud_blocked(text):
                try:
                    return self._use_cloud(text, stop)
                except Exception as e:
                    log("ERROR", f"cloud: {e}")
                    self.last_used = "local"
            route = self.local.route(text)
            if route.get("mode") == "plan" and self._cloud_allowed("This is a bigger task. Should I use the cloud brain?", text):
                try:
                    return self._use_cloud(text, stop)
                except Exception as e:
                    log("ERROR", f"cloud: {e}; doing it locally")
                    self.last_used = "local"
            reply = self.local.run_routed(text, route, stop)
            if not self.local.last_ok and not stop.is_set() and self._cloud_allowed("I couldn't finish that. Try the cloud brain?", text):
                try:
                    return self._use_cloud(text, stop)
                except Exception as e:
                    log("ERROR", f"cloud: {e}")
            if not self.local.last_ok and configured() and not online():
                reply += OFFLINE_NOTE["de" if CFG["language"] == "de" else "en"]
            return reply
