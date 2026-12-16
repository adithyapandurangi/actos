#!/usr/bin/env python3
"""ActOS home screen. Full screen, on top of the Ubuntu desktop.

Shows what ActOS is doing (ready, listening, working, speaking), its current question with big
answer buttons, today's appointments, your tasks (tap one to work on it), and a box to type.
"Desktop" steps aside to the Ubuntu desktop; opening ActOS from the dock brings this back.
Uses only Python's standard library.
"""
import json
import os
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.request
from pathlib import Path

PORT = int(os.environ.get("ACT_PANEL_PORT", "8765"))
DATA = Path(os.environ.get("ACT_DATA", str(Path.home() / ".actos")))
BASE = f"http://127.0.0.1:{PORT}"
FULLSCREEN = os.environ.get("ACT_FULLSCREEN", "0") == "1"   # app window by default; F11 toggles full screen

BG, CARD, CARD_HI, TEXT, MUTED, ACCENT, PURPLE, WARN = (
    "#0F1B2D", "#16253C", "#22385A", "#E8ECF4", "#93A1BA", "#7FD1C7", "#B9A7FF", "#F08F72")
ANSWERS = [("Yes", "yes", ACCENT), ("Later", "later", CARD_HI), ("Why?", "why", CARD_HI),
           ("Done", "done", CARD_HI), ("Not important", "not important", CARD_HI), ("Drop it", "drop it", CARD_HI)]
CONFIRM = [("Yes", "yes", ACCENT), ("No", "no", WARN)]
ACTIVITY = {"ready": ("●  Ready", ACCENT), "listening": ("●  Listening", PURPLE), "working": ("●  Working", WARN),
            "speaking": ("●  Speaking", PURPLE), "starting": ("●  Starting", MUTED)}


