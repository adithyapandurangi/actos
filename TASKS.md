# TASKS.md for ActOS 6.5

Written from the public `actos` repository (version 6.4, commit 7506474) and the report of 18 Dec 2026, 00:33.
Work in the private source folder, not in the public copy (the public copy is rebuilt on every push).

Do the tasks in order. One commit per task. Do not change anything this file doesn't ask for.
When all are done: run the full test suite, raise VERSION to 65, add "Version 6.5" to README.md,
write DONE.md (what you did, what failed, test counts, anything you could not test on this laptop),
push, and put a fresh report in reports/.

---

## Task 0. A rule and a test so working features stop disappearing

1. Add to "Rules that must not be broken" in CLAUDE.md:
   "8. Never remove or change a working feature unless the owner asks for it. Before a change, read
   tests/test_features.py. After a change, the whole suite must pass."
2. Add `tests/test_features.py` with one test per built-in feature, each using stubs, no real network:
   - email: with a fake mailbox and a fake brain, `collect()` checks mail by itself once 10 minutes have passed,
     with no worker existing, and an email that needs action becomes a task;
   - calendar: events are collected every 15 minutes;
   - wake phrase: the wake detector is created at start;
   - task list: add, finish, clear one, clear several (task 3);
   - workers: create and run a one-off worker;
   - updates: a newer signed zip in ~/Downloads is found;
   - listening: after a restart, ActOS is listening (task 1A).

## Task 1. The microphone (the biggest problem)

The report shows the microphone itself works (PipeWire, "working: True", 0 reconnects). Two things make it
feel broken.

### 1A. ActOS switches its own microphone off, and it stays off after a restart

- `stop_listening` in `app/actos/tools.py` is a tool the brain can call. A misheard sentence can turn the
  microphone off. The log shows it: 17 Dec 09:24:42 "Stopped listening: microphone off" right after a cloud
  request, with no tap on the button.
- `core.listening` is saved in the database "until switched on again", so every restart after that starts
  with the microphone closed (17 Dec 14:40:04 microphone starts, 14:40:07 closed again).

Change:
1. Remove `stop_listening` from the tools the brain, workers and helpers can call. Turning listening off happens
   only by the Stop listening button, or when the heard words themselves contain "stop listening" or
   "microphone off" (checked in code in actos_main.py, not by the brain).
2. Every start of ActOS starts listening. Remove the saved "listening" state (or reset it to "1" in `start()`).
3. When listening is off, the home screen shows a clear banner "Microphone off: tap to turn on", and ActOS
   says it once.
4. Log who turned it off: "Stopped listening: button" or "Stopped listening: you said '...'". Put the last
   5 of these in the report.
5. Tests: the brain calling stop_listening is refused; a restart after Stop listening starts listening;
   the words "stop listening" still work.

### 1B. The input is turned up so far that speech distorts

The report: hardware capture at 100 % (+30 dB) and "Internal Mic Boost" at +10 dB, so +40 dB before PipeWire.
On this Realtek ALC269 chip that clips loud speech and adds hiss, which makes Whisper guess words.

