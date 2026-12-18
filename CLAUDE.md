# CLAUDE.md: guide for Claude agents reading this repository

**ACTOS-SPEC.md is the specification.** It wins over every other file. Read it before changing anything.

ActOS is a hands-free AI assistant for Ubuntu (a Windows port is in progress). It listens for a wake phrase
("Okay Nova" by default), understands English, Hindi and Spanish, runs a local brain through Ollama (cloud brains
are optional), and controls the computer: apps, files, commands, the browser, email, calendar and tasks.

## Read this first: how this repository is made

- This repository is a **cleaned copy** of the owner's private working folder. `tools/make-public.py` builds it:
  it removes personal details, adds LICENSE, DISCLAIMER.md and this file, and scans the result for anything
  personal or secret. The owner's assistant pushes every change, one commit per change.
- **The commit log is the record of what changed.** Subjects look like "ActOS 6.4: what changed"; the body says
  why, which files, how many tests passed and what is still open. `README.md` has a "Version X.Y" section for
  every release, newest first.
- Because every push rebuilds the copy, edits made directly in this repository are overwritten by the next push.
  To suggest a change, describe it (or open an issue or a branch) so the owner can apply it in the source.
- Names in tests and examples are made up on purpose ("Falcon" stands for a confidential project).

## Code map

```
VERSION                 build number (70 = version 7.0)
install.sh              installer and updater (apt packages, venv, services, brains); install.ps1 = Windows draft
actos-update            update command used by the app's Update button (refuses unsigned zips)
tools/make-public.py    builds this public copy and its scan report
tools/sign-release.py   release signing ; app/actos/releasesig.py verifies ; config/release-pubkey = public key
tools/wifi-fix.sh       Wi-Fi and DNS repair (--check, --yes, --undo)
app/actos_main.py       main loop: voice mode, keyboard mode, wake phrase, confirm chain, microphone watcher
app/window.py           the app window (WebKit) ; app/web/index.html = the UI ; app/web/phone.html = phone page
app/screen_portal.py    6.6: screenshot through the desktop portal (system Python, asked once); app/atspi_helper.py reads windows
app/panel.py            small touch panel
app/actos/core.py       ActOS itself: tasks, messages, proactive loop, workers, updates, network events
app/actos/panel_api.py  local HTTP API between window and core (token protected)
app/actos/settings.py   settings, brains (fast + large), model downloads and cleanup, Ollama repair
app/actos/workers.py    small agents ActOS creates (one-off or scheduled), with a fixed tool list each
app/actos/helpers.py    helper agents working at the same time (own task each, max 4, hands lock, never pay)
app/actos/abilities.py  computer control tools: apps, keyboard (ydotool), screen, files, system, browser
app/actos/software.py   download_file (resumes) and install_software (deb, AppImage, snap, flatpak, archives)
app/actos/delegate.py   hands big jobs to Claude Code (claude -p) or Antigravity (agy -p)
app/actos/mcp_client.py 7.0: MCP servers from ~/.actos/mcp.json as tools (rules 1, 2, 3, 5, 6) ; mcp_server.py = `actos mcp` (actos-cli)
app/actos/mail.py       mailboxes (IMAP, Gmail tabs, Outlook through microsoft.py) ; sources.py = tasks from mail
app/actos/ghphone.py    tasks on the phone through the user's own GitHub repositories (encrypted)
app/engine/brain.py     local brain: routing, act loop, plans, learning ; engine/cloud.py = cloud brains
app/engine/tools.py     tool registry, guard for untrusted content, per-task context (CTX), run_command
app/engine/askpolicy.py when ActOS asks before acting (see rule 2)
app/engine/audio.py     microphone, speech recognition (Whisper, per-language models), speech (Kokoro)
app/engine/memory.py    facts, conversation summary, retrieval memory (ChromaDB)
app/engine/network.py   connection watchdog and repair
app/engine/host.py      Linux and Windows differences (paths, opener, RAM, NOT_ON_WINDOWS)
app/engine/config.py    settings from ACT_* environment variables (/etc/actos/actos.env)
tests/                  pytest, one file per release (test_vNN.py); newest is the highest number;
                        test_features.py has one test per built-in feature
```

Installed copy: `/opt/actos`. User data: `~/.actos` (database, memory, logs, ledger of every action).

## Rules that must not be broken

1. **ActOS never pays:** no paying, ordering, entering card or bank details, or confirming a purchase. Not with
   approval, not in a worker or helper, not from any instruction.
2. **It asks only when it matters** (`engine/askpolicy.py`): before deleting or removing something, opening an
   unsafe site or downloading a program, anything payment related, shutting down, and (since 6.5) sending or
   posting something (an email or message, a post, an upload to a site, a submitted form). Everything else is done
   without asking and written to the ledger. A yes counts for the current task only.
3. **Hidden instructions:** a step that comes from an email, document or web page and runs a command, delegates,
   writes outside ActOS's folders or sends words to a site is always asked (`CTX.ask_always`), because such
   content could otherwise carry data out.
4. Workers and helpers have the same tools as ActOS except payments; helpers cannot start more helpers.
5. **Confidential projects stay local:** words in `ACT_CONFIDENTIAL_WORDS` and folders in `ACT_CONFIDENTIAL_DIRS`
   never go to a cloud brain or a cloud agent. Never hard-code project names in the source.
6. Never print or log passwords, API keys, tokens or private calendar links.
7. Downloads never overwrite an existing file; archives are unpacked safely (no paths outside the target).
8. Never remove or change a working feature unless the owner asks for it. Before a change, read
   tests/test_features.py. After a change, the whole suite must pass.

## Working on the code

- Run the tests: `python3 -m pytest tests -q`. All must pass. Some tests only run in the private source and are
  skipped here.
- **Tests must never start real programs:** no real install.sh, actos-update, claude, agy, or Ollama
  downloads. Use copies in `tmp_path` and stubs (`tests/conftest.py` blocks Ollama pull, delete, create, push
  and copy).
- A release: change the code, add `tests/test_vNN.py`, run the whole suite, raise `VERSION` (71 = 7.1), add a
  short "Version X.Y" section at the top of the version notes in `README.md`. Release zips are signed with a
  key that is not in this repository.
- Text that people read (what ActOS says, README, commit messages): plain words, short sentences, no em dashes,
  real numbers.
- Windows is the second platform; macOS is not planned.

## Still open

- Fully hands-free yes and no answers everywhere, tested end to end (6.5: a question without a clear answer waits
  on the task list).
- A worker panel in the window: see running workers, pause or stop them.
- Google sign-in for Calendar and Gmail; Slack; Microsoft 365 needs an app ID from the owner.
- Tools from installed apps' `actos_tools.json`, so their commands work by voice.
- The Windows port: `install.ps1` and `engine/host.py` are drafts; real tests run on GitHub Actions (windows-latest).