class Client:
    def __init__(self):
        self.token = None

    def call(self, path, body=None, timeout=3):
        if self.token is None:
            self.token = (DATA / "panel.token").read_text().strip()
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(BASE + path, data=data, method="POST" if body is not None else "GET",
                                     headers={"X-ActOS-Token": self.token, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except Exception:
            self.token = None  # ActOS may have restarted with a new token
            raise


class Home:
    def __init__(self, root, client):
        self.root, self.client = root, client
        self.state_key = None
        self.show_seq = None
        self.focus_active = False
        root.title("ActOS Panel")  # the window title stays, the desktop protects it by this name
        root.configure(bg=BG)
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        unit = max(11, sh // 72)  # text size follows the screen
        self.f_huge = ("DejaVu Sans", int(unit * 2.6), "bold")
        self.f_big = ("DejaVu Sans", int(unit * 1.45))
        self.f_bold = ("DejaVu Sans", int(unit * 1.05), "bold")
        self.f_text = ("DejaVu Sans", int(unit * 1.05))
        self.f_small = ("DejaVu Sans", int(unit * 0.85))
        if FULLSCREEN:
            root.geometry(f"{sw}x{sh}+0+0")  # full size even where the desktop ignores the full-screen request
            root.attributes("-fullscreen", True)
        else:
            root.geometry(f"{min(sw - 80, 1500)}x{min(sh - 100, 950)}+40+40")
            try:  # a normal app window, maximized
                root.state("zoomed") if sys.platform == "win32" else root.attributes("-zoomed", True)
            except tk.TclError:
                pass
        self.full = FULLSCREEN
        root.bind("<F11>", lambda e: self.toggle_fullscreen())
        pad = unit

        # ----- top bar: name, status, clock, buttons
        top = tk.Frame(root, bg=BG)
        top.pack(fill="x", padx=pad * 2, pady=(pad, pad // 2))
        tk.Label(top, text="ActOS", fg=PURPLE, bg=BG, font=("DejaVu Sans", int(unit * 1.6), "bold")).pack(side="left")
        self.status = tk.Label(top, text=ACTIVITY["starting"][0], fg=MUTED, bg=BG, font=self.f_bold)
        self.status.pack(side="left", padx=pad * 2)
        self.button(top, "Hide", self.to_desktop, CARD_HI).pack(side="right", padx=(pad // 2, 0))
        self.button(top, "Log", self.open_log, CARD_HI).pack(side="right", padx=(pad // 2, 0))
        self.button(top, "Settings", self.open_settings, CARD_HI).pack(side="right", padx=(pad // 2, 0))
        self.button(top, "Report", lambda: self.open_settings("Report a problem"), CARD_HI).pack(side="right", padx=(pad // 2, 0))
        self.clock = tk.Label(top, text="", fg=TEXT, bg=BG, font=self.f_bold)
        self.clock.pack(side="right", padx=pad * 2)
        self.meter = tk.Canvas(top, width=unit * 6, height=unit, bg=BG, highlightthickness=0)
        self.meter.pack(side="right", padx=(0, pad))
        self.mic_label = tk.Label(top, text="", fg=MUTED, bg=BG, font=self.f_small)
        self.mic_label.pack(side="right", padx=(pad, pad // 2))

        # ----- main: left the conversation, right today and tasks
        main = tk.Frame(root, bg=BG)
        main.pack(fill="both", expand=True, padx=pad * 2, pady=pad // 2)
        main.grid_columnconfigure(0, weight=3, uniform="cols")
        main.grid_columnconfigure(1, weight=2, uniform="cols")
        main.grid_rowconfigure(0, weight=1)

        left = tk.Frame(main, bg=BG)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, pad))
        self.card = tk.Frame(left, bg=CARD)
        self.card.pack(fill="x", pady=(0, pad))
        self.question = tk.Label(self.card, text="", fg=TEXT, bg=CARD, font=self.f_big, justify="left", anchor="w")
        self.question.pack(fill="x", padx=pad * 1.5, pady=(pad * 1.5, pad))
        self.buttons = tk.Frame(self.card, bg=CARD)
        self.buttons.pack(fill="x", padx=pad, pady=(0, pad))
        self.idle = tk.Label(left, text="", fg=MUTED, bg=BG, font=self.f_big, justify="left", anchor="nw")
        # The conversation: what you said or typed (right), what ActOS answered (left)
        self.chat_frame = tk.Frame(left, bg=BG)
        self.chat_frame.pack(fill="both", expand=True, pady=(pad // 2, 0))
        self.chat = tk.Text(self.chat_frame, bg=BG, fg=TEXT, font=self.f_text, wrap="word", bd=0, highlightthickness=0,
                            padx=4, pady=4, cursor="arrow", state="disabled", height=4)  # grows to fill the space
        bar = tk.Scrollbar(self.chat_frame, command=self.chat.yview, bg=CARD_HI, troughcolor=BG, bd=0, highlightthickness=0,
                           activebackground=MUTED, elementborderwidth=0, width=max(8, unit // 2))
        self.chat.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.chat.pack(side="left", fill="both", expand=True)
        wide = unit * 10
        self.chat.tag_configure("you", justify="right", spacing1=2, spacing3=2)
        self.chat.tag_configure("actos", justify="left", spacing1=2, spacing3=2)
        self.chat.tag_configure("time", foreground=MUTED, font=self.f_small)
        self.reply = self.chat_frame  # the question card is placed above the conversation
        self.conv_seq = None
        self.local_echo = []
        self.history, self.history_pos = [], 0

        right = tk.Frame(main, bg=BG)
        right.grid(row=0, column=1, sticky="nsew")
        tk.Label(right, text="Today", fg=MUTED, bg=BG, font=self.f_bold, anchor="w").pack(fill="x")
        self.today = tk.Frame(right, bg=BG)
        self.today.pack(fill="x", pady=(pad // 3, pad))
        tk.Label(right, text="Tasks", fg=MUTED, bg=BG, font=self.f_bold, anchor="w").pack(fill="x")
        self.tasks = tk.Frame(right, bg=BG)
        self.tasks.pack(fill="both", expand=True, pady=(pad // 3, 0))

        # ----- bottom: type, what's next, quiet
        bottom = tk.Frame(root, bg=BG)
        bottom.pack(fill="x", side="bottom", padx=pad * 2, pady=(pad // 2, pad * 1.5), before=main)  # always visible
        self.talk = self.button(bottom, "Talk", lambda: self.post("/listen", {}), PURPLE)
        self.talk.configure(font=self.f_big, padx=30, fg=BG, activeforeground=BG)
        self.talk.pack(side="left", padx=(0, pad // 2))
        self.mic_ok = True
        self.entry = tk.Entry(bottom, font=self.f_big, bg=CARD, fg=TEXT, insertbackground=TEXT, relief="flat",
                              highlightthickness=1, highlightbackground=CARD_HI, highlightcolor=ACCENT)
        self.entry.pack(side="left", fill="x", expand=True, ipady=pad // 1.5)
        self.entry.bind("<Return>", lambda e: self.send_entry())
        self.entry.bind("<Up>", lambda e: self.recall(-1))
        self.entry.bind("<Down>", lambda e: self.recall(1))
        self.entry.focus_set()
        self.button(bottom, "Send", self.send_entry, ACCENT).pack(side="left", padx=(pad // 2, 0))
        self.button(bottom, "What's next?", lambda: self.send("what should I do next"), ACCENT).pack(side="left", padx=(pad // 2, 0))
        self.focus_btn = self.button(bottom, "Quiet 1 hour", self.toggle_focus, CARD_HI)
        self.focus_btn.pack(side="left", padx=(pad // 2, 0))

        root.bind("<Configure>", self.on_resize)
        root.bind("<Escape>", lambda e: self.toggle_fullscreen() if self.full else None)
        self.tick_clock()
        self.poll()

    def button(self, parent, text, command, color):
        fg = BG if color in (ACCENT, WARN) else TEXT
        return tk.Button(parent, text=text, command=command, bg=color, fg=fg, activebackground=color,
                         activeforeground=fg, font=self.f_bold, relief="flat", bd=0, padx=18, pady=10,
                         cursor="hand2", highlightthickness=0)

    def on_resize(self, event):
        if event.widget is self.root:
            width = int(event.width * 0.58) - 60
            for label in (self.question, self.idle):
                label.configure(wraplength=max(200, width))

    def tick_clock(self):
        self.clock.configure(text=time.strftime("%a %d %b   %H:%M"))
        self.root.after(5000, self.tick_clock)

    # ----- actions
    def post(self, path, body):
        def run():
            try:
                self.client.call(path, body)
            except Exception:
                self.root.after(0, lambda: self.status.configure(text="●  Not connected", fg=WARN))
        threading.Thread(target=run, daemon=True).start()

    def send(self, text):
        self.post("/input", {"text": text})
        self.status.configure(text=ACTIVITY["working"][0], fg=WARN)

    def send_entry(self):
        text = self.entry.get().strip()
        if text:
            self.entry.delete(0, "end")
            self.history.append(text)
            self.history_pos = len(self.history)
            self.echo(text)
            self.send(text)
        self.entry.focus_set()

    def recall(self, step):
        """Up and Down arrows bring back what you typed before."""
        if not self.history:
            return "break"
        self.history_pos = max(0, min(len(self.history), self.history_pos + step))
        self.entry.delete(0, "end")
        if self.history_pos < len(self.history):
            self.entry.insert(0, self.history[self.history_pos])
        return "break"

    def echo(self, text):
        """Show what you typed at once, before ActOS has answered."""
        self.local_echo.append(text)
        self.add_line({"who": "you", "text": text, "time": time.strftime("%H:%M")})
        self.chat.see("end")

    def add_line(self, m):
        """One message as a box sized to its text: yours on the right, ActOS's on the left."""
        mine = m["who"] == "you"
        width = max(200, int(self.chat.winfo_width() * 0.72) or 500)
        bubble = tk.Label(self.chat, text=m["text"], font=self.f_text, justify="left", wraplength=width,
                          bg=CARD_HI if mine else CARD, fg=TEXT if mine else ACCENT, padx=14, pady=8, bd=0)
        self.chat.configure(state="normal")
        start = self.chat.index("end-1c")
        self.chat.window_create("end", window=bubble, padx=6, pady=5)
        self.chat.insert("end", "\n")
        self.chat.tag_add("you" if mine else "actos", start, "end-1c")  # the side follows the line's tag
        self.chat.configure(state="disabled")

    def render_chat(self, conversation):
        self.chat.configure(state="normal")
        for child in self.chat.winfo_children():
            child.destroy()
        self.chat.delete("1.0", "end")
        self.chat.configure(state="disabled")
        for m in conversation:
            self.add_line(m)
        shown = [m["text"] for m in conversation if m["who"] == "you"]
        self.local_echo = [t for t in self.local_echo if t not in shown[-10:]]
        for t in self.local_echo:  # typed but not yet picked up by ActOS
            self.add_line({"who": "you", "text": t})
        self.chat.see("end")

    # ----- settings: the free cloud brain
    def open_settings(self, section="Cloud brain"):
        """One window, five sections: cloud brain, email, calendar, voice and microphone, report."""
        win = tk.Toplevel(self.root, bg=BG)
        win.title("ActOS Settings")
        win.transient(self.root)
        win.attributes("-topmost", True)
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w, h = min(1150, sw - 60), min(760, sh - 60)
        win.geometry(f"{w}x{h}+{(sw - w) // 2}+{max(0, (sh - h) // 3)}")
        nav = tk.Frame(win, bg=CARD, width=260)
        nav.pack(side="left", fill="y")
        body = tk.Frame(win, bg=BG, padx=28, pady=22)
        body.pack(side="left", fill="both", expand=True)
        sections = {"Cloud brain": self.section_cloud, "Email": self.section_email, "Calendar": self.section_calendar,
                    "Voice & microphone": self.section_voice, "Report a problem": self.section_report}
        tabs = {}

        def show(name):
            for child in body.winfo_children():
                child.destroy()
            for n, b in tabs.items():
                b.configure(bg=CARD_HI if n == name else CARD)
            sections[name](body)
        tk.Label(nav, text="Settings", fg=PURPLE, bg=CARD, font=self.f_big, anchor="w").pack(fill="x", padx=20, pady=(20, 12))
        for name in sections:
            b = tk.Button(nav, text=name, command=lambda n=name: show(n), bg=CARD, fg=TEXT, activebackground=CARD_HI,
                          activeforeground=TEXT, font=self.f_bold, relief="flat", bd=0, anchor="w", padx=20, pady=14,
                          highlightthickness=0, cursor="hand2")
            b.pack(fill="x")
            tabs[name] = b
        self.button(nav, "Close", win.destroy, CARD_HI).pack(side="bottom", fill="x", padx=14, pady=14)
        show(section)

    # ----- small building blocks for the sections
    def heading(self, parent, title, text):
        tk.Label(parent, text=title, fg=PURPLE, bg=BG, font=self.f_big, anchor="w").pack(fill="x")
        tk.Label(parent, text=text, fg=MUTED, bg=BG, font=self.f_small, justify="left", anchor="w",
                 wraplength=760).pack(fill="x", pady=(4, 14))

    def field(self, parent, label, secret=False, value=""):
        tk.Label(parent, text=label, fg=TEXT, bg=BG, font=self.f_bold, anchor="w").pack(fill="x", pady=(8, 2))
        e = tk.Entry(parent, font=self.f_text, bg=CARD, fg=TEXT, insertbackground=TEXT, relief="flat", width=46,
                     show="•" if secret else "", highlightthickness=1, highlightbackground=CARD_HI, highlightcolor=ACCENT)
        e.pack(anchor="w", ipady=6)
        if value:
            e.insert(0, value)
        return e

    def outcome(self, parent):
        label = tk.Label(parent, text="", fg=MUTED, bg=BG, font=self.f_text, justify="left", anchor="w", wraplength=760)
        label.pack(fill="x", pady=(14, 0))
        return label

    def call_in_background(self, path, body, label, timeout=90, done=None):
        label.configure(text="Working on it…", fg=MUTED)

        def run():
            try:
                r = self.client.call(path, body, timeout=timeout)
                ok, msg = r.get("ok", False), r.get("message", "")
            except Exception as ex:
                ok, msg = False, f"ActOS didn't answer ({type(ex).__name__}). Is it running?"
            self.root.after(0, lambda: label.configure(text=msg, fg=ACCENT if ok else WARN))
            if done:
                self.root.after(0, lambda: done(ok, msg))
        threading.Thread(target=run, daemon=True).start()

    def current_settings(self):
        try:
            return self.client.call("/settings")
        except Exception:
            return {}

    # ----- section: email
    def section_email(self, parent):
        cur = self.current_settings()
        self.heading(parent, "Email", "ActOS reads new emails and turns requests into tasks, and can save reply drafts. "
                     "It never sends, deletes or marks anything as read. Works with Gmail, GMX, web.de, iCloud, Yahoo, "
                     "T-Online, Posteo and most others; Outlook and Hotmail aren't supported yet.\n"
                     "Gmail needs an app password (myaccount.google.com/apppasswords). GMX and web.de: allow IMAP "
                     "in the web mail settings, then use your normal password.")
        status = "Connected: " + cur["email_address"] if cur.get("email_saved") else "Not connected"
        tk.Label(parent, text=status, fg=ACCENT if cur.get("email_saved") else MUTED, bg=BG, font=self.f_bold,
                 anchor="w").pack(fill="x")
        address = self.field(parent, "Email address", value=cur.get("email_address", ""))
        password = self.field(parent, "App password (leave empty to keep the saved one)", secret=True)
        host = self.field(parent, "Mail server (empty = find automatically)", value="")
        result = self.outcome(parent)
        row = tk.Frame(parent, bg=BG)
        row.pack(anchor="w", pady=(14, 0))
        self.button(row, "Connect and test", lambda: self.call_in_background(
            "/settings/email", {"address": address.get(), "password": password.get(), "host": host.get()}, result), ACCENT).pack(side="left")
        self.button(row, "Disconnect", lambda: self.call_in_background(
            "/settings/email", {"disconnect": True}, result), CARD_HI).pack(side="left", padx=8)
        self.google_help(parent, "Gmail in 3 steps: 1. tap the button and sign in to Google. 2. Name the app password "
                         "\"ActOS\" and tap Create. 3. Copy the 16 letters into the password field above. "
                         "(If Google says app passwords aren't available, first turn on 2-Step Verification.)",
                         "Open Google app passwords", "https://myaccount.google.com/apppasswords")

    # ----- section: calendar
    def section_calendar(self, parent):
        cur = self.current_settings()
        self.heading(parent, "Calendar", "ActOS reads your appointments (it never changes them), plans tasks around them "
                     "and reminds you before they start. Paste your calendar's private link, one per line:\n"
                     "Google: Calendar settings > your calendar > \"Secret address in iCal format\".\n"
                     "Outlook: Settings > Calendar > Shared calendars > Publish a calendar > ICS link.\n"
                     "Apple: share the calendar as a public calendar and copy the link.")
        tk.Label(parent, text="Calendar links", fg=TEXT, bg=BG, font=self.f_bold, anchor="w").pack(fill="x", pady=(4, 2))
        box = tk.Text(parent, height=5, width=70, font=self.f_small, bg=CARD, fg=TEXT, insertbackground=TEXT,
                      relief="flat", highlightthickness=1, highlightbackground=CARD_HI, highlightcolor=ACCENT, wrap="char")
        box.pack(anchor="w")
        box.insert("1.0", "\n".join(cur.get("calendar_urls", [])))
        result = self.outcome(parent)
        self.button(parent, "Connect and test", lambda: self.call_in_background(
            "/settings/calendar", {"urls": box.get("1.0", "end").split()}, result), ACCENT).pack(anchor="w", pady=(14, 0))
        self.google_help(parent, "Google Calendar in 3 steps: 1. tap the button. 2. On the left, click your calendar's "
                         "name, then scroll to \"Integrate calendar\". 3. Copy the \"Secret address in iCal format\" "
                         "into the box above.", "Open Google Calendar settings", "https://calendar.google.com/calendar/r/settings")

    def google_help(self, parent, steps, label, url):
        box = tk.Frame(parent, bg=CARD, padx=14, pady=12)
        box.pack(fill="x", pady=(20, 0))
        tk.Label(box, text=steps, fg=TEXT, bg=CARD, font=self.f_small, justify="left", anchor="w",
                 wraplength=720).pack(fill="x")
        self.button(box, label, lambda: (self.post("/open_url", {"url": url}), self.to_desktop()), CARD_HI).pack(anchor="w", pady=(8, 0))

    # ----- section: voice and microphone
    def section_voice(self, parent):
        cur = self.current_settings()
        self.heading(parent, "Voice & microphone", "How ActOS listens and speaks. Changes apply right away.")
        tk.Label(parent, text=f"Microphone in use: {cur.get('microphone', 'unknown')}", fg=TEXT, bg=BG,
                 font=self.f_bold, anchor="w").pack(fill="x")
        self.button(parent, "Search for microphones again", self.retry_mic, CARD_HI).pack(anchor="w", pady=(6, 14))
        tk.Label(parent, text="How easily the wake phrase is recognized (1 = only when said clearly, 10 = very easily, "
                 "may react by mistake)", fg=TEXT, bg=BG, font=self.f_bold, anchor="w", wraplength=760,
                 justify="left").pack(fill="x")
        threshold = float(cur.get("wake_threshold", 0.5))
        level = tk.IntVar(value=max(1, min(10, round(1 + (0.7 - threshold) / 0.5 * 9))))
        tk.Scale(parent, from_=1, to=10, orient="horizontal", variable=level, length=420, bg=BG, fg=TEXT,
                 troughcolor=CARD, highlightthickness=0, font=self.f_small, activebackground=ACCENT).pack(anchor="w")
        tk.Label(parent, text="Voice", fg=TEXT, bg=BG, font=self.f_bold, anchor="w").pack(fill="x", pady=(14, 2))
        voices = cur.get("voices", {"af_heart": "Heart (female, US)"})
        voice = tk.StringVar(value=voices.get(cur.get("voice"), list(voices.values())[0]))
        menu = tk.OptionMenu(parent, voice, *voices.values())
        menu.configure(bg=CARD, fg=TEXT, activebackground=CARD_HI, activeforeground=TEXT, font=self.f_text,
                       relief="flat", highlightthickness=0, bd=0)
        menu["menu"].configure(bg=CARD, fg=TEXT, font=self.f_text)
        menu.pack(anchor="w")
        tk.Label(parent, text="Answers", fg=TEXT, bg=BG, font=self.f_bold, anchor="w").pack(fill="x", pady=(14, 2))
        talk = tk.StringVar(value=cur.get("talk", "short"))
        row = tk.Frame(parent, bg=BG)
        row.pack(anchor="w")
        for label, value in (("Short (just the result)", "short"), ("Detailed (with explanations)", "normal")):
            tk.Radiobutton(row, text=label, variable=talk, value=value, bg=BG, fg=TEXT, selectcolor=CARD,
                           activebackground=BG, activeforeground=TEXT, font=self.f_text).pack(side="left", padx=(0, 16))
        result = self.outcome(parent)

        def save():
            code = next((k for k, v in voices.items() if v == voice.get()), None)
            self.call_in_background("/settings/voice", {"wake_threshold": round(0.7 - (level.get() - 1) / 9 * 0.5, 3),
                                                        "voice": code, "talk": talk.get()}, result)
        self.button(parent, "Save", save, ACCENT).pack(anchor="w", pady=(14, 0))

    # ----- section: report a problem
    def section_report(self, parent):
        self.heading(parent, "Report a problem", "Creates one file with everything needed to find a problem: microphone, "
                     "cloud brain, local brain, email, calendar, internet and recent errors. Passwords and keys are "
                     "left out. Attach the file in your chat with Claude.")
        result = self.outcome(parent)
        row = tk.Frame(parent, bg=BG)
        row.pack(anchor="w", pady=(10, 0))
        self.button(row, "Create report", lambda: self.call_in_background("/report", {}, result, timeout=180), ACCENT).pack(side="left")
        self.button(row, "Open Downloads", self.open_downloads, CARD_HI).pack(side="left", padx=8)

    def open_downloads(self):
        subprocess.Popen(["xdg-open", str(Path.home() / "Downloads")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.to_desktop()

    # ----- section: the cloud brain
    def section_cloud(self, win):
        tk.Label(win, text="Cloud brain", fg=PURPLE, bg=BG, font=self.f_big).pack(anchor="w")
        tk.Label(win, text="For big tasks and when the local brain gets stuck. All free; one key is enough.\n"
                           "Free providers may keep your requests, so the cloud is used only when needed.",
                 fg=MUTED, bg=BG, font=self.f_small, justify="left").pack(anchor="w", pady=(4, 12))
        mode = tk.StringVar(value="auto")
        row = tk.Frame(win, bg=BG)
        row.pack(anchor="w", pady=(0, 12))
        for label, value in (("Use when needed", "auto"), ("Ask me first", "ask"), ("Off", "off")):
            tk.Radiobutton(row, text=label, variable=mode, value=value, bg=BG, fg=TEXT, selectcolor=CARD,
                           activebackground=BG, activeforeground=TEXT, font=self.f_text).pack(side="left", padx=(0, 16))
        entries = {}
        first = tk.StringVar(value="gemini")
        for name, title in (("gemini", "Google Gemini key (free with a Google account)"),
                            ("groq", "Groq key (free, open models, most requests per day)"),
                            ("openrouter", "OpenRouter key (free backup, email sign-up only)"),
                            ("claude", "Claude key (paid per use, from the Claude Console; strongest for multi-step tasks)")):
            tk.Label(win, text=title, fg=TEXT, bg=BG, font=self.f_bold).pack(anchor="w", pady=(6, 2))
            line = tk.Frame(win, bg=BG)
            line.pack(fill="x")
            e = tk.Entry(line, font=self.f_text, bg=CARD, fg=TEXT, insertbackground=TEXT, relief="flat", width=46,
                         highlightthickness=1, highlightbackground=CARD_HI, highlightcolor=ACCENT)
            e.pack(side="left", ipady=6)
            entries[name] = e
            self.button(line, "Get a free key", lambda n=name: self.open_key_page(n), CARD_HI).pack(side="left", padx=8)
            tk.Radiobutton(line, text="use first", variable=first, value=name, bg=BG, fg=TEXT, selectcolor=CARD,
                           activebackground=BG, activeforeground=TEXT, font=self.f_small).pack(side="left", padx=4)
        result = tk.Label(win, text="", fg=MUTED, bg=BG, font=self.f_small, justify="left")
        result.pack(anchor="w", pady=(12, 0))
        pages = {}

        def load():
            try:
                cur = self.client.call("/cloud")
                mode.set(cur.get("mode", "auto"))
                first.set(cur.get("first") or "gemini")
                pages.update(cur.get("pages", {}))
                for name, masked in cur.get("keys", {}).items():
                    if name in entries:
                        entries[name].delete(0, "end")
                        entries[name].insert(0, masked)
            except Exception:
                result.configure(text="ActOS isn't running yet.")
        self.key_pages = pages

        def save_and_test():
            body = {"mode": mode.get(), "first": first.get()}
            for name, e in entries.items():
                value = e.get().strip()
                if value and "…" not in value:  # unchanged keys are shown shortened and not re-saved
                    body[f"{name}_key"] = value
            result.configure(text="Saving and testing…", fg=MUTED)

            def run():
                try:
                    self.client.call("/cloud", body)
                    text = self.client.call("/cloud_test", {}, timeout=90).get("result", "")
                except Exception as ex:
                    text = f"Couldn't save: {ex}"
                self.root.after(0, lambda: result.configure(text=text, fg=ACCENT if "works" in text else WARN))
            threading.Thread(target=run, daemon=True).start()

        self.button(win, "Save and test", save_and_test, ACCENT).pack(anchor="w", pady=(16, 0))
        load()

    def open_key_page(self, name):
        url = getattr(self, "key_pages", {}).get(name) or {"groq": "https://console.groq.com/keys",
                                                              "openrouter": "https://openrouter.ai/keys"}[name]
        self.post("/open_url", {"url": url})
        self.to_desktop()

    def toggle_focus(self):
        self.post("/focus", {"minutes": 0 if self.focus_active else 60})

    def toggle_fullscreen(self):
        self.full = not self.full
        self.root.attributes("-fullscreen", self.full)

    def to_desktop(self):
        self.root.attributes("-fullscreen", False)
        self.root.iconify()

    def bring_back(self):
        self.root.deiconify()
        if FULLSCREEN:
            self.root.geometry(f"{self.root.winfo_screenwidth()}x{self.root.winfo_screenheight()}+0+0")
            self.root.attributes("-fullscreen", True)
        self.root.lift()
        self.root.focus_force()

    def open_log(self):
        log = DATA / "actos.log"
        try:
            subprocess.Popen(["foot", "--title", "ActOS log", "tail", "-n", "300", "-f", str(log)])
        except FileNotFoundError:
            subprocess.Popen(["xdg-open", str(log)])
        self.to_desktop()

    # ----- updating
    def poll(self):
        def run():
            try:
                state = self.client.call("/state")
                self.root.after(0, lambda: self.render(state))
            except Exception:
                self.root.after(0, lambda: self.status.configure(text="●  Waiting for ActOS…", fg=MUTED))
            self.root.after(300, self.poll)
        threading.Thread(target=run, daemon=True).start()

    def retry_mic(self):
        self.post("/restart", {})
        self.status.configure(text="●  Restarting…", fg=MUTED)

    def render_mic(self, mic):
        ok = bool(mic.get("ok"))
        if ok != self.mic_ok:
            self.mic_ok = ok
            if ok:
                self.talk.configure(text="Talk", command=lambda: self.post("/listen", {}), bg=PURPLE, activebackground=PURPLE)
            else:
                self.talk.configure(text="Retry mic", command=self.retry_mic, bg=WARN, activebackground=WARN)
        self.mic_label.configure(text=("Mic: " + (mic.get("name") or "on")[:28]) if ok else "No microphone",
                                 fg=MUTED if ok else WARN)
        self.meter.delete("all")
        w, h = int(self.meter["width"]), int(self.meter["height"])
        self.meter.create_rectangle(0, h // 3, w, h - h // 3, fill=CARD, width=0)
        if ok:
            self.meter.create_rectangle(0, h // 3, int(w * min(1.0, mic.get("level", 0) * 1.5)), h - h // 3, fill=ACCENT, width=0)

    def render(self, state):
        self.render_mic(state.get("mic", {"ok": True}))
        if self.show_seq is not None and state.get("show_seq", 0) > self.show_seq:
            self.bring_back()
        self.show_seq = state.get("show_seq", 0)
        if state.get("focus_until"):
            self.status.configure(text=f"●  Quiet until {state['focus_until']}", fg=MUTED)
        else:
            label, color = ACTIVITY.get(state.get("activity", "ready"), ACTIVITY["ready"])
            if state.get("cloud") and state.get("activity") == "working":
                label = "●  Working (cloud)"
            self.status.configure(text=label, fg=color)
        self.focus_active = bool(state.get("focus_until"))
        self.focus_btn.configure(text="End quiet" if self.focus_active else "Quiet 1 hour")
        key = json.dumps({k: v for k, v in state.items() if k not in ("activity", "busy", "show_seq", "mic", "cloud", "reply")}, sort_keys=True)
        if key == self.state_key:
            return
        self.state_key = key
        pad = 12

        # question or idle hint
        if state.get("question"):
            self.idle.pack_forget()
            self.question.configure(text=state["question"])
            for w in self.buttons.winfo_children():
                w.destroy()
            options = CONFIRM if state.get("mode") == "confirm" else ANSWERS
            for i, (label, word, color) in enumerate(options):
                b = self.button(self.buttons, label, lambda w=word: self.send(w), color)
                b.grid(row=i // 3, column=i % 3, sticky="ew", padx=6, pady=6, ipady=6)
            for c in range(3):
                self.buttons.grid_columnconfigure(c, weight=1, uniform="answers")
            self.card.pack(fill="x", pady=(0, pad), before=self.reply)
        else:
            self.card.pack_forget()
            if state.get("conversation"):
                self.idle.pack_forget()
            else:
                self.idle.configure(text=f"Say “{state.get('wake_word', 'Hey ActOS')}”, tap Talk, press Windows + Enter, or type below.")
                self.idle.pack(fill="x", pady=(pad, pad), before=self.reply)
        if state.get("conversation_seq") != self.conv_seq:
            self.conv_seq = state.get("conversation_seq")
            self.render_chat(state.get("conversation", []))

        # today
        for w in self.today.winfo_children():
            w.destroy()
        if not state.get("today"):
            text = "Nothing in your calendar." if state.get("calendar") else "No calendar connected."
            tk.Label(self.today, text=text, fg=MUTED, bg=BG, font=self.f_text, anchor="w").pack(fill="x")
        for e in state.get("today", []):
            row = tk.Frame(self.today, bg=CARD_HI if e.get("now") else BG)
            row.pack(fill="x", pady=2)
            tk.Label(row, text=e["time"] or "all day", fg=ACCENT, bg=row["bg"], font=self.f_bold, width=7,
                     anchor="w").pack(side="left", padx=(6, 8))
            tk.Label(row, text=e["title"], fg=TEXT, bg=row["bg"], font=self.f_text, anchor="w").pack(side="left", fill="x")

        # tasks
        for w in self.tasks.winfo_children():
            w.destroy()
        if not state.get("tasks"):
            tk.Label(self.tasks, text="Nothing on your list.", fg=MUTED, bg=BG, font=self.f_text, anchor="w").pack(fill="x")
        who = {"actos": "ActOS can do it", "together": "ActOS prepares", "user": "needs you"}
        for task in [t for t in state.get("tasks", []) if t.get("section") != "later"][:12]:   # the window shows all
            details = [x for x in (("overdue" if task.get("overdue") else (f"due {task['due']}" if task["due"] else "")),
                                   f"{task['minutes']} min", who.get(task["who"], "")) if x]
            b = tk.Button(self.tasks, text=f"{task['title']}\n{'  ·  '.join(details)}",
                          command=lambda i=task["id"]: self.post("/offer", {"task_id": i}),
                          bg=CARD, fg=WARN if task.get("overdue") else TEXT, activebackground=CARD_HI,
                          activeforeground=TEXT, font=self.f_text, justify="left", anchor="w", relief="flat",
                          bd=0, padx=14, pady=10, cursor="hand2", highlightthickness=0)
            b.pack(fill="x", pady=4)


def already_running(client):
    """If the home screen is already open, bring it to the front instead of opening a second one."""
    lock = DATA / "panel.pid"
    try:
        pid = int(lock.read_text())
        os.kill(pid, 0)
        client.call("/show", {})
        return True
    except (OSError, ValueError):
        pass
    except Exception:
        return True  # it's running; ActOS itself may still be starting
    DATA.mkdir(parents=True, exist_ok=True)
    lock.write_text(str(os.getpid()))
    return False


def main():
    client = Client()
    if already_running(client):
        return
    root = tk.Tk(className="actos-panel")
    Home(root, client)
    root.mainloop()


if __name__ == "__main__":
    try:
        main()
    except tk.TclError as e:
        print(f"The ActOS screen needs a display: {e}", file=sys.stderr)
        sys.exit(1)
