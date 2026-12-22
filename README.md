# ActOS

> **ActOS** is a free, open-source personal assistant for your computer: it collects your tasks from email,
> letters, your calendar and what you say, tells you what matters most, and helps you do it. The brain runs on your
> own computer (Ollama); cloud brains are optional.
>
> - **Platforms:** Ubuntu 24.04 and newer (full). Windows: in progress.
> - **License:** MIT, see [LICENSE](LICENSE). Please read the [DISCLAIMER](DISCLAIMER.md) first.
> - **Install (Ubuntu):** download the latest release, unpack it and run `bash install.sh`.
> - **Your settings** go in `/etc/actos/actos.env` (see `actos.env.example`): confidential project names
>   (`ACT_CONFIDENTIAL_WORDS`, never sent to a cloud service), work names, speech words and more.


Your smart personal assistant. You can talk to it, type to it, or tap, on your computer or your phone. ActOS collects your tasks from what you say, your letters and documents, your email, and your calendar. It works out what matters most right now, tells you why, and **asks before doing anything**. Everything runs on your laptop: the brain, speech, and all your data.

## What a day with ActOS looks like

- **08:30** "Good morning. You have 2 appointments today, the first at 10:00: Dentist. Most important today: pay the Stadtwerke bill; reply to Anna about the contract; prepare the board slides. Shall we start with the Stadtwerke bill?"
- You say **"yes"**. ActOS reads the bill, puts the payee, IBAN (checked for typos), amount, and reference on screen, and you pay in your banking app.
- **09:47** "Reminder: Dentist (Dr. Weber, Hauptstr. 5) starts at 10:00."
- **11:20**, after a quiet moment: "Something new and urgent: submit the documents to the tax office. It's due Saturday and takes about an hour. If it's missed: estimated tax assessment. This one needs you. Do you want to do it now?" You say **"later, tomorrow"**.
- Anytime: **"What should I do next?"**, **"I need to renew my passport before March"**, **"Quiet for an hour"**, **"What's on my calendar tomorrow?"**

## The home screen

After the laptop starts, ActOS fills the screen with its home screen:
- at the top, what ActOS is doing right now (Ready, Listening, Working, Speaking) and the time,
- on the left, its current question with big buttons (Yes, Later, Why?, Done, Not important, Drop it), and its last answer,
- on the right, today's appointments and your tasks in priority order (tap one to work on it),
- at the bottom, a box to type requests, "What's next?" and "Quiet 1 hour".

ActOS talks briefly: the task, its deadline, and a question, or one sentence saying what it did. Say or tap "Why?" for the full reasoning. It never reads out its own thinking. (Set `ACT_TALK=normal` in the settings for longer explanations.)

**Desktop** (or the Esc key) steps aside to the normal Ubuntu desktop: a dock with your apps, and Wi-Fi, sound, battery and settings in the top-right corner. To come back, click ActOS in the dock or app list. **Log** shows everything ActOS heard and did, for troubleshooting. There's no lock screen and no password anywhere.

## The ActOS window

- **Home:** ActOS's current question with tappable answers, the whole conversation, today's appointments, your tasks, and a live activity feed.
- **Activity:** every step ActOS took, in plain words: which brain decided (on this computer or the cloud), each action on your computer, and each result.
- **Settings:** cloud brain, email, calendar, voice and microphone, phone, report a problem.
- **About:** the installed version, which brains and microphone are in use, how many days in the last two weeks you used ActOS, and where your data is kept.

## On your phone

Settings → Phone → switch phone access on. On your phone (same Wi-Fi), open the address shown or scan the QR code, and enter the 6-digit code once. The brain keeps running on your computer: local first, cloud when needed. Type, use your keyboard's microphone, or tap the microphone button to record. In About on the phone you can switch on reading answers aloud. Switching phone access off unpairs every phone.

## Confirmations

ActOS asks once per task, and a spoken "yes" is enough. Everything else in that task goes ahead without asking again. A new request is a new task.


## Stop listening

The **Stop listening** button (or "Hey ActOS, stop listening") closes the microphone completely, so Ubuntu's microphone indicator goes off too. It stays off until you tap **Start listening**; every start of ActOS listens again. Only you turn it off: ActOS never does it by itself. Meanwhile typing, tapping and the Talk button still work; the Talk button opens the microphone just for that one request. To keep ActOS from making suggestions instead, say "quiet for an hour".

## Uploading files

Tap the paperclip, or drop files anywhere on the ActOS window, on your computer or your phone: PDFs, photos of letters (text recognition), Word and text files, and voice recordings (transcribed). ActOS saves them in Documents/ActOS Uploads, reads them, tells you in two sentences what they are, puts any tasks on your list, and keeps them in its searchable memory. Then just ask: "what does the letter say about the deadline?"

## App or OS

ActOS installs as an **app** by default: "ActOS Assistant" in your app list, a normal window (F11 for full screen, Hide to step aside), started automatically when you log in. Nothing else on your computer changes. Admin actions ask for your password with Ubuntu's normal dialog.

`bash install.sh --os` instead makes ActOS take over the laptop: a start menu with Windows, no passwords, full screen at startup.

## Memory

ActOS remembers the conversation, including its own questions and your answers, so "who sent it?" or "call her" make sense. The conversation is kept when ActOS restarts. In quiet moments it summarizes the older part of the conversation in a few lines, and notes lasting facts you mention (people, places, preferences, routines). Settings → Memory shows everything it remembers, with a Forget button for each fact.

Everything you say, every letter and email ActOS reads, every task and every fact it learns also goes into a searchable memory on this computer (ChromaDB, telemetry off). Before each request, ActOS looks up the pieces closest in meaning, so "what did the landlord's letter say about the rent?" works weeks later. You can also ask it to search: "what did Anna write about the contract?"

Before deciding what to do, ActOS first checks what the request needs: your calendar for anything about time ("am I free tomorrow afternoon?"), your task list for priorities, your emails for replies. Each check appears in the activity feed.

Every request has to fit the brain's working memory. ActOS keeps it within that limit itself: long results (web pages, emails) are shortened first, then the oldest messages make room, and its instructions always stay.

## Brain

Settings → Brain:
- **Standard** (Qwen3 4B Instruct): fast, fits a 4 GB graphics card completely with 8K working memory. The default on 4 GB cards.
- **Vision** (Qwen3.5 4B): can look at the screen and photos, but only 4K working memory on a 4 GB card.
- **Large** (Qwen3.5 9B): noticeably smarter, uses the graphics card plus RAM, about 3 times slower. Downloads in the background (6.6 GB).

And when to use the cloud brain: local first (default), cloud first (smartest, with the free Groq or Gemini key; local when offline or at the free limit), or never.

## Settings

Tap **Settings** on the home screen:
- **Cloud brain:** free keys for Gemini, Groq and OpenRouter, or a paid Claude key, which one to use first, and when ActOS may use the cloud.
- **Email:** your address and app password; ActOS finds the mail server itself and tests the connection. For Gmail, a button opens Google's app password page with the three steps next to it.
- **Calendar:** paste your calendar's private link (Google, Outlook or Apple); ActOS tests it and shows how many appointments it found. For Google Calendar, a button opens the right settings page.
- **Voice & microphone:** the microphone in use, how easily "Hey ActOS" is recognized, the voice, and short or detailed answers. Changes apply right away.
- **Report a problem** (also the **Report** button on the home screen): one file in Downloads with everything needed to find a problem, without passwords or keys. Attach it in your chat with Claude.

Everything is saved on the laptop in `~/.actos/settings.json`, readable only by you.

## Hands-free

- **Wake phrase:** say "Hey ActOS", hear a short beep, then speak. Or say it all at once: "Hey ActOS, open Firefox." After ActOS answers, it keeps listening for a few seconds, so you can reply without the wake word.
- **Talk button** on the home screen, or **Windows key + Enter** anywhere: ActOS beeps and listens right away.
- **Microphone status** at the top of the home screen, with a live sound level: you always see whether ActOS hears you. If no microphone is found, the Talk button turns orange ("Retry mic"): plug in a microphone or USB headset and tap it.
- **Typing and tapping** work at the same time: the box at the bottom, the answer buttons, and the task list.
- **The conversation** stays on screen: what you typed or said on the right, ActOS's answers on the left. The Up arrow in the text box brings back what you typed before.

