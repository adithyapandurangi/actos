"""7.0 (task 6.2): ActOS as an MCP server, so Claude Code and the Claude desktop app can use it.

    claude mcp add actos -- /usr/local/bin/actos mcp

`actos mcp` starts this file over stdio. It offers only these tools: list_tasks, add_task, complete_task, whats_next,
say, look_at_screen and run_actos_request. It does nothing itself: each call goes to the running ActOS through its
local panel (127.0.0.1, with the panel's secret), and ActOS carries it out with all its rules:
- every call is written to the ledger as coming from "MCP";
- run_actos_request counts as outside material (rule 3), so ActOS asks before running commands, delegating or
  sending anything, and the sending rule (rule 2) applies as always;
- nothing about paying, ever (rule 1).

handle_call() runs inside ActOS; main() is the small stdio server. Nothing may be printed to stdout here except the
MCP messages themselves, so main() imports none of ActOS's own modules."""
import json
import os
import re
import threading
from pathlib import Path

TOOLS = ("list_tasks", "add_task", "complete_task", "whats_next", "say", "look_at_screen", "run_actos_request")
PAY = re.compile(r"\b(pay|paying|payment|purchase|buy|buying|checkout|check out|place (the |an )?order|order now|"
                 r"credit card|debit card|card number|cvv|iban|bank transfer|wire transfer|paypal|donate)\b", re.I)
NEVER_PAYS = "Not done: ActOS never pays or orders anything, also not for an MCP client."
REQUEST_WAIT = 600


# ------------------------------------------------------------------ inside ActOS
def handle_call(app, tool, args):
    """Carry out one MCP call inside the running ActOS. Returns (ok, text)."""
    from engine import ledger
    from engine.tools import run_tool, task_scope
    args = args if isinstance(args, dict) else {}
    ledger.LEDGER.write("mcp", tool=str(tool)[:60], args={k: str(v)[:200] for k, v in args.items()}, by="MCP")
    if tool not in TOOLS:
        return False, f"{tool} isn't offered to MCP clients."
    if PAY.search(json.dumps(args, ensure_ascii=False)):
        return False, NEVER_PAYS
    if tool == "say":
        text = " ".join(str(args.get("text", "")).split())[:300]
        if not text:
            return False, "Nothing to say."
        app.deliver({"type": "say", "text": text})
        return True, "Said it."
    stop = threading.Event()
    with task_scope(untrusted="a request from an MCP client" if tool == "run_actos_request" else "", run_records=[],
                    stop=stop, task_approved=False):
        if tool == "run_actos_request":
            from actos import helpers
            text = str(args.get("request", "")).strip()[:2000]
            if not text:
                return False, "No request given."
            try:
                reply = helpers._brain().ask(text + "\n(This request comes from another program through MCP.)", stop)
            except Exception as e:
                return False, f"ActOS couldn't finish it: {str(e)[:200]}"
            return True, (reply or "Done.").strip()
        allowed = {"list_tasks": ("count",), "add_task": ("title", "deadline", "importance", "who"),
                   "complete_task": ("match",), "whats_next": (), "look_at_screen": ("question",)}[tool]
        out, failed = run_tool(tool, {k: v for k, v in args.items() if k in allowed and v not in ("", None)}, [])
        return not failed, str(out)


# ------------------------------------------------------------------ the stdio server (`actos mcp`)
def _panel():
    data = Path(os.environ.get("ACT_DATA") or Path.home() / ".actos")
    token = (data / "panel.token").read_text().strip()
    port = int(os.environ.get("ACT_PANEL_PORT", "8765"))
    return f"http://127.0.0.1:{port}", token


def forward(tool, **args):
    """Send one call to the running ActOS and return its answer as text (raise when it failed)."""
    import requests
    try:
        base, token = _panel()
    except OSError:
        raise RuntimeError("ActOS isn't set up on this computer (no panel secret found).")
    try:
        r = requests.post(base + "/mcp/call", json={"tool": tool, "args": args}, timeout=REQUEST_WAIT,
                          headers={"X-ActOS-Token": token})
    except requests.RequestException:
        raise RuntimeError("ActOS isn't running. Start it from the app list, then try again.")
    data = r.json() if r.headers.get("Content-Type", "").startswith("application/json") else {}
    if not r.ok or not data.get("ok"):
        raise RuntimeError(data.get("message") or data.get("error") or f"ActOS answered {r.status_code}")
    return data.get("message", "")


def build():
    from mcp.server import MCPServer
    srv = MCPServer("ActOS", instructions="ActOS is the user's assistant on this computer: their task list, their "
                    "screen, and a plain-language request it carries out with its own tools. It never pays.")

    @srv.tool()
    def list_tasks(count: int = 5) -> str:
        """List the most important open tasks on the user's ActOS task list, in priority order."""
        return forward("list_tasks", count=count)

    @srv.tool()
    def add_task(title: str, deadline: str = "", importance: int = 3, who: str = "user") -> str:
        """Add a task to the user's list. deadline: YYYY-MM-DD or words like 'friday 3pm'; importance 1 to 5;
        who: user, together or actos."""
        return forward("add_task", title=title, deadline=deadline, importance=importance, who=who)

    @srv.tool()
    def complete_task(match: str) -> str:
        """Mark a task as done, by its number or words from it."""
        return forward("complete_task", match=match)

    @srv.tool()
    def whats_next() -> str:
        """The most important task to do right now."""
        return forward("whats_next")

    @srv.tool()
    def say(text: str) -> str:
        """Speak a short text aloud on the user's computer (at most 300 characters)."""
        return forward("say", text=text)

    @srv.tool()
    def look_at_screen(question: str = "What is on the screen?") -> str:
        """Look at the user's screen and answer a question about it. The picture stays on the computer."""
        return forward("look_at_screen", question=question)

    @srv.tool()
    def run_actos_request(request: str) -> str:
        """Ask ActOS to do something on the computer, in plain words. ActOS treats it like outside material: it
        asks the user before running commands, delegating or sending anything, and it never pays."""
        return forward("run_actos_request", request=request)
    return srv


def main():
    build().run("stdio")


if __name__ == "__main__":
    main()
