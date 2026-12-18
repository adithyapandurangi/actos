"""7.0 (task 6.1): ActOS as an MCP client. MCP servers give ActOS more tools (a calendar, Slack, a database ...).

Servers are listed in ~/.actos/mcp.json in the same format as the Claude desktop app, plus remote servers by URL:

    {"mcpServers": {"files": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "~/Documents"],
                              "env": {}, "local": true},
                    "remote": {"url": "https://example.com/mcp"}}}

"enabled": false switches a server off; "local": true says the server runs on this computer and keeps data here.
At start each server is connected in the background; its tools join the registry as mcp_<server>_<tool>. A server
that fails is logged once and tried again every 5 minutes; it never holds up the start.

All of ActOS's rules apply (CLAUDE.md):
- rule 1: a tool about paying, buying, ordering, checkout or cards is never registered;
- rule 2: a tool that sends, posts or deletes asks first;
- rule 3: what an MCP tool returns is outside material, like an email or a web page;
- rule 5: while a request holds confidential material, only servers marked "local" may be called;
- rule 6: env values and tokens are never logged (only the server's name and its program's name).
Uses the official Python SDK (mcp 2.x: Client, StdioServerParameters)."""
import json
import os
import re
import shlex
import threading
import time

from engine.askpolicy import PAYING
from engine.config import DATA
from engine.tools import CONFIDENTIAL, CTX, GUARDED, READS_OUTSIDE, REGISTRY
from engine.ui import log

CONFIG = DATA / "mcp.json"
RETRY = 300               # seconds between tries for a server that failed
CONNECT_WAIT = 45         # seconds a server may take to start and answer
CALL_WAIT = 120           # seconds one tool call may take
STATE = {}                # server name -> {"state", "error", "tools", "tried"}
_LIVE = {}                # server name -> (client, context manager)
_LOCK = threading.RLock()
_PORTAL = [None]
PAY_WORDS = {"pay", "payment", "payments", "purchase", "buy", "checkout", "order", "orders", "card", "cards", "bank",
             "wallet", "billing", "donate", "invoice", "transfer", "charge"}
SEND_WORDS = {"send", "post", "publish", "upload", "reply", "forward", "share", "submit", "tweet", "comment", "message",
              "email", "invite", "postmessage"}
DELETE_WORDS = {"delete", "remove", "trash", "erase", "purge", "destroy", "drop", "unlink", "wipe"}


def available():
    try:
        import mcp  # noqa: F401
        return True
    except ImportError:
        return False


def slug(text):
    return re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_") or "x"


def words(text):
    return set(re.split(r"[^a-z]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", str(text)).lower())) - {""}


def pays(name, description=""):
    """Rule 1: a tool about paying is never offered to the brain."""
    return bool(words(name) & PAY_WORDS) or bool(PAYING.search(description or ""))


def kind_of(name):
    """Rule 2: "send" or "delete" for tools that send, post or delete (by their name), else ""."""
    w = words(name)
    if w & DELETE_WORDS:
        return "delete"
    if w & SEND_WORDS and not w & {"get", "list", "read", "search", "find", "fetch"}:
        return "send"
    return ""


# ------------------------------------------------------------------ the settings file
def load():
    try:
        data = json.loads(CONFIG.read_text())
        servers = data.get("mcpServers", {})
        return servers if isinstance(servers, dict) else {}
    except (OSError, ValueError):
        return {}