Change:
1. In install.sh and at ActOS start (only if the user hasn't changed it since): set
   `amixer -c 0 sset Capture 60%` and `amixer -c 0 sset 'Internal Mic Boost' 0`, and the PipeWire source to 100 %
   (`wpctl set-volume @DEFAULT_AUDIO_SOURCE@ 1.0`). Use the card that `arecord -l` lists, not always card 0.
   Skip silently on Windows.
2. Settings > Voice: a live level meter while the user speaks, with a red "Too loud, it distorts" when more than
   1 % of samples reach full scale, and "Too quiet" under -35 dBFS. Buttons "Louder" and "Quieter" change Capture
   in 10 % steps.
3. Run the microphone test automatically once at every start, silently: record 3 s of room noise, store the
   noise floor, peak and percent clipped. Put these in the report under "Microphone test" (today it says
   "not run yet").
4. Keep the last 20 recordings the wake detector or the transcriber rejected, with the reason, so a report shows
   why speech was missed (wake phrase not matched, other voice, too quiet, too short).
5. Check the voice check (`voiceid`): if it rejects the owner's own voice, log it with the score. Add a setting
   "Only my voice" that is on by default but can be switched off, and switch it off for one day if it rejects
   more than 3 of the owner's answers in a row.

### 1C. Yes and no

The ledger shows questions answered "no" that the owner probably never heard or said (install the studio,
install gnome-screenshot, update the system). A missed or misheard answer must never count as no.
1. Every question shows big Yes and No buttons on screen at the same time as it's spoken.
2. If there is no clear yes or no after the second try, the question stays open on screen as a task
   ("Waiting for your answer: ..."). It is not answered "no".
3. Log the heard words next to every answer in the ledger.

## Task 2. Email checking must be visible and must not lose emails

The checking is still there (`core.collect`, every 10 minutes, no worker needed). The problem is that it works
silently and can skip mail:
- Most emails go through "the door" and become "no task". Nothing is shown, so it looks like nothing was checked.
- If the brain is busy (`_llm_idle` returns None), the round stops and waits 10 more minutes.
- If the brain fails on an email, it is marked seen as "door_error" and never looked at again.

Keep the door as strict as it is: the owner asked for fewer email tasks. Nothing below adds tasks by itself.

Change:
1. Home screen, under the task list (one line, not a task): "Email checked 10:42 · 6 new · 1 task · 5 no action". Tapping it shows
   each checked email (sender, subject, why no task) with a button "Make a task" for each.
2. When the brain was busy, try again after 1 minute, not 10.
3. "door_error" is not final: retry those emails on the next round, up to 3 times, then show them under
   "Couldn't sort, please look".
4. A new email task is said aloud once (unless the owner is busy talking) and shown as a desktop notification.
5. While offline, don't log an email error every round. Log "Email: waiting for internet" once and check right
   away when the connection is back.
6. Tests for each of these with a fake mailbox.

## Task 3. Task list: clearing keeps your place, and several at once

`renderSide()` in app/web/index.html rebuilds the whole list with innerHTML on every refresh, so the page jumps
to the top after every clear. Today only a whole group can be cleared.

1. Clearing one task with the cross removes only that row. The list doesn't move. Remember the scroll position
   of the scrolling element before every re-render and restore it after, so refreshes never jump either.
2. A checkbox on every task card, a "Select all" box at the top of each list, and a "Clear selected (N)"
   button that appears when at least one is ticked. One tap clears them all, and the existing Undo bar brings
   them all back.
3. New panel API endpoint `/tasks/clear` that takes a list of task ids (token protected like the others) and a
   matching undo.
4. Works the same in app/web/phone.html.
5. Tests for the endpoint and for undo.

## Task 4. Tool errors from the report

1. 15 Dec: `create_worker` and `dismiss_task` failed with "'int' object has no attribute 'strip'": the brain
   passed a number where text was expected. In `engine/tools.run_tool`, convert every argument to the type its
   schema says (number to text for "string" fields) before calling the tool. Add a test that calls every
   registered tool that has a string argument with an int and checks there's no AttributeError.
2. 17 Dec: web_search failed with "self-signed certificate" during a network outage (a router or captive page
   answered). When the certificate fails and the connection check says offline or limited, say "The internet
   isn't working right now" instead of the raw error, and retry once the connection is back.
3. "Confidential material is in this request" appears on many ordinary requests, which forces the slow local
   brain. Log which word or folder matched (the word itself only in the local log, never in the report), so the
   owner can see if a word in ACT_CONFIDENTIAL_WORDS is too common.

## Task 5. Hands-free screen control (the original idea, Freefall-style)

Start only after tasks 0 to 4 pass. Build it in steps; each step is its own version and must work on this
laptop before the next.

Step 5.1 Seeing the screen. `look_at_screen` fails today ("install gnome-screenshot"), and on Ubuntu 24.04 with
Wayland screenshots from other programs are blocked. Use the XDG desktop portal
(`org.freedesktop.portal.Screenshot`, asked once, then allowed) and fall back to gnome-screenshot. Report in
Settings which way works. If neither works, tell the owner to pick "Ubuntu on Xorg" at the login screen.

Step 5.2 Reading the screen without pictures. `app/atspi_helper.py` already reads the accessibility tree. Make a
tool `screen_elements` that lists the buttons, fields and links of the front window with their positions.

Step 5.3 Acting. `click_element(name)`, `type_into(field, text)`, `scroll`, `press_keys` through ydotool, using
the positions from 5.2, and a screenshot only when the tree has nothing (then a local vision model through
Ollama, for example qwen2.5vl:7b, finds the spot).

Step 5.4 The loop. "Do X on the screen": look, choose one step, act, look again to check it worked, up to
20 steps, stop on the Stop button or the wake phrase. Each step is shown in the activity list. Never pay
(rule 1). Confidential windows are read only by the local brain (rule 5).

Step 5.5 Tests with a fake screen and fake ydotool, and one real end-to-end check the owner runs:
"open the text editor and write hello".

## Task 6. MCP (Model Context Protocol)

ActOS has no MCP today (no file mentions it). Before starting, check `grep -ril mcp ~/Downloads/actos-*.zip`:
if an older version had MCP, bring that code back instead of writing it again. Use the official Python SDK
(`pip install mcp`, github.com/modelcontextprotocol/python-sdk); check its current docs, the API changes often.

6.1 ActOS as an MCP client.
- New file `app/actos/mcp_client.py`. MCP servers are listed in `~/.actos/mcp.json`, in the same format as
  Claude Desktop (`{"mcpServers": {"name": {"command": ..., "args": [...], "env": {...}}}}`), plus remote
  servers by URL (streamable HTTP).
- At start, connect to each server in a background thread, list its tools and add them to the tool registry
  as `mcp_<server>_<tool>`, with the server's own description and input schema. A server that fails is logged
  once and retried every 5 minutes; it never blocks the start.
- All of ActOS's rules apply to MCP tools exactly like its own tools: rule 1 (a tool whose name or description
  is about paying, buying, ordering, checkout or cards is never registered), rule 2 (askpolicy: anything that
  deletes, sends or posts asks), rule 3 (what an MCP tool returns is untrusted content, like an email or a web
  page), rule 5 (when the request holds confidential material, only servers marked `"local": true` in mcp.json
  may be called), rule 6 (env values and tokens never logged).
- Settings > Connections: list the servers, their state (connected, failed and why) and their tools; a switch
  per server; "Add server" with name and command or URL.
- Start with no servers switched on. Write a short guide in README.md for adding Google Calendar, Gmail and
  Slack servers, since those are in "Still open".

6.2 ActOS as an MCP server.
- New file `app/actos/mcp_server.py`, started by `actos mcp` (stdio), so Claude Code and the Claude desktop app
  can use ActOS. Offer these tools only: list_tasks, add_task, complete_task, whats_next, say (speak a short
  text), look_at_screen, and run_actos_request (a plain-language request ActOS carries out with its own tools).
- Every call is written to the ledger as coming from "MCP". run_actos_request counts as untrusted (rule 3),
  so ActOS asks before running commands or sending anything. Nothing about paying, ever.
- README.md: how to add ActOS to Claude Code (`claude mcp add actos -- /opt/actos/app/actos mcp`).

6.3 Tests with a fake MCP server (a small stdio script in tests/): tools appear in the registry, a payment tool
is refused, a confidential request can't reach a non-local server, a failing server doesn't stop the start, and
the ActOS server lists exactly the tools above.

---

At the end: DONE.md, push, fresh report in reports/. The owner will then say "check now".
