# ACTOS-SPEC.md: the ActOS specification

Version 1.1, 18 Dec 2026. Owner: Sam. Written by Claude (the owner's guide) from every ActOS conversation since
22 Oct 2026, the owner's decisions, and the code at version 7.0.

This is the single source of truth for what ActOS is and must do. Code, tests, README, CLAUDE.md, FEATURES.md and
every TASKS.md follow this document. Where they disagree, this document wins, and the other file is fixed.

---

## 0. How Claude Code uses this document

1. **Read it at the start of every session**, before TASKS.md. CLAUDE.md points here.
2. **Plan from it.** Every task you do must name the section and feature IDs (F-xx) or decisions (D-xx) it serves.
   If a task in TASKS.md conflicts with this document, stop and write the conflict into DONE.md. Don't guess.
3. **Never go outside it.** Don't add a feature, change a decision or remove anything that isn't asked for here or
   in TASKS.md. Ideas go into section 10 (Backlog) with the date, not into code.
4. **Keep it true.** When you build or change a feature, update its status in section 6 and FEATURES.md in the same
   commit. When the owner states a new decision, add it to section 3 with the next D number and its test in
   tests/test_decisions.py before any other code. Add a line to section 11 (Change log) for every edit of this file.
5. **Only the owner changes sections 1 to 3.** You may correct status, code locations and the change log.
6. **Status words** used below: **works** (the owner confirmed it on the laptop), **built** (code and tests exist,
   not yet confirmed by the owner), **broken** (known not to work), **open** (not built).
   Features marked *works* that come from versions before 6.5 were in daily use without complaint; the owner
   reconfirms them one by one in FEATURES.md.

---

## 1. Vision

ActOS is the owner's **smart personal assistant** for the computer: in one word, "my PA". It is hands-free from the
moment the computer starts. The owner talks to it, and it does what a capable human assistant at the computer
would do: it sees the screen, opens apps, types, clicks, browses, downloads, installs, runs commands, reads
email, letters and the calendar, and keeps a prioritized task list.

Three ideas make it different from Siri, Copilot and the rest:

1. **Proactive, not only obedient.** It collects tasks from email, letters, documents, the calendar and what the
   owner says, decides what matters most now (deadlines against free time), explains why, and asks at good moments.
2. **Full control of the computer, by voice, Freefall-style.** The model is Freefall (the open-source answer to
   OpenAI's Skydive): you talk, and the assistant looks at the screen, moves the mouse, clicks and types for you,
   in any app. Freefall itself is made for the Mac, so ActOS builds the same ability from its own parts for
   Ubuntu (and later Windows). Not an app that answers questions. A lead agent that operates the
   whole machine, as far as the owner has given access, and creates small agents (workers) for repeated jobs.
3. **Trust by design.** It never pays. It asks only when something can't be undone or goes out in the owner's name.
   Every step is shown and logged. Confidential projects never leave the computer.

Long-term direction (not to build until the owner asks): ActOS as the lead agent that routes work to other AI
agents with shared memory and a shared task list (the "Roma 2.0" idea), and as the driver of the owner's other
tools, first **Falcon Studio** (design, CFD and virtual twin for the Falcon panel).

## 2. Principles

- **P1. Hands-free first.** Every feature must be usable by voice alone. Buttons and typing are a backup, never
  the only way.
- **P2. Action, not talk.** ActOS says briefly what it does or asks one clear question. It never reads out its
  thinking. "Why?" gives the reasoning on request.
- **P3. Code before the brain.** Anything with a fixed answer is decided by code (commands, yes and no, task
  actions, email rules, ranking). The language model is for understanding free language and messy content.
  Same input, same result, every time.
- **P4. Never go backwards.** A feature that works stays working. Tests guard every feature and every decision.
- **P5. Local first, cloud when it helps.** The local brain runs everything it can. Free cloud brains help with hard
  tasks, except for confidential material.
- **P6. Visible.** The owner can always see what ActOS heard, decided and did (activity feed, ledger, report).
- **P7. Plain words.** Short sentences, real numbers, no em dashes, no filler, in everything people read.
- **P8. Build only what is asked.** Feedback goes into the backlog until the owner says to build it.

## 3. The owner's decisions

Each has a test in tests/test_decisions.py named `test_dNN_...`. A commit that breaks one is refused.

- **D1.** ActOS never pays, orders, enters card or bank details, or confirms a purchase. No exception, not with
  approval, not in a worker, helper, MCP tool or delegated job. (It may prepare payment details for the owner.)
- **D2.** Confidential means only the four topics set in `ACT_CONFIDENTIAL_WORDS`, and their folders in
  `ACT_CONFIDENTIAL_DIRS`, matched as whole words. Nothing else is confidential. A request stays local only if the
  owner names one of them or a tool opens a file in their folders. Confidential pieces of memory or conversation are
  left out of what goes to the cloud; they never block a request. Never hard-code the topics in source.
- **D3.** ActOS may do anything on the computer except payments, including installing software, apps and updates,
  without asking. It asks only before: deleting or removing, opening an unsafe site or downloading a program from
  an unknown source, anything about payment, shutting down or restarting, and sending or posting something in the
  owner's name (email, message, post, upload, submitted form). One spoken yes counts for the whole task.
- **D4.** A step that comes from an email, document or web page and runs a command, delegates, writes outside
  ActOS's folders or sends words to a site is always asked, because such content could carry data out.
- **D5.** Email checking is built in: every 10 minutes and at start, no worker needed. The email door stays strict:
  only emails that need the owner to act become tasks. The home screen always shows when email was last checked,
  how many were new and how many became tasks.
- **D6.** Built-in jobs (email, calendar, documents, disk, updates, network) are code in core.py, never workers the
  owner has to create.
- **D7.** Every start of ActOS starts listening. Only the owner turns the microphone off (the button, or the words
  "stop listening"). The brain can never turn it off.
- **D8.** A missed or misheard answer is never a no. Every question also shows Yes and No buttons. A question
  without a clear answer waits on the task list.
- **D9.** Fixed decisions are made by code, not by the brain (P3).
- **D10.** Never remove or change a working feature unless the owner asks. FEATURES.md lists them all.
- **D11.** The task list keeps its scroll place, and several tasks can be selected and cleared at once.
- **D12.** Text people read: plain words, short sentences, no em dashes, real numbers.
- **D13.** Version names follow the build number: build 71 is version 7.1.
- **D14.** Updates are found by themselves (Downloads, Desktop, home, USB sticks), installed only when signed, and
  wait for a working connection. A failed package server never stops an update.
- **D15.** Asks happen once per task, by voice, and the answer is remembered for that task only. ActOS learns from
  accepted and rejected suggestions what matters, and doesn't repeat what the owner has turned down.
- **D16.** Speech is short: the task, its deadline and one question, or one sentence on what was done.
- **D17.** Falcon Studio material is confidential (D2) and never goes to a cloud brain or cloud agent.
- **D18.** Claude Code builds only what TASKS.md asks, one commit per task, and pushes every change to the
  owner's `actos` GitHub repository (a cleaned public copy).
- **D19.** Freefall-style screen control is a core feature, not an extra: ActOS sees the screen and operates
  any app by voice (section 6.2). Freefall's own code isn't used (it is macOS only); the same behaviour is built
  natively. Its rules are the same as everywhere: never pays (D1), asks before sending or deleting (D3).
- **D20.** The wake phrase is "Hey Nova" (18 Dec 2026). After it, ActOS keeps listening and only goes back to
  waiting for the wake phrase when the owner has been quiet for more than 20 seconds.
- **D21.** The owner can drag tasks to another section (22 Dec 2026): Urgent, Later and its groups, Work, Personal. A
  task stays where the owner put it until the owner moves it again; ActOS's own sorting never moves it back.

## 4. Users, platforms and hardware

- **User:** the owner, on his own laptop. Later possibly other people, so nothing personal is hard-coded.
- **Laptop:** MSI, Intel i7 9th gen, 16 GB RAM, NVIDIA GPU with 4 GB plus Intel integrated graphics. Ubuntu
  installed on an external 1 TB disk, dual boot with Windows. Latin American Spanish keyboard. Wi-Fi drops often.
- **Platforms:** Ubuntu 24.04 and newer, GNOME on Wayland (full support). Windows (port in progress; the microphone
  works better there). macOS not planned.
- **Form:** an app ("ActOS Assistant"), started at login, with an optional full-screen OS mode
  (`install.sh --os`). No password at start in OS mode.
- **Languages:** English first; Hindi and Spanish speech. German for letters and bills.

## 5. Architecture (version 7.0)

Python app. The code map and file responsibilities are in CLAUDE.md. Main parts:

| Part | Where | What it does |
|---|---|---|
| Main loop | app/actos_main.py | wake phrase, voice and keyboard input, confirm chain, microphone watcher |
| Core | app/actos/core.py | tasks, messages, proactive loop, built-in jobs, workers, updates, network events |
| Brains | app/engine/brain.py, cloud.py, app/actos/settings.py | local brain through Ollama (fast + large), free cloud brains, routing |
| Tools | app/engine/tools.py, app/actos/tools.py, abilities.py, software.py | every action ActOS can take, with the ask policy and guards |
| Voice | app/engine/audio.py, miclevels.py | microphone, Whisper speech recognition, Kokoro voice, levels |
| Memory | app/engine/memory.py, rag.py | facts, conversation summary, searchable memory (ChromaDB) |
| Screen | app/screen_portal.py, app/atspi_helper.py, abilities.py | screenshots, window controls, clicking and typing (ydotool) |
| Agents | app/actos/workers.py, helpers.py, delegate.py | workers, up to 4 helpers, hand-off to Claude Code |
| Connections | app/actos/mail.py, sources.py, mcp_client.py, mcp_server.py, ghphone.py | email, MCP, phone through GitHub |
| UI | app/window.py, app/web/index.html, phone.html, panel_api.py | the window, phone page, local API |
| Safety | app/engine/askpolicy.py, ledger.py | when to ask, ledger of every action |

**Planned rewrite (not started, only when the owner asks):** Rust with Tauri for the desktop app and the polaris-ai
framework for the agent layer, native system access through Tauri plugins, all features kept. An RFC exists from
Nov 2026. Until the owner says so, all work stays in Python.

## 6. Features

Each feature has an ID, the expected behaviour (the test of "done"), and its status at 7.0. FEATURES.md tracks
the same IDs with file, test and the date the owner last confirmed it.

### 6.1 Voice and hands-free
- **F-01 Wake phrase.** "Hey Nova" (D20; another phrase can be set in Settings > Voice), short beep, then speech. Also in one
  breath: "Hey Nova, open Firefox". Keeps listening until 20 s of silence (D20), no wake word needed. *built (7.2:
  one-breath phrase heard from the first piece up to the pause; owner to confirm)*
- **F-02 Always listening from start** (D7). Banner when the microphone is off. *built*
- **F-03 Microphone that works on Ubuntu.** Clear speech recognized reliably at normal distance; levels set so
  speech doesn't distort; a live meter; a room check at start that detects a dead or muted microphone; missed
  speech listed in the report with the reason. *broken: room check fooled by the noise filter (TASKS 7.1)*
- **F-04 Only my voice.** Other voices ignored, switchable, pauses itself if it rejects the owner. *built*
- **F-05 Yes and no by voice and buttons** (D8). *built*
- **F-06 Stop and interrupt.** Stop button and wake phrase stop speech at once and the task after its step. *built*
- **F-07 Natural voice** (Kokoro, female by default, choosable). *works*
- **F-08 Talk button and Windows key + Enter** start listening at once, no gap. *built*
- **F-09 Typing and tapping** work at the same time as voice; typed text stays visible. *works*
- **F-10 Hindi and Spanish speech.** *built*
- **F-11 Noise reduction** and background voices filtered. *built*

### 6.2 Seeing and controlling the computer (Freefall-style, D19)

The goal: the owner says what he wants done on the screen, and ActOS does it like Freefall does on a Mac, looking,
moving the mouse, clicking and typing, while showing and saying briefly what it is doing. Note: Freefall was never
in the ActOS code (checked at 6.4); 6.6 to 6.9 built the parts natively.

- **F-20 See the screen** through Ubuntu's screenshot permission. *works (owner allowed it, 18 Dec 14:44)*
- **F-21 Read window controls** (accessibility tree) with positions. *built*
- **F-22 Click, type, scroll, press keys** in any app (ydotool), with a local vision fallback. *built*
- **F-23 Do it on screen:** "open the text editor and write hello", look, act, check, up to 20 steps. *built*
- **F-30 Freefall-style live mode.** While ActOS works on the screen: a visible marker shows where it is about to
  click, a short line says what it is doing, the owner can talk at any time ("no, the other one", "stop", "scroll
  down") and ActOS adjusts mid-task without the wake phrase. Works in any app, including the browser and
  Falcon Studio. *open*
- **F-31 Screen control end to end on the laptop:** "open the text editor and write hello", "search Firefox for X
  and read me the first result", "click Send" (asks first, D3). *built, not yet confirmed by the owner*
- **F-24 Browser:** open sites, search, read results and answer, type into fields, downloads land in Downloads under
  their real name and never overwrite. *built*
- **F-25 Apps:** open, close, switch; calculator and other apps operated by voice. *works*
- **F-26 Run commands**, fix missing commands by installing the package, quote paths, real user name. *built*
- **F-27 Install anything:** .deb, AppImage, snap, flatpak, zip, Python or Node projects, install scripts; find the
  file even if the name is misheard; add to the app list; start once to check; long installs in the background
  with progress, no time limit. *built (background installs: open)*
- **F-28 System control:** Wi-Fi, Bluetooth, volume, brightness, battery, updates, sleep, restart, shut down (asks). *works*
- **F-29 Files:** find, move, copy, rename, undo; disk analysis; duplicates; photo sorting by date. *built*

### 6.3 Tasks and priorities
- **F-40 Task sources:** voice, letters and documents (OCR, German and English), email, calendar, uploads. *works*
- **F-41 Ranking by code:** time pressure against free time, importance, fit before the next appointment,
  learning from yes / not important; "why?" explains. *works*
- **F-42 Speaking up at good moments:** morning briefing, 15 min before appointments, urgent arrivals, quiet
  moments (max every 45 min), never during appointments. *works*
- **F-43 Answers:** yes, later (with times), why, done, not important, drop it. Dropped stays dropped. *works*
- **F-44 Task list UI:** Urgent and Later groups, a tick to mark done beside each task, select several and clear,
  Undo, scroll place kept (D11). *built*
- **F-45 Checked, not assumed:** a task is done only when ActOS verified the work. *works*

### 6.4 Email, calendar, documents
- **F-50 Email** (Gmail IMAP and others): checked by itself (D5), strict door, visible last check, retries, emails it
  couldn't sort shown, new email tasks announced once. Never sends, never deletes, reads without marking read.
  Replies saved as drafts. *built*
- **F-51 Calendar** (private iCal link): every 15 minutes, today's appointments on screen, reminders. *works*
- **F-52 Letters and documents:** new files in Downloads and Documents read automatically. *works*
- **F-53 Uploads:** paperclip or drag and drop, on computer and phone. *works*
- **F-54 Google sign-in for Gmail and Calendar, Slack, Microsoft 365 / Outlook / Teams, transcripts.** *open*

### 6.5 Memory and context
- **F-60 Conversation memory** kept across restarts, summarized in quiet moments; "who sent it?" works. *works*
- **F-61 Facts** learned and shown in Settings > Memory with Forget. *works*
- **F-62 Searchable memory** of everything read and said (ChromaDB, local). *works*
- **F-63 Working memory of the last steps**, so "install it" or "open the second one" work. *built*
- **F-64 Learning what matters** from accepted and rejected suggestions (D15). *built*

### 6.6 Brains
- **F-70 Local brain** through Ollama: a fast model for quick commands and a large one (10 to 12 GB is fine) for
  thinking, chosen by the task, keeping context; unused models cleaned up after asking once. *built*
- **F-71 Free cloud brains** (Groq, Gemini, OpenRouter; paid Claude key optional), local first or cloud first,
  "Using the cloud" said aloud, confidential rule D2. *built (7.2: a rule sent with every request held a
  confidential word, so every request stayed local; fixed and tested; owner to confirm)*
- **F-72 Fast path before the brain** (P3): fixed phrases in English, Hindi and Spanish run tools directly. *open*

### 6.7 Agents
- **F-80 ActOS as lead agent:** takes the owner's commands, plans, acts, and lets the owner step in. *built*
- **F-81 Workers:** small agents ActOS creates for repeated jobs the owner invents (one-off or scheduled), same
  tools except payments, approval at creation. *built*
- **F-82 Helpers:** up to 4 at once, each with its own task; cannot start more helpers. *built*
- **F-83 Worker panel:** see running workers and helpers, pause, stop. *open*
- **F-84 Hand-off to Claude Code** for big coding jobs, with restore point and automatic undo if tests fail. *built*

### 6.8 Connections
- **F-90 MCP client:** servers from `~/.actos/mcp.json` become tools; all decisions apply. *built*
- **F-91 MCP server:** `actos mcp` lets Claude Code and the Claude app use ActOS (7 tools). *built*
- **F-92 Phone page** on the same Wi-Fi with a 6-digit pairing code; brain stays on the computer. *works*
- **F-93 Tasks on the phone through GitHub** (encrypted). *built*
- **F-94 Tools from installed apps** (`actos_tools.json`), first Falcon Studio: "run the full CFD" by voice. *open*

### 6.9 Updates and maintenance
- **F-100 Updates** (D14): found by themselves, signed, Install button works, version shown in About. *works*
- **F-101 Network watchdog** and Wi-Fi/DNS repair (`tools/wifi-fix.sh`). *built*
- **F-102 Report** (Settings > Report): one file with everything needed to find a problem, no secrets. *works*
- **F-103 Disk check** with a cleanup task above 85 % full. *works*

### 6.10 Window and look
- **F-110 Home screen:** current activity and time, the current question with buttons, conversation, today's
  appointments, tasks, activity feed, email last-check line. *works*
- **F-111 Light theme** by default, clear icon (a tick), impressive and transparent UI. *built*
- **F-112 Settings:** brains, cloud keys, email, calendar, voice and microphone, phone, connections, memory,
  workers, approvals, report. *works*
- **F-113 About:** installed version, brains, microphone, usage, where data is kept. *works*

## 7. Safety model

- Rules D1 to D4 and D17 apply to every path: voice, typing, phone, workers, helpers, MCP, Claude Code hand-off.
- Every action is written to the ledger (`~/.actos`), with what was heard and what was answered.
- Untrusted content (email, letters, web pages, MCP results, calendar invitations) can never give orders by
  itself (D4).
- No passwords, keys, tokens or private calendar links in logs, reports or the public repository.
- Downloads never overwrite; archives unpack only inside their target.

## 8. Quality bar

- Every feature in section 6 with status built or works has a test in tests/test_features.py; every decision has
  a test in tests/test_decisions.py. The full suite passes before every commit (pre-commit hook).
- Tests never start real programs (installers, Ollama downloads, Claude Code).
- A feature is **works** only after the owner confirms it on the laptop. DONE.md lists what needs the owner.
- Every release: VERSION raised (D13), README "Version X.Y" notes, signed zip, fresh report in reports/.
- README must describe the current behaviour. (At 7.0 it still says "Stop listening stays off after a restart"
  and "asks before installing apps", which D3 and D7 changed. Fix in 7.1.)

## 9. How we work

- **The owner** decides and tests on the laptop.
- **Claude (claude.ai project "Agentic OS")** is the guide: reads the `actos` repository and reports, checks what
  Claude Code did, keeps this document, and writes TASKS.md.
- **Claude Code (on the laptop)** is the builder. Each round:
  1. Read CLAUDE.md, this document, then TASKS.md (ICM stages in `dev/`: intake, build, verify, release,
     laptop check).
  2. Build one task per commit, update section 6 and FEATURES.md.
  3. Run all tests, release, write DONE.md (starting with "Decisions: all N tests pass"), push, add a fresh report.
- **The owner** says "check now" to Claude, who reviews the new commits and writes the next TASKS.md.
- When the owner tells Claude Code a new decision directly, Claude Code adds it here (section 3) with a test
  before anything else, and notes it in DONE.md so Claude sees it.

## 10. Backlog (not to build until the owner asks)

- Roma-style shared task list for several AI agents with shared memory; routing work to Claude, ChatGPT, Grok.
- Use the browser to open Claude and paste content there instead of an API.
- Rust / Tauri / polaris-ai rewrite (section 5).
- ISO image with ActOS built in.
- A third free cloud brain, and a note when a rate-limited one is back.
- Falcon: CAD by prompt (CadQuery), CFD runs with OpenFOAM prepared and queued, virtual twin later; CFD first and
  verified before the twin. a colleague validates CFD cases.
- ArtOS (a creative "make a dog, make it roll over" assistant): parked idea.

## 11. Change log

- 1.0, 18 Dec 2026: first version, from all conversations and the 7.0 code.
- 1.1, 18 Dec 2026: Freefall-style control made explicit (section 1, D19, section 6.2, F-30, F-31).
- 1.1, 18 Dec 2026 (Claude Code): status of F-01, F-20 and F-71 after 7.1 and 7.2. The file lives in the private
  source; the public repository gets the cleaned copy.
- 1.1, 18 Dec 2026 (Claude Code): the owner's new decision D20 (Hey Nova, listen until 20 s of silence) with its
  test; D2 now works as written (memory is left out, never blocks); tests/test_decisions.py started.
- 1.1, 22 Dec 2026 (Claude Code): F-44 redesigned in 7.4 as the owner asked (one row per task, "Select all" and
  "Delete all" on each title's line, email line beside the filters, drag and drop, new colours). New owner decision D21. Status stays built until the owner confirms.