def save(servers):
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG.with_suffix(".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)   # env values may hold tokens
    with os.fdopen(fd, "w") as f:
        json.dump({"mcpServers": servers}, f, indent=2)
    os.replace(tmp, CONFIG)


def enabled(cfg):
    return cfg.get("enabled", True) is not False


def describe(name, cfg):
    """How a server is started, for the log and Settings: never its env values or tokens (rule 6)."""
    if cfg.get("url"):
        return f"{name} ({re.sub(r'[?#].*$', '', str(cfg['url']))})"
    return f"{name} ({os.path.basename(str(cfg.get('command', '?')))})"


# ------------------------------------------------------------------ connecting
def _portal():
    if _PORTAL[0] is None:
        from anyio.from_thread import start_blocking_portal
        cm = start_blocking_portal()
        _PORTAL[0] = (cm, cm.__enter__())
    return _PORTAL[0][1]


def _transport(cfg):
    if cfg.get("url"):
        return str(cfg["url"])
    from mcp import StdioServerParameters
    env = {k: os.path.expanduser(str(v)) for k, v in (cfg.get("env") or {}).items()}
    return StdioServerParameters(command=os.path.expanduser(str(cfg["command"])),
                                 args=[os.path.expanduser(str(a)) for a in cfg.get("args", [])],
                                 env=env or None, cwd=cfg.get("cwd"))


def _open(cfg):
    """Start the server and keep its connection open in the background event loop. Returns (client, cm)."""
    from mcp import Client
    cm = _portal().wrap_async_context_manager(Client(_transport(cfg), read_timeout_seconds=CALL_WAIT))
    return cm.__enter__(), cm


def _with_timeout(fn, seconds):
    box = {}

    def go():
        try:
            box["value"] = fn()
        except BaseException as e:   # the server's own errors, reported to the caller
            box["error"] = e
    worker = threading.Thread(target=go, daemon=True)
    worker.start()
    worker.join(seconds)
    if worker.is_alive():
        raise TimeoutError(f"no answer in {seconds} s")
    if "error" in box:
        raise box["error"]
    return box["value"]


def connect(name, cfg):
    """Connect one server and register its tools. Never raises: a failure is noted in STATE."""
    st = STATE.setdefault(name, {"state": "off", "error": "", "tools": [], "tried": 0.0})
    st.update(state="connecting", tried=time.time())
    try:
        client, cm = _with_timeout(lambda: _open(cfg), CONNECT_WAIT)
        tools = _with_timeout(lambda: _portal().call(client.list_tools).tools, CONNECT_WAIT)
    except Exception as e:
        error = str(e).strip()[:200] or type(e).__name__
        if st.get("error") != error:   # logged once per kind of failure
            log("SYSTEM", f"MCP server {describe(name, cfg)} didn't connect: {error}. Trying again every 5 minutes.")
        st.update(state="failed", error=error)
        return False
    with _LOCK:
        _LIVE[name] = (client, cm)
    added, refused = register(name, cfg, tools)
    st.update(state="connected", error="", tools=added, refused=refused)
    log("SYSTEM", f"MCP server {describe(name, cfg)} connected: {len(added)} tool(s)"
                  + (f", {len(refused)} about paying left out" if refused else ""))
    return True


def disconnect(name):
    with _LOCK:
        live = _LIVE.pop(name, None)
    unregister(name)
    if live:
        try:
            _with_timeout(lambda: live[1].__exit__(None, None, None), 10)
        except Exception:
            pass
    STATE.setdefault(name, {}).update(state="off", tools=[])


# ------------------------------------------------------------------ tools
def text_of(result):
    """An MCP tool result as text for the brain."""
    parts = []
    for item in getattr(result, "content", None) or []:
        if getattr(item, "text", None) is not None:
            parts.append(item.text)
        else:
            parts.append(f"[{type(item).__name__.replace('Content', '').lower() or 'item'}]")
    if not parts and getattr(result, "structured_content", None) is not None:
        parts.append(json.dumps(result.structured_content, ensure_ascii=False)[:4000])
    return "\n".join(parts).strip() or "(no answer)"


def call(name, tool, args):
    with _LOCK:
        live = _LIVE.get(name)
    if not live:
        raise RuntimeError(f"the MCP server {name} isn't connected right now")
    client = live[0]
    result = _with_timeout(lambda: _portal().call(client.call_tool, tool, args, CALL_WAIT), CALL_WAIT + 10)
    text = text_of(result)
    if getattr(result, "is_error", False):
        raise RuntimeError(f"{name}: {text[:300]}")
    return text


def _make(server, tool, cfg, kind):
    def fn(**args):
        payload = json.dumps(args, default=str, ensure_ascii=False)
        if (CTX.confidential or CONFIDENTIAL.search(payload)) and not cfg.get("local"):   # rule 5
            CTX.confidential = True
            return (f"Not done: confidential material stays on this computer, and the MCP server {server} isn't "
                    "marked as local.")
        if kind:   # rule 2: asked through the same chain as ActOS's own tools (one yes per task)
            brief = ", ".join(f"{k}={str(v)[:60]}" for k, v in args.items())
            question = (f"This sends or posts something in your name: {tool} on {server} ({brief}). Should I do it?"
                        if kind == "send" else f"Delete with {server}: {tool} ({brief})?")
            ask = CTX.confirm or CTX.ask_user
            if not ask or not ask(question):
                return "The user did not approve this step, so it was not done."
            CTX.approved_call = True
        return call(server, tool, args)
    return fn


def register(server, cfg, tools):
    added, refused = [], []
    for t in tools:
        if pays(t.name, t.description or ""):
            refused.append(t.name)
            continue
        full = f"mcp_{slug(server)}_{slug(t.name)}"[:64]
        schema = dict(t.input_schema or {})
        REGISTRY[full] = {"name": full, "fn": _make(server, t.name, cfg, kind_of(t.name)),
                          "description": f"[{server}, MCP] " + (t.description or t.name)[:600],
                          "schema": {"type": "object", "properties": schema.get("properties") or {},
                                     "required": list(schema.get("required") or [])},
                          "mcp": server}
        READS_OUTSIDE[full] = f"the {server} connection (MCP)"   # rule 3
        GUARDED.add(full)
        added.append(full)
    return added, refused


def unregister(server):
    for full in [n for n, t in REGISTRY.items() if t.get("mcp") == server]:
        REGISTRY.pop(full, None)
        READS_OUTSIDE.pop(full, None)
        GUARDED.discard(full)


# ------------------------------------------------------------------ start, settings
def start():
    """At ActOS's start: connect every switched-on server in the background and keep trying failed ones."""
    if not CONFIG.exists():
        save({})   # no servers until the owner adds one
    if not available():
        for name in load():
            STATE[name] = {"state": "failed", "error": "the MCP library isn't installed yet: update ActOS once",
                           "tools": [], "tried": time.time()}
        return
    threading.Thread(target=_keeper, daemon=True, name="mcp").start()


def _keeper():
    while True:
        for name, cfg in list(load().items()):
            st = STATE.get(name, {})
            if not enabled(cfg) or st.get("state") in ("connected", "connecting"):
                continue
            if st.get("state") == "failed" and time.time() - st.get("tried", 0) < RETRY:
                continue
            threading.Thread(target=connect, args=(name, cfg), daemon=True).start()
        time.sleep(20)


def servers():
    """For Settings > Connections: no env values, no tokens."""
    out = []
    for name, cfg in load().items():
        st = STATE.get(name, {})
        out.append({"name": name, "how": describe(name, cfg), "enabled": enabled(cfg), "local": bool(cfg.get("local")),
                    "state": st.get("state", "off") if enabled(cfg) else "off", "error": st.get("error", ""),
                    "tools": [n for n in st.get("tools", []) if n in REGISTRY], "refused": st.get("refused", [])})
    return out


def add(name, command="", url="", local=False):
    name = slug(name)
    if not command and not url:
        return False, "Give a command or an address."
    if url and not re.match(r"^https?://", url):
        return False, "The address must start with https:// (or http:// on this computer)."
    servers_ = load()
    if url:
        cfg = {"url": url.strip()}
    else:
        parts = shlex.split(command)
        cfg = {"command": parts[0], "args": parts[1:]}
    cfg.update(local=bool(local), enabled=True)
    servers_[name] = cfg
    save(servers_)
    if available():
        threading.Thread(target=connect, args=(name, cfg), daemon=True).start()
    return True, f"Added {name}. Connecting…"


def switch(name, on):
    servers_ = load()
    if name not in servers_:
        return False, "That server isn't in the list."
    servers_[name]["enabled"] = bool(on)
    save(servers_)
    if on:
        STATE.setdefault(name, {})["tried"] = 0.0
        if available():
            threading.Thread(target=connect, args=(name, servers_[name]), daemon=True).start()
        return True, f"{name} is on."
    disconnect(name)
    return True, f"{name} is off."


def remove(name):
    servers_ = load()
    if servers_.pop(name, None) is None:
        return False, "That server isn't in the list."
    save(servers_)
    disconnect(name)
    STATE.pop(name, None)
    return True, f"Removed {name}."
