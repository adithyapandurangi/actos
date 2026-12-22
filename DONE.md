# DONE.md: what was done from TASKS.md

All tasks in TASKS.md (0 to 6) are built, tested, installed on the laptop (now 7.4) and pushed.

Written by Claude Code while the owner was asleep (18 to 19 Dec 2026). Each task is one commit in the public
repository; the commit body says why, which files, and the test counts.

## Version 6.5 (tasks 0 to 4 and the ask policy)

| Task | What was done | Commit |
|------|---------------|--------|
| 0 | tests/test_features.py: one test per built-in feature (email every 10 min, calendar every 15 min, wake detector at start, add/done/drop/undo, one-off worker, update zip found, listening after a restart, clear several). Rule 8/9 in both CLAUDE.md files. | Task 0 |
| 1A | The brain can't switch the microphone off any more (stop_listening tool removed). Saying "stop listening" still works. Banner "Microphone off: tap to turn on". Report lists the last 5 switches with the reason. | 9cf6692 |
| 1B | engine/miclevels.py: Capture 60 %, boost 0 at start, user's own levels kept, ACT_MIC_LEVELS=off. Level meter and Quieter/Louder in Settings > Voice. Room check at start. "Only my voice" switch, pauses itself for a day after 4 turned-away answers. Missed speech in the report. | 91cb85a |
| 1C | Two spoken tries, then 2 minutes on the screen, then "Waiting for your answer: ..." on the task list. Only a real no is a no. | 39c1caf |
| 2 | Email every 10 minutes even when the brain is busy (retry after 1 minute), door errors retried 3 times then "Couldn't sort, please look", last-check line under the task lists, announcement and desktop notification for new email tasks. | fb26fff |
| 3 | Clear several tasks (ticks, select a whole list, Undo), the list keeps its scroll place; also on the phone page. | d36ccab |
| 4 | Arguments converted to the schema's type (create_worker and dismiss_task no longer fail on a number). Web search in an outage says "The internet isn't working right now" and retries once when back. The local log names the confidential word that matched; the report hides it. | a3e6e8a |
| Ask | ActOS asks before sending or posting (Send/Post/Publish/Submit/Reply buttons, Ctrl+Enter, mail, curl POST/upload, git push, gh create, scp, twine/npm publish). | 12c1456 |

Tests: 940 in the source suite, all passed (936 passed and 4 skipped in the public copy). Task 4 added 9 tests,
the ask policy 28.

## What failed on the way (and was fixed)

- A new web-search test hung: a wait loop with a 0-second poll step never ended. The wait now uses a clock
  deadline.
- Earlier: two microphone test expectations were wrong (60 % then 51 % after one Quieter step; the quiet meter
  needs 120 frames to settle), and one email test passed for the wrong reason (the fake door from conftest).

## Not tested on the real laptop yet (needs the owner)

- **Microphone levels on your real voice.** Say one sentence after the update; the meter in Settings > Voice
  should say "good". Room noise measured before: −51.6 dBFS at 60 % with no boost (it was −25.2 dBFS at +30 dB).
- Desktop notifications for new email tasks (notify-send) on the real desktop.
- Clicking Send in a real mail app to see the new question.
- A worker the owner approved at creation is already approved for its task, so its own sending steps don't ask
  again.

## Versions 6.6 to 7.0 (tasks 5 and 6)

| Step | What was done | Commit |
|------|---------------|--------|
| 5.1 (6.6) | Screenshots through Ubuntu's screenshot portal (gnome-screenshot gives an empty picture on Wayland, checked). Settings > Report: "Seeing the screen" and a Test button. | 581af9c |
| 5.2 (6.7) | screen_elements: the window's controls, numbered, with places (inside the window; Wayland gives no screen places, checked). | 3b02c54 |
| 5.3 (6.8) | click_element, type_into, scroll; the app's own click first, then the mouse, then a screenshot and the local vision brain. Never pays (also the old click tool now). | e8ced0b |
| 5.4 (6.9) | do_on_screen: look, one step, look again, up to 20 steps; Stop ends it; local brain only. Dry run with the real brain: chose the right button in 9.6 s. | 11163da |
| 5.5 | Tests with a fake screen, fake ydotool and fake vision are in tests/test_v66.py (36 tests). The real end-to-end check is yours (below). | |
| 6 (7.0) | MCP client (servers in ~/.actos/mcp.json, Settings > Connections, all rules) and MCP server (`actos mcp`, 7 tools). Checked end to end with a real MCP client against the running ActOS. | 90354cc |

Tests at 7.0: 984 in the source suite, all passed (980 passed and 4 skipped in the public copy).

Also failed on the way and fixed: a Stop pressed while the brain was choosing a screen step still let that step run;
it is now checked right before acting.

## Please check in the morning (needs you)

1. **Screenshots:** Settings > Report a problem > "Test seeing the screen". Ubuntu shows "Allow screenshots?": click
   Allow. The line should then say "Works through Ubuntu's screenshot permission".
2. **Microphone:** say one sentence; Settings > Voice & microphone shows the level and should say good. Hardware is
   now Capture 60 %, boost 0.