## What ActOS can do

- **Internet:** search the web, read pages and summarize them, open websites, weather. ("What's the weather in Munich?", "Search for train times to Berlin", "Read me the first result.")
- **See the screen:** "What's this error?", "Read me what's on the screen." With Qwen3.5 the local brain looks at the screenshot itself; otherwise ActOS reads the text on screen, or asks the cloud brain if you set one up.
- **Search while you watch:** "Search for the best rated pizza nearby and tell me" opens the search in Firefox and reads the top results to answer you.
- **Calculate:** "What is 19% of 84.20?" is calculated exactly and shown in the calculator app.
- **Operate apps:** "Click Send", "Type hello into the search box", "Press ctrl+s". ActOS reads the buttons and fields of the window in front through the accessibility layer (the one screen readers use), so it clicks by name, not by guessing positions.
- **Control the system:** Wi-Fi, Bluetooth, volume, brightness, battery, installing and removing apps, system updates, restart, shut down, sleep.
- **Your tasks:** everything below (email, calendar, letters, priorities), plus files, documents, disk cleanup and photo sorting.
- **Multi-step tasks:** "Find the cheapest train to Berlin tomorrow and add it to my tasks."

ActOS does everything else without asking, including installing apps and updates. It asks only before deleting or removing something, opening an unsafe site or downloading a program from an unknown source, anything about payment, shutting down or restarting, and sending or posting something in your name. It never pays.

## The cloud brain (optional, free)

The local brain handles everyday requests on your laptop. For big multi-step tasks, and whenever the local brain can't finish something, ActOS can use a large free cloud model, and says "Using the cloud." when it does. You can also say "use the cloud" or "think harder".

To set it up, tap **Settings** on the home screen. One free key is enough; more keys mean backups when a daily limit is reached:
1. **Google Gemini** (free with a Google account): tap "Get a free key", create a key in Google AI Studio, and paste it in. ActOS picks the best free Gemini Flash model by itself and switches if Google renames it.
2. **Groq** (free, open models like GPT-OSS 120B, the most free requests per day).
3. **OpenRouter** (free models, sign-up with just an email).

Mark one as **use first**; the others are backups. Tap **Save and test**: it shows which providers work.

About Gemini in Europe: using your own free key for yourself works in Germany too. But Google's terms say that a product offered to people in the EU, Switzerland or the UK must use Google's paid tier, so for selling ActOS later, plan for paid Gemini or the open-model providers.

Choose "Use when needed" (automatic), "Ask me first", or "Off".

What the cloud sees: the request, and the results of the tools it uses for that task (for example a web page, or an email if the task is about one), plus a screenshot only when you ask about the screen. Everyday requests, your task list, and the background reading of your emails and letters stay on the laptop. Free providers may keep requests, so avoid sending very private things through the cloud brain.

## How it decides what's next

The local model only *reads*: for each task it extracts the deadline, how long it takes, how serious it is, and whether ActOS can do it. The *ranking* is plain arithmetic, so every decision can be explained:

- **Time pressure** compares the work needed with your **free time** before the deadline. Free time means your waking hours minus calendar appointments, so a 3-hour task due tomorrow on a meeting-heavy day jumps up.
- **Importance** is the task's seriousness, scaled by what ActOS has learned about that kind of task.
- **Fit:** with 20 minutes before your next appointment, it offers something that fits instead of the biggest task.
- **Learning:** "yes" makes similar tasks rank a bit higher; "not important" makes them rank lower; "later" snoozes without changing anything. Ask **"why?"** at any time.

## When it speaks up (and when it doesn't)

It asks at natural moments: the morning briefing, 15 minutes before appointments, when something urgent arrives, and when you've been quiet for a while (at most every 45 minutes). It never asks during calendar appointments, outside your day hours, while you're talking to it, or in focus mode.

