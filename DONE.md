# DONE.md: what was done from TASKS.md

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