3. **Screen control end to end:** say "Okay Nova, open the text editor and write hello".
4. **Claude Code with ActOS (optional):** `claude mcp add actos -- /usr/local/bin/actos mcp`.

## Not done, and why

- Gmail, Google Calendar and Slack through MCP: their official servers need an OAuth sign-in, which ActOS's MCP
  client can't do yet. Reading Gmail and the calendar works as before.
- At 02:24 the microphone was switched off while you slept, with no speech heard just before, so most likely the
  button. 6.4 didn't log who did it; since 6.5 the report says.

## Version 7.1 (owner checks, 18 Dec afternoon)

- Screenshots through Ubuntu's permission: the owner clicked Allow; screen-way.json says "portal", 14:44.
- Microphone on the owner's voice: at 60 % a sentence peaked at -36 dBFS (too quiet). Set Capture to 80 %, no boost:
  peak -9.4 dBFS, no clipping, room -64.5 dBFS.
- "Okay Nova" was heard as "Open over" and "Okay, no word". The wake recognizer is now primed with the phrase itself;
  tested on 40 kept recordings and 45 noise clips: 2 of 2 wakes, 0 false wakes. tests/test_v71.py (3 tests).
- Desktop notices "New task from email: Pay invoice 42 (from Anna Weber)", "Reply to Matt about the work plan" and
  "Contact the broker about the balance" were made-up test emails: the email tests ran the real notify-send, two
  pops per publish (source and public suites). tests/conftest.py now replaces notify_desktop for the whole run.

## Version 7.2 (same afternoon)

- The owner's one-breath "Okay Nova, open the text editor and write hello" was heard as only the command. The first
  piece up to the pause is now heard on its own (WakePhrase.head_cut, head_wake). On the saved recordings: the
  one-breath try wakes with the right command, 0 false wakes.
- The cloud brain refused every request: the install_software rule used a confidential project name as its example.
  Replaced with Blender; a test checks that rules, router examples, tool descriptions and the cloud prompt hold no
  confidential word.
- Rule: to write in an app, open it and type_text; write_file only for a file.

## ACTOS-SPEC.md 1.1 (18 Dec, 15:44)

- The spec is in the source and wins over every other file. CLAUDE.md points to it first.
- Status corrected (section 0.5): F-01 built (7.2 one-breath wake), F-20 works (owner allowed screenshots 14:44),
  F-71 built (7.2 fix). F-31 stays built: on 18 Dec ActOS opened the text editor but saved a file instead of typing
  (7.2 adds the rule to type into the app); owner to confirm.
- Section 8: the README sentences "stays off, even after a restart" and "asks before installing apps" fixed (D3, D7).
- Not built yet, waiting for TASKS.md (section 0.3): tests/test_decisions.py (one test per D1 to D19),
  FEATURES.md, the dev/ stages, and F-30 (Freefall-style live mode).

## Version 7.3 (owner's words, 18 Dec afternoon)

- "make the wake word hey nova", "listen at least 20 30 seconds", "only stop when i pause talking for more than 20
  seconds": decision D20 in the spec, default wake phrase "hey nova", follow_up_seconds at least 20 (25 by default),
  also right after the wake phrase. Laptop: ACT_WAKE_PHRASE="hey nova", ACT_FOLLOW_UP=25.
- "relax on the rules except for the four": D2 as written. Memory, conversation and results no longer block; their
  confidential lines are left out. Only the request naming a topic, or a step's arguments naming one or a path in
  ACT_CONFIDENTIAL_DIRS, keeps it local. Three old tests changed to this decision (test_v42_security.py).
  Open question for the owner: ACT_CONFIDENTIAL_WORDS holds 2 topics, the owner speaks of four.
- "hello" didn't land: the text editor was already open and stayed behind. open_app now asks the app to come forward
  (org.freedesktop.Application.Activate, allowed by GNOME; org.gnome.Shell.FocusApp is refused). Rule: ctrl+n
  before typing, so the owner's own open document (one was in front) is never changed.

## Version 7.4 (owner's words, 22 Dec): the task list (F-44, F-110, F-111, D11)

- "the tick box is below the title": tick box, title and buttons are now one row; "Select all" is on the title's line.
- "select all and then delete all": a Delete button beside "Select all" for each list ("Delete all", or "Delete 3").
  It replaces "Clear selected". Tasks are marked "not needed", as before, so Undo brings them back.
- "email checked takes a lot of space": the line moved beside All, Grouped, Work, Personal.
- "drag and drop the tasks to other sections as i want": decision D21. core.py move_tasks, undo_move, task_places;
  /tasks/move and /tasks/undo_move. ActOS suggests a task moved to Urgent first; the backlog sorter leaves placed
  tasks alone. "Later, tomorrow" still puts a placed task off until then.
- "plain and blank, use stunning colors and graphics": a new style layer in app/web/index.html (both themes), a globe
  behind the conversation, a coloured Today card. Motion stops when the system asks for less motion.
- The separate phone page (phone.html) still says "Clear selected".
- Owner to confirm on the laptop: F-44.