Every question shows the whole story: where the task came from (the email's sender and subject, or the letter), the text itself, why it matters now, what happens if you say yes, and buttons to open the email, the letter, or the link in it. The answer buttons always belong to the task shown with them.

**Dropped means dropped.** Once you say "drop it" (or "done"), that task never comes back, even if ActOS reads the same email or letter again. Only something new, like a new email, can create a new task. "Drop it" or "I did that" also works later by voice: "it" means the task you talked about last. After you finish or drop a task, ActOS tells you what's next.

**"Yes" to something only you can do:** ActOS opens the email or letter (and shows its link), then checks back later with "Did you finish it?".

You can answer: **yes**, **later** (or "in two hours", "tomorrow", "tonight"), **why**, **done**, **not important**, or **drop it**. German works too: "ja", "später", "warum", "erledigt", "nicht wichtig", "streich es".

## What ActOS does by itself, and what it never does

| Task type | ActOS does | You do |
|---|---|---|
| Bill | Reads it and prepares the transfer details, with an IBAN check | Pay in your banking app |
| Email that needs an answer | Writes a reply and saves it in your **Drafts** folder | Check and send it |
| Event that needs preparation | Prepares material (outlines, notes, documents) | Finish and present |
| Something only you can do | Reminds you at the right time | Do it, then say "done" |

ActOS **never sends email, never pays, and never deletes your mail**. It reads mail without marking it as read. File changes can be undone with "undo that".

**Checked, not assumed.** A task is only marked done when ActOS has checked the work: the reply is really in your Drafts folder, the payment note is really saved, the app really opened, every step worked. If a step failed, ActOS says what went wrong and the task stays on your list. If there was nothing to check (it only answered in words), it asks you to say "done".

**Careful with outside material.** Emails, letters, calendar invitations and web pages are written by other people, and some try to give the assistant orders. When ActOS works on a task from one of them, or has just read a web page, it asks before *every* step that changes something (files, apps, settings, commands), even if you said yes earlier, and tells you where the step came from.

## Setup

Install Ubuntu Server 26.04 on an external disk, copy `actos.zip` onto it (for example from a USB stick), then:
```
unzip actos.zip
cd actos-os
bash install.sh
```
Then add your accounts to `/etc/actos/actos.env` (`sudo nano /etc/actos/actos.env`) and reboot.

**Email** (read-only; app password, never your normal password):
ActOS skips Gmail's Promotions, Social and Forums tabs and newsletters; bills and letters arrive in Primary or Updates.
- **Gmail:** turn on 2-Step Verification, then create an app password at myaccount.google.com under Security. Host `imap.gmail.com`.
- **GMX / web.de:** in the web mail settings, allow POP3/IMAP access. Hosts `imap.gmx.net` / `imap.web.de`.
- **iCloud:** create an app-specific password at appleid.apple.com. Host `imap.mail.me.com`.
- **Outlook.com / Microsoft 365:** not supported yet, because Microsoft requires OAuth sign-in.

**Calendar** (read-only), paste the private link into `ACT_CALENDAR_URLS`:
- **Google:** Calendar settings, your calendar, "Secret address in iCal format".
- **Outlook.com:** Settings, Calendar, Shared calendars, Publish a calendar, ICS link.

**Letters:** save scans, photos, or PDFs into Downloads or Documents. ActOS reads new files automatically, including photos of paper letters (OCR in German and English). Files that already existed on the first start are skipped; say "scan my old documents" to include the 30 most recent.

## Things to say

- "What should I do next?" / "Why that one?"
- "Add: call the landlord about the heating, by Friday."
- "I paid the electricity bill." (marks it done)
- "Postpone the tax documents until Monday." / "Drop the gym task."
- "What's on my calendar tomorrow?"
- "What did you do yesterday?" / "What did you refuse today?"
- "Quiet for an hour." / "Focus mode off."
- "Check my email now."
- "Bills are more important to me." / "Shopping matters less."
- "Where is my disk space going?" / "Remove duplicate files." / "Empty the trash."
- "Sort my photos." (into year and month folders, screenshots separately; "undo" puts them back)

Everything from Nova works as well: opening apps ("open files", "open settings") and documents, closing apps, plans for complex tasks, learned skills, undo, and scheduled routines.

## Housekeeping

ActOS checks once a day how full your disk is. Above 85%, "Free up disk space" appears on your task list, and on "yes" it shows what uses the most space: biggest folders and files, duplicate files, app caches, the trash, and old installers in Downloads. Removing duplicates and sorting photos can be undone. Only emptying the trash is final, and ActOS always asks first.

## Starting and updating

**Starting:** with the ActOS disk plugged in, a start menu appears for 10 seconds: "Ubuntu" starts ActOS, "Windows Boot Manager" starts Windows. It remembers your last choice. Then the ActOS home screen opens by itself, without a password. (If Windows starts directly instead, open the BIOS with the Delete key once and put the ActOS disk first in the boot order.)

**No passwords:** neither the start nor admin commands ask for a password. ActOS itself still asks you before it runs any admin command, deletes files, or changes the system. Anyone with the laptop in hand can use everything, so keep that in mind once your email is connected.

**Updates:** download a new `actos.zip` into Downloads or plug in a USB stick with it. Within half a minute, even while ActOS is running, a banner appears on the home screen ("ActOS version … is ready to install") with an **Install now** button, and ActOS also asks you. About → **Check for updates** checks right away. Your settings, tasks, memory and skills are kept. (In a terminal, `actos-update` does the same.)

**Signed updates (since 4.2):** ActOS only installs a zip that comes with its signature file (`actos-X.Y.zip.sig`, next to the zip), made with the release key on this laptop (`~/.config/actos-release/`). A zip without a valid signature is refused, so a file that a web page drops into Downloads can't install itself. Keep a backup of that folder: without the key, new versions can't be signed. ActOS asks before every update; a yes is never remembered.

## Privacy

**The permanent record:** everything ActOS heard, did, checked or refused is kept in `~/.actos/ledger.jsonl`, readable only by you, so you can always ask what happened. Long texts (an email, a file's content) are shortened there. It never grows past about 100 MB.

Your tasks, emails, letters, and calendar are processed and stored only on your laptop (`~/.actos/actos.db`). The settings file with your email app password is readable only by your user. Nothing goes to the cloud unless you switch to the cloud brain.

## Known limits

- The local brain is a small 4B model: reliable for single commands and short sequences, less so for long chains of steps. That's what the cloud brain is for.
- Operating apps works best with standard apps (Firefox, Files, Settings, LibreOffice). Apps that don't support accessibility can only be used with typing and key presses.
- A 4B model can misread a deadline or an amount. That's why ActOS shows every extracted task on screen with its source, checks IBANs, and never pays or sends anything itself.
- Outlook.com and Microsoft 365 email aren't supported yet.
- The calendar is read-only: ActOS doesn't create appointments.
- Licensing: the Kokoro voice model is Apache 2.0, so it can be used commercially, but the phoneme tool it relies on (espeak-ng) is GPL, so have that checked before selling. The "Hey ActOS" wake word and the German Piper voice are for testing only.

## Microphone on Ubuntu (version 27)

On the same laptop, Windows boosts and levels the microphone in its driver; Ubuntu doesn't, so words used to drop out. ActOS now:
- sets the microphone to 100% and turns on the laptop's mic boost one step if it was off;
- keeps the half second before you start speaking, so soft first syllables aren't cut;
- learns the room's noise from quiet moments, never from your voice;
- waits for a real pause (1.4 s) before your sentence ends, so a soft word doesn't end it;
- levels quiet speech out before recognition, uses gentler noise reduction and a more careful recognizer;
- keeps the microphone from going to sleep between sentences (also helps calls in other apps).

Settings > Voice > **Test the microphone** records 6 seconds, says if your voice is too quiet, distorted or breaking up, and shows what it understood. The recording is saved as `~/.actos/mic-test.wav`, so you can compare it with the same sentence recorded on Windows. You can also choose the language you speak to ActOS in (English, Deutsch or automatic).

## Version 28: asks once, learns, works with helpers, controls a browser

- **Asked once, then remembered.** When you say yes to a kind of action (installing apps, clicking in apps or on
  websites, running commands), ActOS remembers it and doesn't ask again. Settings > Approvals lists them, with
  "Ask me again" to take any back. Shutting down or restarting is always asked. Steps suggested by an email or a
  web page are asked once per task and never remembered, because that content could be steering the brain.
- **Learns what matters.** Every yes, no, later, done and dropped task teaches ActOS. After two no's, an
  unimportant task stays quietly on your list instead of being asked about again. Important ones (overdue, due
  within two days, top importance, or a kind you always act on) still come back, with longer gaps each time.
  The same sentence is never said twice within 20 minutes. Strong patterns go into ActOS's memory.
- **Workers: ActOS as the lead agent.** Say "create a worker that checks my email every hour" (or a daily research
  digest, a letter watcher, a weather watch, morning priorities). ActOS proposes it with exactly what it may do,
  asks you once, and then it runs on its own schedule with only those tools. Settings > Workers shows them with
  Pause, Stop and Stop all. Since version 3.7 workers may use every tool ActOS has, except payments.
- **ActOS's own browser.** ActOS opens a visible browser window it can read, click and type in ("log in to my
  HomeWiFi account and check the bill"). You sign in once and it stays signed in. It never pays, orders or types
  payment details.
- **Light theme** by default; the ◐ button in the top bar switches to dark.
- **The dock shows the ActOS icon** instead of a generic one.

## Version 29: a bigger, more accurate brain

ActOS switches once to a bigger local brain, if the computer has the memory for it. It downloads in the
background and the current brain keeps working until it's ready.

| Brain | Size | Good for |
|---|---|---|
| Fast (Qwen3 4B) | 2.5 GB | Quick commands in seconds; more mistakes on longer tasks |
| Vision (Qwen3.5 4B) | 3.3 GB | Looking at the screen; used for screen questions when the main brain can't see |
| Large (Qwen3.5 9B, 8-bit) | 10 GB, needs 12 GB RAM | Clearly more accurate, can see the screen, several times slower |
| Extra large (gpt-oss 20B), recommended | 14 GB, needs 16 GB RAM | The most accurate; quicker than its size because it uses only part of itself per word |

On a 4 GB graphics card, a big brain runs mostly on the processor, so answers take longer than with the Fast
brain. It stays loaded for 4 hours so it isn't reloaded for every question. Settings > Brain switches back any
time. For the best accuracy and speed together, "Cloud first" with the free Groq key is still the strongest option.

## Version 30: fixes from the 22 November report

- **Only the big brain is kept.** ActOS removes every other downloaded brain once, and again after each switch to a
  bigger one. The small memory model always stays, because everything ActOS remembers depends on it.
  Settings > Brain also has "Remove the other brains".
- **The memory model comes back by itself** if it's missing, and memory catches up afterwards.
- **Memory no longer gets stuck** when the same piece arrives twice.
- **A failed brain download is tried again** every half hour instead of giving up (usually it was no internet).
- **Read-only commands** like `ollama list` or `git status` aren't asked about any more.
- **Saving a draft** in your own folders after reading an email no longer comes with a warning; it can be undone.
- A guessed folder like `/home/user` now means your home folder.
- Gemini can take over a task halfway when Groq hits its free limit.
- The microphone boost is set to +10 dB once (it was at the maximum +30 dB, which distorts); after that your own
  setting stays.

## Version 31: full control from the app, and updates that install

Why "Install now" did nothing: in app mode ActOS had no admin rights, so updates, app installs and admin
commands needed your password, and ActOS (running in the background) tried to open a terminal for it that
appeared behind its window or not at all.

- **Your choice, once.** When you run the installer in a terminal, it asks whether ActOS may run admin commands
  without your password. Say y for full control. It's never switched on by a background update.
  Undo any time: `sudo rm /etc/sudoers.d/90-actos-nopasswd`.
- **No terminal windows.** If you said no, Ubuntu's own password dialog appears when admin rights are needed.
- **Updates install from the button,** with progress and any error shown in the banner. After your first yes,
  later updates install by themselves. Only ActOS restarts afterwards, not the laptop.
- **Commands:** sudo works from the background, apt never stops to ask yes/no, and long installs or upgrades run
  in the background and report in the conversation when done (no more 2-minute cut-off).
- **Installing apps** also tries Flatpak (Flathub) when apt and Snap don't have it.

## Version 32

- Installing or updating never downloads a brain you already have. The brain you use is kept, and a large brain
  already on the laptop counts too. Only what's actually missing (for example the memory model) is downloaded.

## Version 3.3

Versions are named after the build number: build 32 was 3.2, this is 3.3, then 3.4 and so on.

- **Fast and large brain, chosen per task.** Quick commands (open an app, set a reminder, the next task) go to
  the fast brain and answer in seconds. Anything that needs thinking (writing, summarizing, research, plans,
  several steps) goes to the large brain. If the fast brain gives up, the large one takes over the same task.
  Both share the same conversation and memory, so nothing is lost when switching. Settings > Brain: Automatic,
  Always fast, or Always large. Cleaning up keeps both brains and the memory model.
- **Workers clean up after themselves.** Ask for a one-off worker ("research filament suppliers once and
  report"): it does the job, reports, and removes itself. Stopped and finished workers are cleaned up after a day,
  or right away with "Clean up finished" or "clean up the workers". A worker that has found nothing 20 times in a
  row is mentioned once, so you can stop it.

## Version 3.4

- **Inkling 2 Mini** (Thinking Machines, Apache 2.0) as a large-brain option in Settings > Brain: a compressed
  version (11.7 GB) that fits a 16 GB laptop. It sees the screen and uses only 3.4B of its 26B parameters per word.
  Its answers are capped and repetition is discouraged, because it can get stuck in long reasoning loops.
- If a large brain can't run at all (for example a model too new for your Ollama), ActOS does the task with the
  fast brain and tells you once how to update Ollama.

## Version 7.4: a tidy task list

- **One row per task.** The tick box, the title with its details, and the Done and Not needed buttons are on one line.
- **Select all, then Delete all**, on the same line as "Urgent" and "Later". Tick only a few and the button says how
  many, for example "Delete 3". It deletes from that list only. **Undo** stays for 15 seconds.
- **The email line** ("Email checked 23:23 · nothing new") sits beside All, Grouped, Work and Personal. Tap it to see
  the emails, as before.
- More room for tasks. In a narrow window, Later goes under Urgent.
- **Drag tasks where you want them:** to Urgent or Later, to a group such as "Put off", to Work or Personal, or onto the
  Work and Personal buttons at the top. Ticked tasks move together. A task stays where you put it, and Undo puts it
  back. On a touch screen, drag by the dots. With the keyboard, press Enter on the dots.
- **A new look:** violet, magenta and teal, in light and dark. Urgent is coral, Later is blue, Work is violet, Personal
  is teal. The globe behind the conversation moves faster while ActOS works and pulses while it listens or speaks.

## Version 7.3: "Hey Nova", listening until you stop, typing in the right window

- **The wake phrase is "Hey Nova"** (the owner's choice). Another phrase can still be set in Settings > Voice.
- **ActOS keeps listening after the wake phrase** until you have been quiet for more than 20 seconds (it waits up to
  25 seconds for each next sentence). Before, it stopped after 6 to 10 seconds.
- **Typing goes into the app you asked for.** "Open the text editor and write hello" typed into another window:
  on Ubuntu, opening an app that is already running doesn't bring it to the front. ActOS now asks the app itself to
  come forward, and opens a new empty document (Ctrl+N) before typing, so a document you have open is never changed.
- **Confidential means only your confidential topics.** A remembered file or an old conversation that mentions one
  no longer keeps every request off the cloud brain; those lines are left out of what is sent. A request stays on
  this computer only when you name a topic or a step opens one of their folders.
- tests/test_decisions.py: one test per owner decision, starting with D2 and D20.

## Version 7.2: "Okay Nova, do this" in one breath, and the cloud brain is used again

- **The wake phrase and the command in one breath.** The small wake recognizer often wrote only the command
  ("Open the text editor and write hello") and left "Okay Nova" out, even at slightly different volumes. Now, for
  longer speech, the first piece up to the first pause is also heard on its own; when that is the wake phrase,
  ActOS wakes and the command comes from the whole sentence.
- **The cloud brain was never used.** One rule sent with every request gave the name of a confidential project as
  an example of a program name, so every request counted as confidential and stayed on the slower local brain. The
  examples are now neutral (Blender, VLC), and a test checks that no rule, tool description or prompt holds a
  confidential word.
- **Writing in an app types into it.** "Open the text editor and write hello" saved a file in Documents and said it
  wrote in the editor. A new rule: open the app, then type into it; write a file only when asked for one.
- **README matches the spec.** "Stop listening" no longer says it lasts after a restart, and the list of when
  ActOS asks now matches the ask policy (it doesn't ask before installing).
- **ACTOS-SPEC.md** is the specification; CLAUDE.md points to it first.

## Version 7.1: "Okay Nova" heard on a real voice, microphone at 80 %

- **The wake phrase is heard more reliably.** The small recognizer that listens for the wake phrase is now primed
  with the phrase itself ("Okay Nova.") instead of "The assistant is called Nova." On the owner's voice the old way
  turned "Okay Nova" into "Open over" and "Okay, no word", and the log filled with "The assistant is called Nova"
  lines that nobody said. Checked on 40 kept recordings and 45 clips of room noise: both real wake phrases woke
  ActOS, nothing else did.
- **Microphone level on this laptop: Capture 80 %, no boost.** At 60 % a normal sentence peaked at -36 dBFS (too
  quiet); at 80 % it peaks near -9 dBFS with no clipping. Your own level is kept; change it with Louder/Quieter in
  Settings > Voice.
- **Tests no longer show desktop notices.** Running the test suite used to pop "New task from email" notices for
  made-up emails ("Pay invoice 42 (from Anna Weber)") on the real desktop. tests/conftest.py now catches them.

## Version 7.0: MCP, more tools from other programs, and ActOS for Claude

- **ActOS uses MCP servers.** An MCP server gives ActOS more tools. Add one in Settings > Connections (a name and the
  command that starts it, or the address of a remote server), or in `~/.actos/mcp.json` in the same format as the
  Claude desktop app. No server is on at first. A server that fails is tried again every 5 minutes and never holds
  up the start.
- **The same rules as ActOS's own tools:** a tool about paying is never offered; a tool that sends, posts or deletes
  asks first; what a server answers counts as outside material; while a request holds confidential material, only
  servers marked "runs on this computer" are used; tokens in a server's settings are never written to the log.
- **ActOS as an MCP server** for Claude Code and the Claude desktop app: `claude mcp add actos -- /usr/local/bin/actos mcp`.
  It offers list_tasks, add_task, complete_task, whats_next, say, look_at_screen and run_actos_request. ActOS must
  be running. A request through MCP counts as outside material, so ActOS asks before running commands or sending
  anything, and it never pays. Every call is in the ledger as coming from MCP.
- Uses the official MCP Python SDK (version 2.3); the update installs it.

### Adding MCP servers

Servers that run on this computer work now. Example for `~/.actos/mcp.json` (the reference file server from
github.com/modelcontextprotocol/servers, needs Node.js):

```json
{"mcpServers": {"files": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "~/Documents"],
                          "local": true}}}
```

Gmail, Google Calendar and Slack (checked 18 Dec 2026):

- **Google** runs official MCP servers for Gmail (`https://gmailmcp.googleapis.com/mcp/v1`) and Calendar
  (`https://calendarmcp.googleapis.com/mcp/v1`). **Slack** runs one at `https://mcp.slack.com/mcp`.
- All three need an OAuth sign-in (a Google Cloud OAuth client, or a registered Slack app). **ActOS's MCP client
  can't sign in to remote servers yet,** so these don't work from ActOS today. Until then ActOS keeps reading Gmail
  and the calendar the way it does now (IMAP and the calendar link).
- The old Slack server in Anthropic's reference collection is archived (May 2025); don't use it.

## Version 6.9: "do it on the screen"

- **New ability "do on screen":** say what you want done in an app ("open the text editor and write hello").
  ActOS looks at the window, does one step (click, type, press keys, scroll, open an app), looks again to check
  what changed, and goes on, up to 20 steps. Every step shows in the activity list.
- The Stop button or the wake phrase ends it at once, also between choosing a step and doing it.
- It uses the local brain only, so a confidential window never goes to a cloud brain. It never pays or orders: a
  "Place order" or "Pay now" button ends the job.
- Tried on this laptop with the local brain: for "open a new terminal tab" it chose the New Terminal button in
  9.6 seconds.

## Version 6.8: acting on the screen

- **click_element:** clicks a button, link, tab or field by its name or by its number from "screen elements". It uses
  the app's own click first (needs no place on the screen, so it works on Wayland), then the mouse when the place
  on the screen is known. When a window can't be read at all (games, some video players), ActOS takes a
  screenshot and the local vision brain finds the spot. The picture stays on this computer.
- **type_into:** types into a field by name or number; when the field can't be filled directly, ActOS clicks it
  and types. **scroll:** up or down, 1 to 20 steps.
- Never pays: a button like "Pay now", "Place order" or "Buy now" is never clicked, also with the older click
  ability. A card number or IBAN is never typed. Clicking "Send" or "Post" asks first.

## Version 6.7: reading the window in front

- **New ability "screen elements":** ActOS lists the buttons, fields, links and tabs of the window in front,
  numbered, with where each one is. It reads them from Ubuntu's accessibility layer (the one screen readers use),
  so it needs no picture and works for most apps.
- Checked on this laptop (Wayland): apps give the places inside their window; places on the whole screen are
  only used when the desktop gives real ones.
- What a window shows counts as outside material, like an email or a web page.

## Version 6.6: seeing the screen on Wayland

- **Screenshots through Ubuntu's permission.** On Ubuntu with Wayland, gnome-screenshot only gives an empty picture,
  so "look at the screen" failed. ActOS now asks Ubuntu for the screenshot. The first time, Ubuntu asks if ActOS
  may take screenshots: click Allow, and it works from then on without asking. The picture is kept in ActOS's own
  folder (the last 5), not in Pictures.
- If there's no answer, ActOS says to click Allow; if screenshots never work, it says to pick "Ubuntu on Xorg" at
  the login screen. gnome-screenshot and the other tools are still tried on X11.
- **Settings > Report** shows which way works and has a "Test seeing the screen" button. The report has a
  "Seeing the screen" section.

## Version 6.5: fixes from the 15 to 18 December reports

- **Stop listening only when you say so.** The brain can no longer switch the microphone off by itself. Saying
  "stop listening" still works. The window shows "Microphone off: tap to turn on", and the report lists the last
  5 times listening was switched on or off and why. After a restart ActOS always listens.
- **Microphone levels.** ActOS sets the microphone hardware to 60 % with no extra boost at start (it was at
  +30 dB and clipped), and keeps any level you set yourself (ACT_MIC_LEVELS=off leaves it alone). Settings >
  Voice has a level meter that says too loud, too quiet or good, with Quieter and Louder buttons. ActOS measures
  the room noise at start. "Only my voice" can be switched off, and switches itself off for a day when it turns
  away more than 3 of your answers. The report lists missed speech and why it was missed.
- **A question nobody answered is not a no.** ActOS asks twice, then waits 2 minutes on the screen. With no clear
  answer it puts "Waiting for your answer: ..." on the task list instead of treating it as no.
- **Email.** Checked every 10 minutes even when the brain is busy (it tries again a minute later). Emails it
  couldn't sort are retried 3 times, then shown under "Couldn't sort, please look". A line under the task lists
  says when email was last checked and what came of it. New tasks from email are announced and shown as a
  desktop notification.
- **Clear several tasks at once.** Tick tasks (or a whole list) and press "Clear selected"; Undo brings them
  back. The list keeps its place when it refreshes. Also on the phone page.
- **Tool errors fixed.** A number given where text was expected no longer breaks a tool. Web search during an
  outage says "The internet isn't working right now" and tries again once the connection is back. The local log
  says which confidential word made a request stay on this computer; the report hides the word.
- **ActOS asks before sending or posting:** sending an email or message, posting, publishing, uploading to a site,
  submitting a form. One yes counts for the current task.

## Version 6.4: the right wake phrase on screen

The start banner said "Say Hey Jarvis" even though ActOS listens for "Okay Nova". The banner and the panel now
show the wake phrase that is really in use, and follow it when you change it in Settings.

## Version 6.3: better Hindi

- **Hindi is heard by a model trained on Hindi** (Collabora's faster-whisper-small-hindi, CC-BY-4.0). Tested on
  20 Hindi sentences: the old model got 52.7 % of the words wrong, the new one 16.9 to 18.9 %, at the same speed.
  It loads the first time you speak Hindi and leaves the memory after 5 minutes without Hindi (about 250 to 500 MB).
- **Indian English stays on the main model:** five open models trained on Indian English were tested on recorded
  Indian English lectures none of them had seen. None was clearly better (best 16.0 % against 17.0 %).
- Off with ACT_LANG_MODELS=0. If the Hindi model is missing, Hindi uses the main model as before.

## Version 6.2: several helpers at once

- **Helpers:** say "at the same time", "meanwhile" or "in parallel" ("Okay Nova, at the same time download VS Code,
  check my email and find train times to Munich") and ActOS splits the request into jobs and starts one helper
  agent per job. They work in the background while you keep talking; each one says when it's done, and you hear
  when all are finished. "List the helpers" and "stop the helpers" (or "stop everything") work too.
- **Same safety as 6.1:** helpers ask only before deleting, unsafe sites or downloads, paying and shutting down.
  Each helper is its own task: a yes given to one doesn't count for another, and a helper started from an email
  stays careful. Questions come one at a time and say which helper asks. Helpers never pay and never start
  more helpers.
- **Fair sharing:** at most 4 helpers at once (more wait their turn); the screen, keyboard and ActOS's browser are
  used by one helper at a time. The brain is shared, so thinking steps take turns, while downloads, installs,
  commands and web pages really run side by side.

## Version 6.1: asks less, hears three languages

- **Fewer questions:** ActOS now just does what you ask. It still asks before deleting or removing anything,
  before an unsafe web address or a program download from outside Ubuntu's app sources, before anything to do
  with paying, and before shutting down. Everything it did without asking is in the ledger ("what did you do today?").
  A yes is no longer remembered for later tasks; within one task one yes still covers the next steps.
- **Steps steered by an email or web page** still ask when they run a command, hand a job to a coding agent,
  write outside ActOS's folders or send words to a website, because such text could be trying to carry your data out.
- **English, Hindi and Spanish:** Settings > Voice > "English, Hindi or Spanish". Each sentence's language is found
  by a small extra model (0.5 s) and then heard in that language, with a hint in that language. English wins
  unless the other language is clearly more likely, because English with an Indian accent is often scored partly
  as Hindi. Yes and no work in all three ("haan", "हाँ", "sí", "nahi", "नहीं").
- Fixed: the 6.0 filter for invented video endings would have dropped every Hindi sentence (it looked for a to z).

## Version 6.0: hearing less that wasn't said

- **Invented video endings:** on background sound Whisper sometimes writes things like "Thanks for watching, please
  subscribe and hit that like button." Only the short ones were caught; on 16 Dec a long one was taken as an answer
  and a task was put off. Transcripts made only of such endings are now ignored; real requests with those words
  ("remind me to subscribe to the newsletter") still count.
- **Wake phrase:** when the recognizer repeats its hint sentence ("The assistant is called Nova.") before your
  words, only the hint is removed; before, your "Okay Nova, ..." was thrown away with it.
- **Live activity:** pure hint echoes are no longer listed (60 to 150 an hour in a normal room); near misses still are.

## Version 5.9: a new look

- **New look, same ActOS:** softer cards with depth, a frosted top bar and a floating message bar, the ActOS tick as
  the logo, gradient Talk and Yes buttons, coloured labels in the activity list, clearer task cards (overdue and
  "now" get a side stripe), and a calmer dark theme. Every button, list and action works as before.
- Narrow windows and phones no longer scroll sideways.
- Tests: a test run no longer downloads brains. Until now about six requests per run reached the real Ollama and
  slowly downloaded gpt-oss:20b over Wi-Fi in the background. The test setup now refuses every brain download or
  removal and writes down which test tried.

## Version 5.8: brains leave memory sooner

- **Memory:** how long a brain stays in memory after its last use is one setting, ACT_KEEP_ALIVE (fast brain, memory
  and vision helpers; default 30m) and ACT_KEEP_ALIVE_LARGE (large brain, default 10m). Before, ActOS asked for
  30 minutes in every request, whatever Ollama was set to. With 1m the RAM is free a minute after you stop
  talking; the first answer after a break then waits a few seconds while the brain loads.
- Updates keep your value, also in Ollama's own setting.

## Version 5.7: the first step to Windows, and settings that count after a restart

- **Settings after a restart:** ActOS reads /etc/actos/actos.env again before every start. Before, a changed setting
  only counted after logging out and in.
- **Windows, first step:** the parts that differ between Ubuntu and Windows are now in one place (app/engine/host.py):
  install folder, opening files and links, memory size, the Downloads folder, private files. The window uses
  pywebview (Edge's engine) when WebKitGTK is missing. Abilities that still need Linux (screen control, typing,
  Wi-Fi, installing apps, running commands) say "not on Windows yet". install.ps1 is a first, untested installer.
- **GitHub:** tools/make-public.py makes a copy without anything personal and checks it; public/ holds the license
  (MIT), the disclaimer and a Windows check that runs on GitHub after every upload.

## Version 5.6: the microphone, the Wi-Fi, and ActOS for everyone

- **Microphone:** the built-in microphone was overloaded. At 100 % volume PipeWire also turns its hardware boost to
  the maximum (+60 dB in total), and the chip's slow electrical drift then fills the converter to its limit. Speech
  clipped and the wake listener kept "hearing" its own hint sentence. ActOS now keeps built-in microphones at 50 %
  (ACT_MIC_HW_VOLUME) and filters the drift out (below 70 Hz, nothing of the voice is there; ACT_MIC_HIGHPASS=0
  switches it off).
- **Wi-Fi:** for Intel cards whose firmware keeps crashing ("Microcode SW error"), the Wi-Fi fix now uses 802.11n
  and no Bluetooth airtime sharing. Measured: 23 crashes per 30 minutes before, 0 after (300 Mbit/s instead of 650).
- **Personal things are settings:** confidential projects (never sent to a cloud service) are
  ACT_CONFIDENTIAL_WORDS and ACT_CONFIDENTIAL_DIRS; speech words ACT_STT_WORDS and ACT_STT_SENTENCE. New installs
  start empty; your own values stay.

## Version 5.5: calendar events are never tasks

- ActOS no longer makes tasks from calendar events, not even "prepare for ..." tasks. Your appointments stay
  in the calendar, in Today, and in the reminder before they start.
- The tasks made from calendar events before 5.5 are closed once when you update. They stay in the database.

## Version 5.4: several mailboxes, Outlook and Microsoft 365

- **Other accounts** (Settings > Email): add as many mailboxes as you like. Gmail, GMX, web.de and others with
  their app password; Outlook, Hotmail, Live and Microsoft 365 (also work addresses) with Microsoft sign-in.
- **Microsoft sign-in:** ActOS shows a short code; open microsoft.com/devicelogin on any device, type it, sign in.
  ActOS never sees your Microsoft password and renews its pass by itself (kept in ~/.actos, only for you).
  Microsoft asks for a one-time app ID; Settings > Email has the five steps. Microsoft 365 work accounts may need
  your administrator's OK.
- Every mailbox goes through the same email door. One mailbox failing doesn't stop the others. Reply drafts are
  saved in the mailbox the email came to, and "open the email" opens the right Gmail account.

## Version 5.3: your tasks on the phone from anywhere, through your own GitHub

- **A new phone page.** Two tabs: Tasks and Chat. Tasks shows Today, This week and Later (groups fold open).
  Tick the circle to finish a task, or tap ⋯ for Done and Drop, with Undo. Light and dark. Phones on the home
  Wi-Fi or Tailscale get this page too; "?full" after the address still opens the computer's page.
- **The microphone stays in the page.** On a secure (https) page the phone's speech recognition writes your words
  as you speak and sends them. The recorder app no longer opens. On the plain home-Wi-Fi address phones don't
  allow recording in a page, so the button explains to use the keyboard's microphone key.
- **Anywhere through GitHub, no app needed** (Settings > Phone). Your free GitHub account holds two repositories:
  actos-phone (public, only the page) and actos-phone-data (private). ActOS writes your tasks there every half
  minute, locked with AES-256-GCM; GitHub only sees scrambled text. The key and access pass reach the phone only
  through the QR code on the computer's screen.
- **What the phone may do:** add a task, tick one off, put one back, ask about your tasks. Never run anything on
  the computer. "Make a new QR code" locks out old phones. ActOS checks each hour that the page on GitHub is
  still its own and puts it back if not.
- Everyone who installs ActOS uses their own GitHub account, key and page. Nothing goes through anyone else.

## Version 5.2: important mail from Gmail's other tabs

- ActOS now also looks in Promotions, Social and Forums, but only at mail with words like invoice, bill,
  overdue, Rechnung, Mahnung, deadline, Frist, appointment, Termin, contract, Vertrag or signature (at most 15).
  The email door then decides as for any mail: only what you must act on becomes a task.

## Version 5.1: events that are over leave Urgent

- Preparing for an event (an interview, a meeting, an appointment, a trip) and the event itself leave Urgent once
  its time has passed. They go to Later, "Events over", where one tap clears them all.

## Version 5.0: Urgent is this week, Later in groups, the sorter acts by itself

- **Urgent** shows what's due this week (within 7 days), tasks overdue for at most a week, and new most-important
  tasks without a deadline. Everything else is under **Later**.
- **Later is in groups:** Past due, Events over, No action needed, Put off, Due later, No deadline. Each group has
  a **Clear** button: tap it, then tap again to confirm. **Undo** brings the whole group back.
- Suggestions and the morning briefing come from Urgent first. Old past-due tasks and events that are over are
  never suggested.
- **The backlog sorter acts by itself:** once a day (not at night) it puts the emails behind your tasks through the
  email door and moves what needs nothing from you to Later, then says what it moved. "Undo the backlog move"
  brings them back.

## Version 4.9: the microphone survives Chrome Remote Desktop and updates

- Chrome Remote Desktop puts its own audio settings into the whole desktop session. Everything started after
  it, ActOS too, then used its virtual audio, which has no microphone: from 14 to 15 December ActOS couldn't
  hear and crashed now and then. ActOS and its window now always use this laptop's sound card.
- Updates restarted only part of the sound system (WirePlumber), which left the laptop without microphone and
  speakers. Now the sound system is restarted only when ActOS's audio setting changed, and then as a whole,
  without Chrome Remote Desktop's settings.
- The tests pass at any time of day (7 failed when run after 22:00, because of the quiet night).

## Version 4.8: updates that don't download brains you don't use

- Every update started from the window tried to download qwen3.5:4b, a brain that was never installed: the
  configuration still named it, and the update inherited that from ActOS. Now only the brain chosen in Settings
  counts, and the configuration is set to the brain you really use.
- If Ollama is still starting during an update, the brains are left as they are. Before, they all looked
  missing and were downloaded again.
- Opening ActOS from the dock always starts it when it isn't running. Before, another program that only
  mentioned its path (a terminal, an editor) made the launcher think ActOS was already running.

## Version 4.7: the window reconnects, the dock icon always works

- When ActOS restarted after its page had loaded, the window stayed on a dead page. Now it shows
  "Reconnecting to ActOS…" after 3 seconds without an answer and loads ActOS again when it's back.
- Clicking ActOS in the dock while a window is open brings that window to the front. Before, a stuck window
  made the icon do nothing.

## Version 4.6: the window always comes back

- On 15 December ActOS kept running but its window could not connect: another program (Falcon Studio) had
  taken its port during a restart, and ActOS tried only once. Now it tries again every round, and the window
  connects as soon as the port is free. The log says which port is blocked. Falcon Studio 2.8.7 uses its
  own ports, so this doesn't happen with it again.
- The log (`~/.actos/actos.log`, the Log button) stopped growing after it was first trimmed, because ActOS kept
  writing into the old file. It is now trimmed in place.

## Version 4.5: your phone from anywhere

- **Away from home.** With Tailscale signed in on the computer and on the phone (free app, same account), the
  phone reaches ActOS from any network: check tasks, talk, tick things off. It's a private network: encrypted
  end to end, nothing is open to the internet, only your own signed-in devices get there.
- Settings > Phone shows the address and a QR code under "Away from home". Pair with the same 6-digit code.
- Switching phone access on also gives ActOS a secure https address inside Tailscale, so speaking into the phone
  works there too (needs HTTPS switched on once in the Tailscale admin page). Switching it off removes it.
- A phone coming through Tailscale is always treated as a phone: it can't change settings or keys, even though
  Tailscale's https address forwards from this computer.

## Version 4.4: a worker that sorts your old tasks

- **Backlog sorter.** Say "sort my email backlog". ActOS proposes a one-off worker; after your yes it puts every
  email behind your open tasks through the 4.3 door, in the background. The cloud brain sorts when a key is set;
  Falcon emails stay on the laptop. It waits while you talk to ActOS.
- When it's done it says how many tasks need nothing from you (events, newsletters or notices, security notices).
  Say "move them to Later": they stay visible under Later, marked "no action needed", and are never offered.
  "Undo the backlog move" brings them all back. Nothing is deleted.
- "How far is the backlog sorter?" and "stop the backlog sorter" work too.

## Version 4.3: only email you must act on becomes a task

- **A strict door for email.** Before a task is made, the fast brain answers one short question: who sent it,
  is it about an event, and does the user have to act (pay, sign, a person waiting for an answer, an official
  deadline)? Fixed rules decide from that. Bills always come in. Codes, newsletters, notices and invitations
  don't. Tested on 188 of your past emails before release.
- **Events are never tasks.** You see them in the calendar. "Attend", "Join" and "Add to calendar" tasks are dropped.
- **Said once, not listed.** The morning briefing says how many emails needed nothing ("5 emails needed nothing
  from you (3 newsletters or adverts)"). Security notices, like an unknown sign-in, are named there.
- **No repeated tasks.** A reminder or a reply in the same thread, the same sender asking again, or a nearly
  identical task from anywhere merges into the task you have. It keeps the earlier deadline. A finished or
  dropped task stays away for 14 days, so next month's bill still comes in. Your own name never counts.
- **Cloud sorting (optional, off).** Settings > Email: "Sort emails with the cloud brain". Faster. Emails about
  Falcon never leave the laptop, and if the cloud fails the laptop sorts.

## Version 4.2: no more freezes, safer by design, a clearer window

- **A memory guard.** On 8 December the laptop froze when memory ran out. Now the large brain leaves memory
  10 minutes after its last use (it was 4 hours). Before using it, ActOS checks free memory, unloads idle brains
  if that makes room, and otherwise does the task with the fast brain and says so. Every minute it also checks
  free memory and unloads idle brains, or one that has grown far beyond its size. Each step is in the log
  as MEMORY. Settings: `ACT_KEEP_ALIVE_LARGE`, `ACT_MEM_GUARD`, `ACT_MEM_MIN_MB`, `ACT_MEM_RSS_RATIO`,
  `ACT_MEM_CHECK_SECONDS`, `ACT_LARGE_NEED_MB`, `ACT_GPU_MB`.
- **Paths that work.** Common slips are fixed when ActOS only reads: `~/Documents/Downloads/x` becomes
  `~/Downloads/x`, `/home/username/...` becomes your home, wrong upper or lower case under your home is
  corrected, and `cd` into a file goes to its folder. Paths with spaces are quoted. A command that writes,
  moves, copies or deletes is never pointed somewhere else, and you always see the command that really runs.
- **Unused brains.** In a quiet moment ActOS asks once whether to remove brains nobody uses, and how much space
  that frees. "Later" asks again in 6 hours; "no" stops asking about those brains.
- **Security.** Updates must be signed (see Starting and updating). "No, don't do it" is no longer heard as yes,
  and an answer must start with a yes word. Emails, documents and web pages can't make ActOS change its own
  settings, read your passwords or keys, or send data out without asking. The private calendar link is hidden
  in the log and the report. Anything about Falcon stays on this laptop, also in the cloud brain's memory.
  Workers start every run with a clean slate. Files ActOS keeps are private to you from the first byte.
- **Phone.** The phone connection is only open while phone access is on, and it comes back by itself after a
  Wi-Fi drop. A pairing lasts 30 days. **Phones paired before 4.2 must pair again** (Settings > Phone on the
  computer). Settings, updates and worker controls are only on the computer; the phone says so.
- **The window.** On a phone, a Tasks tab shows your list. Clearer colors in the light theme, a visible
  keyboard focus, bigger touch targets, real buttons for the ticks, calmer motion (and none if your system asks
  for less), and screen reader labels and announcements.
- **Big jobs for Claude Code** without a folder now get their own new folder in `~/Documents/agent-jobs`.

## Version 4.1: only what matters, Work and Personal, quiet nights, dark evenings

- **Fewer, better tasks from email.** Replies to invitations ("Accepted: ..."), receipts, order and shipping
  notes never become tasks; they are still kept in memory, so you can ask about them. Other emails bring at
  most two tasks, and an email from a machine (no-reply, alerts) at most one. Steps that belong together become
  one task. Only things you really have to act on are kept.
- **Work and Personal.** Every task is Work or Personal. Above the task list: All, Grouped, Work, Personal.
  Work means your job and company: colleagues, clients, partners, interviews, and the names in
  `ACT_WORK_WORDS` (Falcon, Globex).
- **A list that moves with the day.** The order is ActOS's live ranking. As a deadline comes closer, a task
  glides up to its new place; new tasks fade in.
- **Quiet at night.** From 22:00 to 07:00 ActOS doesn't speak up on its own: no questions, reminders or
  update offers. It still answers when you talk to it. Change it with `ACT_QUIET_FROM` and `ACT_QUIET_UNTIL`.
- **Dark in the evening, bright in the morning.** The window turns dark at 19:00 and light at 07:00, with a
  soft fade. The button in the top bar switches between automatic (◐), always light (☀) and always dark (☾).
- **A sharper icon,** drawn for every size from 16 to 512 pixels, with depth and a cleaner tick.
- **Updates no longer fail on a weak connection.** The installer now waits up to a minute for the local AI
  engine to restart. A brain that can't be downloaded during an update no longer stops the update; ActOS
  downloads it later.

## Version 4.0: long installs in the background

- **ActOS stays usable while a big program installs.** If an install takes more than 20 seconds (Falcon
  Studio takes 20 to 60 minutes), it carries on in the background. ActOS says so, keeps answering you, and
  tells you when it's done, or why it didn't work.
- **No one-hour cut-off.** Install scripts, Python and Node packages and Flatpaks run as long as they need.
  Every 5 minutes ActOS tells you the last step it saw.
- **Stop works.** Press Stop while you're still in that request, or later say "stop the installation".
  Everything the install started is ended too.
- **The unpacked folder wins.** If `falcon-studio.zip` and the folder `falcon-studio` are both in
  Downloads, ActOS installs from the folder and doesn't unpack the zip again.

## Version 3.9: big jobs go to Claude Code, or to Antigravity

- The wake phrase is now "Okay Nova" ("Hey Nova" works too). In tests "Hey ActOS" was recognized 0 times out of 12
  when spoken quietly, "Okay Nova" 12 out of 12, with no false alarms on normal talk. Change it in
  Settings > Voice.
- What you start yourself (the Talk button, or the first sentence after "Okay Nova") is never filtered out.
- Learning your voice now checks each recording: it must contain the sentence you were asked to read, or you
  read it again. (Before, it could record its own beeps instead of you, and then ignore you.)
- When ActOS asks yes or no and hears nothing, it asks once more instead of taking silence as no.
- Tasks: every task is shown, with no limit, in two lists: Urgent (overdue, due within two days, or most important)
  and Later (everything else, and what you put off with Later, shown with when it comes back).
- Hearing: the name hint is no longer heard as if you had said it; soft speech is no longer thrown away; answers to
  yes or no are never filtered; if ActOS hears sound but no words after you tapped or said the wake phrase, it asks
  you to repeat once.
- ActOS keeps its last 40 recordings, with what it understood, in ~/.actos/heard (only on this laptop, deleted after
  two days), so hearing problems can be checked with the real sound. Off with ACT_KEEP_RECORDINGS=0.
- Say "ask Claude Code to tidy up my scripts folder", or give ActOS a big job on files or code. ActOS asks once,
  then hands the job to Claude Code on this laptop, in that folder, and tells you its summary.
- When Claude is at its usage limit (or not signed in), Google's Antigravity agent does the job instead.
  Sign Antigravity in once: type `agy` in a terminal.
- The agents are told never to pay, order or enter card or bank details. Falcon design details and Falcon's
  data folder are never handed to them. The Stop button ends a running job.
- Better hearing: Whisper is told the names you use (ActOS, Falcon Studio, Inkling, Claude Code, Antigravity,
  CFD ...), which halved the misheard words in tests (8.7% to 4.8%) and fixed most names. Add your own words
  with ACT_STT_WORDS="Name one, Name two" in /etc/actos/actos.env.
- ActOS knows your voice. Say "Okay Nova, learn my voice" (or Settings > Voice > Learn my voice) and read four
  sentences. From then on speech in other voices (the TV, the radio, other people) is ignored, also in follow-ups
  and when ActOS asks yes or no. The voiceprint stays on this laptop (~/.actos/voiceprint.json).
- No wake phrase every time, if you like: say "listen without the wake word" (or choose it in Settings > Voice).
  ActOS then listens all the time, but only acts on your voice and only on what's meant for it; talk to other people
  is left alone. Say "use the wake word again" to go back. Very short commands (under about a second) need the
  wake word or the Talk button, because a voice can't be recognized from one word.
- What Whisper invents on silence or noise (a lone "You", "Thank you") and stretches it isn't sure anybody spoke
  in are dropped instead of acted on.
- Fixed: after you choose a large brain, an older one-time step can no longer switch it back.
- Fixed: after an update, ActOS could start twice (and hear and answer twice). Now only one runs.

## Version 3.8: two shared brains, and the cloud says when it's at its limit

- Two local brains for everything: the fast qwen3 4B for quick commands and Inkling 2 Mini for anything that
  needs thinking. ActOS switches to them once both are downloaded; until then the current brains keep working.
- Falcon Studio uses the same two. ActOS writes the choice to `~/.config/local-brains.json`, so each model is
  stored and loaded once instead of every app bringing its own.
- When every cloud brain (Claude, Groq, Gemini) has reached its limit, ActOS says so and until when, uses the
  brains on this laptop meanwhile, and says when the cloud is back.
- The fast and large brain are never removed while switching brains.

## Version 3.7: updates that always get through

- A package server that can't be reached no longer stops an update (apt "code 100"). The installer names the
  servers it could not reach, tries once more, and then goes on with the package lists already on the laptop.
- A package that can't be installed is tried on its own, named at the end, and skipped. The rest installs.
- Voice model downloads resume after a drop, and a half-downloaded file is never kept as if it were complete.
- An update starts only when the laptop is online. Offline, ActOS says it waits, and starts the update by itself
  as soon as the connection is back. If the connection drops during an update, it continues when it is back.
- Workers may now do everything ActOS can (install, download, run commands, update, remove apps, delete
  files), except payments. A step that comes from an email or web page is still asked once per task.
- ActOS never types a card number or an IBAN, in any app or in its browser, whoever asks.
- Fixed: the update tests looked in your real Downloads folder.

## Version 3.6: hands-free, quick, and Inkling 2 Mini as the local brain

- **Buttons and the microphone answer at once:** learning (facts, summaries, skills) used to run before every
  input and could hold up a tap or "Hey ActOS" for up to a minute. It now runs in the background only when you've
  been quiet for 45 seconds. Workers wait until you've been quiet for 2 minutes, so they never hold up a request.
- **No lost words after tapping Talk:** recording starts from the moment of the tap (the last seconds of sound are
  kept), the beep no longer delays listening, and the microphone ignores the beep itself.
- **Stop button:** visible while ActOS works or speaks. It stops speaking at once and ends the task before its next
  step; long downloads and installs end early too. Tapping Talk while ActOS speaks makes it stop and listen.
- **The microphone after a restart:** ActOS waits for Ubuntu's sound system at login, tries the microphone a few
  times, and if it still isn't there, keeps checking and switches to voice as soon as it works.
- **Keeps the thread:** every brain sees what the last steps found (search results, files, downloads), so "install
  it" or "open the second one" work. Short follow-ups are understood with the request before them, and you have
  10 seconds to go on talking without the wake word.
- **Inkling 2 Mini is the local brain for thinking tasks:** it downloads once in the background (11.7 GB, only while
  the connection works, continuing after breaks). Quick commands stay on the fast brain. If this Ollama is too old
  for it, ActOS updates Ollama by itself (Ubuntu's password dialog, at most once a day) and switches it on again.
- **Installs anything:** "install Falcon Studio" finds the file in Downloads, Desktop, Documents or Applications
  (spelling slips are fine) and installs it whatever it is: a .deb (through apt, with its dependencies), an AppImage
  (with FUSE and the fix Electron apps need on Ubuntu 24.04+), a snap or flatpak file, a zip or tar archive, a
  Python or Node project (its own environment and a launcher), or an install script. It puts the program in the app
  list ("open Falcon Studio" works), starts it once to check, and says what's wrong if it doesn't start. Links and
  names from Ubuntu's app sources work too. Unsafe archives are refused.
- **Downloads that work:** downloads in ActOS's browser land in Downloads under their real name (never overwriting
  a file you have; a second copy is "file (1).zip"), and the step waits until the file is complete. Links download
  with resume: a Wi-Fi break pauses the download and it continues where it stopped.
- **Typing in any language and layout:** text with umlauts or other scripts, long text, and any non-US keyboard
  layout are pasted instead of typed. Keys work with Ubuntu 24.04's older keyboard tool (its key names are checked,
  so "Enter" never types an R), and its background service is set up so only you can use it.
- **Fixes its own errors:** a missing command says which package has it; failed steps are fixed and tried again (up
  to three different attempts) before ActOS asks you.

## Version 3.5: a connection that recovers

- **Wi-Fi fix for Ubuntu:** `sudo bash /opt/actos/wifi-fix.sh` checks your Wi-Fi card and applies only the fixes
  that fit: Wi-Fi power saving off, driver settings for your card, the Wi-Fi country, reliable name lookups
  (Cloudflare and Google instead of the router), 5 GHz when available (USB 3 disks disturb 2.4 GHz), and a reminder
  about Windows Fast Startup. `--check` only looks, `--undo` removes every change.
- **Connection watchdog:** ActOS checks the connection every 30 seconds and tells apart a Wi-Fi drop, a failing
  name lookup and an internet outage. After 45 seconds it repairs what it can (reconnects the Wi-Fi, resets the name
  lookup); after 2 minutes it tells you what's wrong. Short blips stay quiet.
- **Picks up where it stopped:** when the connection is back, interrupted brain downloads restart right away
  (Ollama continues from where it stopped), and retries aren't used up while offline.
- "Fix my internet" checks and repairs on request. The report shows the connection history and Wi-Fi settings.
