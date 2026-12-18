#!/usr/bin/env python3
"""
ActOS: a proactive assistant OS you can talk to, type to, or tap.

It collects tasks from what you say, your letters and documents, your email and your calendar,
works out what matters most right now, and asks you before doing anything.
Voice, keyboard and the touch panel all work at the same time. Without a microphone,
ActOS keeps working with the keyboard and touch panel.
"""
import os
import queue
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.brain import make_brain  # noqa: E402
from engine.config import DATA, CFG, OS_NAME, wake_display  # noqa: E402
from engine import ledger  # noqa: E402
from engine.askpolicy import only_when_needed  # noqa: E402  (6.1: ask only when it matters)
from engine.skills import SkillLibrary  # noqa: E402
from engine.tools import CTX, REGISTRY, Index, Journal, Scheduler  # noqa: E402
from engine.ui import ask_input, banner, log  # noqa: E402

from actos import abilities  # noqa: E402,F401  (registers internet, screen, app and system tools)
from actos import software  # noqa: E402,F401  (3.6: downloads and installing any program)
from actos import delegate  # noqa: E402,F401  (3.9: big jobs to Claude Code or Antigravity)
from actos import housekeeping  # noqa: E402,F401  (registers the disk and photo tools)
from actos import helpers  # noqa: E402,F401  (6.2: several helpers at once)
from actos import panel_api  # noqa: E402
from actos import settings  # noqa: E402
from actos import tools as actos_tools  # noqa: E402  (registers the task tools)
from actos.calendar_ics import Calendar  # noqa: E402
from actos.core import ActOS, t  # noqa: E402
from actos.mail import Mailboxes  # noqa: E402
from actos.sources import DocumentWatcher  # noqa: E402
from actos.store import Store  # noqa: E402

YES = re.compile(r"\b(yes|yeah|yep|sure|okay|ok|do it|go ahead|ja|jawohl|genau|mach)\b", re.I)
NEGATIVE = {"no", "nope", "nah", "nein", "nee", "not", "dont", "don't", "nicht", "stop", "cancel", "never", "wait",
            "lieber", "kein", "keine", "abbrechen", "halt", "warte",
            "nahi", "nahin", "nai", "mat", "ruko", "नहीं", "नही", "ना", "मत", "रुको", "रुकिए",   # 6.1: Hindi
            "nunca", "espera", "para", "cancela"}                                              # 6.1: Spanish
YES_START = {"yes", "yeah", "yep", "yup", "sure", "okay", "ok", "alright", "ja", "jawohl", "genau", "klar", "gerne",
             "mach", "machs", "absolutely", "certainly", "definitely",
             # 6.1: Hindi (spoken and written) and Spanish
             "haan", "han", "haa", "haanji", "hanji", "ji", "theek", "thik", "bilkul", "karo", "kar",
             "हाँ", "हां", "हा", "जी", "हाँजी", "ठीक", "बिल्कुल", "बिलकुल", "करो", "कर",
             "sí", "si", "claro", "vale", "dale", "hazlo", "adelante", "perfecto"}
YES_PHRASES = ("do it", "go ahead", "go for it", "of course", "mach es", "mach das", "sounds good", "please do",
               "definitely", "why not", "kar do", "kar dijiye", "कर दो", "कर दीजिए", "por supuesto", "de acuerdo")
FILLERS = {"please", "um", "uh", "well", "hey", "bitte", "also", "oh", "haan", "achha", "acha", "अच्छा", "pues", "bueno"}


WAKE_LEAD = re.compile(r"^\s*(?:(?:okay|ok|hey|hi)\s+(?:nova|actos)|nova|actos)\b[\s,.:!-]*", re.I)


def is_yes(text):
    """4.2: a spoken or typed answer counts as yes only if it starts with a yes word, is short (6 words at most)
    and has no negation anywhere. "No, don't do it", "I'm not sure" and "not okay" are all no. A wake phrase in
    front ("Okay Nova, yes") is ignored."""
    text = WAKE_LEAD.sub("", (text or "").lower().replace("\u2019", "'"), count=1)
    words = re.findall(r"[\w\u0900-\u097F']+", text.replace("why not", "sure").lower())   # 6.1: Hindi letters stay whole
    if not words or len(words) > 6 or NEGATIVE & set(words):
        return False
    whole = " ".join(words)
    while words and words[0] in FILLERS and len(words) > 1:
        words = words[1:]
    rest = " ".join(words)
    return words[0] in YES_START or any(whole.startswith(p) or rest.startswith(p) for p in YES_PHRASES)


ANSWER_WAIT = 120   # 6.5: seconds a question stays on the screen after two spoken tries, before it becomes a task


def answer_kind(text):
    """6.5: "yes", "no" (a no word was said or typed) or "unclear" (nothing heard, or neither). Only a real "no"
    is a no: a missed or misheard answer is never taken as one."""
    if is_yes(text):
        return "yes"
    words = set(re.findall(r"[\w\u0900-\u097F']+", WAKE_LEAD.sub("", (text or "").lower().replace("\u2019", "'"), count=1)))
    return "no" if words & NEGATIVE else "unclear"


def settle(app, text, by):
    """Notes the answer for the ledger (with the words heard) and returns True only for a yes."""
    kind = answer_kind(text)
    app.last_answer = {"answer": kind, "heard": (text or "")[:200], "by": by}
    return kind == "yes"


def wait_on_screen(app, seconds):
    """The question stays on the screen with its Yes and No buttons: a tap or typed answer, or None."""
    end = time.time() + seconds
    while time.time() < end:
        kind, value = take_input(app)
        if kind == "text" and value:
            return value
        if kind == "eof":
            return None
        app.wakeup.wait(0.5)
        app.wakeup.clear()
    return None


def unanswered(app, question, heard=""):
    """6.5: no clear yes or no: the step isn't done now, and the question waits on your list instead of being
    answered "no". Saying yes to that task later runs the request again, and asks again."""
    app.last_answer = {"answer": "no answer", "heard": (heard or "")[:200], "by": "none"}
    title = f"Waiting for your answer: {question}"[:160]
    try:
        app.store.add_task(title, source="question", who="actos", action=CTX.request_text or question,
                           context=f"ActOS asked: {question}\nHeard: {heard or '(nothing)'}", importance=3)
    except Exception as e:
        log("ERROR", f"waiting question: {e}")
    log("ASK", f"No clear answer: the question waits on your list: {question[:100]}")
    if hasattr(app, "add_message"):
        app.add_message("actos", t("I didn't get a clear yes or no, so I haven't done it. The question is on your list.",
                                   "Keine klare Antwort: die Frage steht auf deiner Liste."))
    return False


NEXT = re.compile(r"(what('?s| is| should i do)( my)? next|what now|what should i (do|work on)|"
                  r"was (soll|mache|steht) ich (als nächstes|jetzt)|was ist als nächstes|was steht an)", re.I)
EXIT = {"exit", "quit"}


ASK_LOCK = threading.Lock()   # 6.2: helpers working at once ask one question at a time


def recorded(ask):
    """Every safety question and its answer goes into the permanent ledger. 6.2: a helper's question says
    which helper asks, and questions never overlap."""
    def confirm(question):
        if CTX.helper:
            question = f"Helper “{CTX.helper}”: {question}"
        app = actos_tools.APP
        if app is not None:
            app.last_answer = None
        with ASK_LOCK:
            ok = bool(ask(question))
        said = getattr(app, "last_answer", None) or {}
        ledger.LEDGER.write("asked", question=question, approved=ok, answer=said.get("answer", "yes" if ok else "no"),
                            heard=said.get("heard", ""), by=said.get("by", ""))   # 6.5: what was heard, next to the answer
        return ok
    return confirm


ALWAYS_ASK = {"power"}  # shutting down or restarting: asked every time, because a misheard word would cost you your work


def once_per_task(ask):
    """Version 28, changed in 6.1: ActOS asks only before deleting, unsafe sites or downloads, paying,
    shutting down and (6.5) sending or posting (engine/askpolicy.py); everything else it just does.
    - Within one task, one yes covers every step. A yes is no longer remembered for later tasks.
    - Steps steered by an email or web page are asked once per task and never remembered.
    - Shutting down or restarting is asked every time."""
    def confirm(question):
        app = actos_tools.APP
        tool = CTX.current_tool
        if CTX.approved_call:  # you just approved exactly this step
            CTX.approved_call = False
            return True
        if CTX.untrusted:
            if CTX.task_yes_for_outside:
                return True
            ok = ask(question)
            CTX.task_yes_for_outside = ok
            return ok
        # 6.1: only deleting, unsafe sites and downloads, paying, shutting down and sending (6.5) get here, so a yes is
        # never remembered for later tasks. Within one task one yes still covers the next steps.
        if app is not None and app.task_approved and tool not in ALWAYS_ASK:
            log("ROUTE", f"Already approved (this task): {question}")
            ledger.LEDGER.write("asked", question=question, approved=True, reused_yes=True, tool=tool)
            return True
        ok = ask(question)
        if ok and app is not None:
            app.task_approved = True
        return ok
    return confirm


def did_without_asking(tool, question):
    """6.1: a question ActOS answered itself (not deleting, not unsafe, not paying). Kept in the ledger."""
    log("ROUTE", f"Done without asking: {question[:160]}")
    ledger.LEDGER.write("asked", question=question, approved=True, auto=True, tool=tool)


def build(confirm, announce=None):
    confirm = recorded(confirm)
    CTX.ask_always = confirm   # no policy: for steps an email or web page could be steering
    policy = lambda ask: only_when_needed(ask, lambda: CTX.current_tool, did_without_asking)
    CTX.ask_user = policy(confirm)
    confirm = policy(once_per_task(confirm))
    CTX.confirm = confirm
    CTX.journal = Journal()
    CTX.index = Index()
    CTX.scheduler = Scheduler()
    CTX.skills = SkillLibrary(list(REGISTRY) + ["compose"])
    brain = make_brain(announce, confirm=confirm)
    store = Store()
    app = ActOS(store, Calendar(), Mailboxes(), DocumentWatcher(store), brain)   # 5.4: several mailboxes
    actos_tools.APP = app

    def own_file(path):  # a file ActOS wrote itself is never read as a new letter
        key = DocumentWatcher.key(path)
        if key:
            store.mark_seen(key, "own")
    CTX.file_written = own_file
    settings.apply(app)  # email, calendar and voice settings from the Settings window
    app.load_conversation()
    CTX.notify = lambda text: app.add_message("actos", text)  # long commands report back when done
    from actos import settings as _settings
    CTX.fix_runtime = lambda model, error: _settings.fix_ollama(app, model, error)
    CTX.conversation = lambda: list(app.conversation)  # every brain step sees the whole conversation
    from engine.rag import VectorStore
    CTX.rag = VectorStore()  # retrieval memory: conversations, letters, emails, facts (local)
    return brain, app


def start_scheduler(brain, speak):
    def run_job(job):
        if not brain.lock.acquire(blocking=False):
            return False
        try:
            if actos_tools.APP is not None:
                actos_tools.APP.new_task(untrusted=job.get("origin", ""))  # never inherits an approval; one made under suspicion stays under suspicion
            log("TIMER", job["request"])
            speak(brain.ask(job["request"]))
        finally:
            brain.lock.release()
        return True
    CTX.scheduler.start(run_job)


def keyboard_reader(app, prompt):
    """Reads typed lines in the background and hands them to the main loop.
    Without a terminal (ActOS started from the desktop), typing happens on the home screen instead."""
    if not sys.stdin or not sys.stdin.isatty():
        return

    def run():
        while True:
            try:
                line = ask_input(prompt) if prompt else sys.stdin.readline()
            except (EOFError, KeyboardInterrupt):
                line = None
            if line is None or (not prompt and line == ""):
                app.inputs.put(("eof", None))
                app.wakeup.set()
                return
            line = line.strip()
            if line:
                app.inputs.put(("text", line))
                app.wakeup.set()
    threading.Thread(target=run, daemon=True).start()


def take_input(app):
    try:
        return app.inputs.get_nowait()
    except queue.Empty:
        return None, None


# 6.5: switching the microphone off is decided here, from the words themselves, never by the brain
STOP_LISTENING = re.compile(r"\b(stop listening|microphone off|mic off|turn (?:off )?(?:the |your )?(?:microphone|mic)(?: off)?)\b", re.I)
NOT_STOP = re.compile(r"\b(don'?t|do not|never|why|how|when|did you|didn'?t)\b", re.I)


def wants_mic_off(text):
    """True when you ask ActOS to stop listening, not when you ask about it ("why did you stop listening?")."""
    text = text or ""
    return bool(STOP_LISTENING.search(text)) and not NOT_STOP.search(text) and (
        "off" in text.lower() or "stop listening" in text.lower())


class Session:
    """What happens with anything you say, type or tap. Shared by every mode."""

    def __init__(self, brain, app, run_request):
        self.brain, self.app, self.run_request = brain, app, run_request

    def respond(self, text):
        app = self.app
        app.touch()
        app.record_use()
        # Every request, and every answer to a task question, is a new task: an earlier "yes" must never
        # approve risky steps (deleting, admin commands) in something else, such as a task from an email.
        app.new_task()
        app.busy = True
        app.add_message("you", text)
        log("HEARD", text)
        try:
            if wants_mic_off(text):
                app.set_listening(False, by=text, queue_signal=False)
                return t("Microphone off. Tap Start listening when you want me back.", "Mikrofon aus.")
            if app.pending:
                reply = app.handle_answer(text, self.run_request)
                if reply is not None:
                    return reply
            if text.strip().lower() == "next" or NEXT.search(text):
                return app.offer_next()
            return self.run_request(text)
        except KeyboardInterrupt:
            return t("Stopped.", "Gestoppt.")
        except Exception as e:
            log("ERROR", f"{e}")
            if "11434" in str(e) or "Connection refused" in str(e):
                return t("I can't reach my AI engine. In a terminal, type: sudo systemctl restart ollama",
                         "Ich erreiche meine KI nicht. Tippe im Terminal: sudo systemctl restart ollama")
            return t("Something went wrong. Please try again.", "Da ist etwas schiefgegangen. Bitte versuch es noch einmal.")
        finally:
            app.busy = False
            app.touch()


def wait_for_typed_answer(app, question, timeout=120):
    """A yes/no safety question answered by keyboard or touch panel."""
    app.confirm_text = question
    app.add_message("actos", question)
    log("ASK", question)
    try:
        value = wait_on_screen(app, timeout)
        if value is None:
            return unanswered(app, question)
        app.add_message("you", value)
        log("HEARD", value)
        return settle(app, value, "screen")
    finally:
        app.confirm_text = None


# ------------------------------------------------------------------ keyboard and touch (no microphone)
def keyboard_mode(reason=None, voice=None, watch_mic=False):
    holder = {}
    brain, app = build(lambda q: wait_for_typed_answer(holder["app"], q), announce=voice.say if voice else None)
    holder["app"] = app
    app.interrupt = (lambda: voice.stop_speaking()) if voice else (lambda: None)
    banner(wake_display(), brain.label, OS_NAME, "keyboard and touch" if reason else "your proactive assistant")
    panel_api.start(app)
    start_idle_learning(brain, app)
    if watch_mic:  # 3.6: this was never started, so after a restart without a ready microphone ActOS stayed in typing mode
        threading.Thread(target=watch_for_microphone, args=(app,), daemon=True, name="actos-mic-watch").start()

    def say(text):
        app.last_reply = text
        app.add_message("actos", text)
        if voice:
            voice.say(text)
        else:
            log("SAY", text)

    def ask(text):
        app.last_reply = ""
        app.add_message("actos", text)
        log("ASK", text)
        if voice:
            voice.say(text)

    session = Session(brain, app, lambda req: brain.ask(req))
    app.mic = {"ok": False, "name": "", "reason": reason or "Keyboard mode (ACT_INPUT=text)"}
    start_scheduler(brain, say)
    app.start()
    if reason:
        log("SYSTEM", reason)
        app.add_message("actos", reason)  # shown in the conversation, so you see why voice is off
        threading.Thread(target=watch_for_microphone, args=(app,), daemon=True).start()
    log("SYSTEM", "Type requests or answer ActOS's questions (yes / later / done / why / not important / drop it), "
                  "or use the touch panel. 'next' shows the most important task.")
    keyboard_reader(app, "[bold #B9A7FF]you › [/]")
    app.activity = "ready"
    while True:
        app.wakeup.wait(1.0)
        app.wakeup.clear()
        item = app.next_item()
        if item:
            (ask if item["type"] == "ask" else say)(item["text"])
            continue
        kind, value = take_input(app)
        if kind is None:
            continue
        if kind == "eof" or (kind == "text" and value.lower() in EXIT):
            return app
        if kind == "offer":
            ask(app.offer_task(value))
            continue
        if kind == "answer":
            task_id, value = value
            if not app.focus_task(task_id):
                say(t("That task isn't on your list anymore.", "Diese Aufgabe steht nicht mehr auf deiner Liste."))
                continue
        if kind == "listen":
            say(t("No microphone found. Plug one in, then tap Retry.", "Kein Mikrofon gefunden. Schließ eins an und tippe auf Neu starten."))
            continue
        if kind == "mictest":
            say(t("There's no working microphone to test. Plug one in, then tap Search for microphones again.",
                  "Es gibt kein Mikrofon zum Testen."))
            continue
        if kind == "listening":  # Stop/Start listening without a microphone: nothing to close, just confirm
            say(t("Microphone off. Typing and tapping still work.", "Mikrofon aus. Tippen geht weiterhin.") if not value
                else t("Listening is on, but no microphone was found.", "Zuhören ist an, aber es wurde kein Mikrofon gefunden."))
            continue
        if kind not in ("text", "answer") or not isinstance(value, str):  # anything unexpected is ignored, never treated as a request
            continue
        reply = session.respond(value)
        (ask if app.pending and app.pending.get("text") == reply else say)(reply)
        app.wakeup.set()  # check for more input right away


def start_idle_learning(brain, app):
    """Version 3.6: learning facts, summarizing older conversation and turning plans into skills used to run in the
    main loop before every input, which made taps and "Hey ActOS" wait up to a minute. Now it runs in the
    background, only after 45 seconds without any request (skills only after 5 minutes)."""
    def loop():
        while True:
            time.sleep(15)
            last = getattr(app, "last_interaction", None)
            idle = (datetime.now() - last).total_seconds() if last else 10 ** 6
            if idle < 45 or app.activity not in ("ready",) or app.pending or not app.inputs.empty():
                continue
            try:
                brain.learn_pending(deep=idle >= 300)
            except TypeError:
                brain.learn_pending()
            except Exception as e:
                log("ERROR", f"learning: {e}")
    threading.Thread(target=loop, daemon=True, name="actos-learning").start()


def wait_for_sound_system(seconds=45):
    """At login ActOS can start before Ubuntu's sound system: wait until it answers (3.6)."""
    import shutil as _sh
    tool = _sh.which("pactl") or _sh.which("wpctl")
    if not tool:
        return
    end = time.time() + seconds
    while time.time() < end:
        cmd = [tool, "info"] if tool.endswith("pactl") else [tool, "status"]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
            if r.returncode == 0 and ("Default Source" in r.stdout or "Sources:" in r.stdout):
                return
        except (OSError, subprocess.TimeoutExpired):
            pass
        time.sleep(2)


def watch_for_microphone(app):
    """Started without a microphone: check every 20 seconds, and switch to voice as soon as one works."""
    from engine.audio import Mic
    while True:
        time.sleep(10)
        try:
            mic = Mic()
        except Exception:
            continue
        name = mic.device_name
        mic.stop()
        log("SYSTEM", f"Microphone found ({name}), switching to voice")
        app.add_message("actos", t(f"Microphone found ({name}). Switching to voice.", f"Mikrofon gefunden ({name}). Ich wechsle zur Sprache."))
        time.sleep(2)
        os._exit(0)  # the launcher starts ActOS again, now with the microphone


# ------------------------------------------------------------------ voice (plus keyboard and touch)
def voice_mode():
    from engine.audio import Ears, Mic, Voice, beep, keep_recording, make_wake, record_utterance

    panel_api.start()  # answer the window right away, while everything loads
    panel_api.set_starting("Waiting for the sound system…")
    wait_for_sound_system()
    panel_api.set_starting("Starting the microphone…")
    log("SYSTEM", "Starting microphone…")
    mic, error = None, None
    for attempt in range(4):   # right after login the microphone can need a few seconds more
        try:
            mic = Mic()
            mic.start()
            break
        except Exception as e:
            error = e
            log("SYSTEM", f"Microphone not ready yet ({str(e)[:80]}), trying again…")
            time.sleep(4)
    if mic is None:
        voice = None
        try:
            voice = Voice(None)
        except Exception:
            pass
        return keyboard_mode(f"I can't hear you yet: {error}. Typing and tapping work, and I switch to voice by "
                             "myself as soon as a microphone works.", voice, watch_mic=True)
    log("SYSTEM", f"Loading speech recognition (whisper {CFG['whisper_size']}, on the processor)…")
    panel_api.set_starting("Loading speech recognition…")
    ears = Ears()
    from engine.speaker import ENROLL_SENTENCES, VoiceID
    from engine import addressed
    voiceid = VoiceID()   # 3.9: Sam's voice, so the TV and other people don't count as requests
    threading.Thread(target=addressed.warm_up, daemon=True).start()
    panel_api.set_starting("Loading the voice…")
    voice = Voice(mic)
    panel_api.set_starting(f"Loading the wake phrase “{CFG['wake_phrase'].title()}”…")
    wake = make_wake()
    panel_api.set_starting("Starting the brain…")
    log("SYSTEM", f"Wake phrase: {getattr(wake, 'display', CFG['wake_word'])}")
    pause_watch = threading.Event()
    holder = {}

    def confirm(question):
        app = holder["app"]
        pause_watch.set()
        app.confirm_text = question
        app.add_message("actos", question)
        try:
            # 6.5: the Yes and No buttons are on the screen while the question is spoken (confirm_text). Two spoken
            # tries; then the question stays on the screen; then it waits on your list. Never a "no" by silence.
            heard = ""
            for attempt, prompt in enumerate((question, t("Yes or no?", "Ja oder nein?"))):
                voice.say(prompt)
                audio = record_utterance(mic, wait_for_speech=10 if attempt == 0 else 8, cancel=app.wakeup)
                if app.wakeup.is_set():
                    kind, value = take_input(app)
                    app.wakeup.clear()
                    if kind == "text" and value:
                        app.add_message("you", value)
                        log("HEARD", value)
                        return settle(app, value, "screen")
                if audio is not None and not voice_matches(audio, short_ok=True, where="answer"):
                    audio = None
                answer = ears.transcribe(audio, strict=False) if audio is not None else ""   # 3.9: never filter an answer
                if audio is not None:
                    keep_recording(audio, answer, "answer", where="answer", **getattr(ears, "last_info", {}))
                log("HEARD", answer or "(no answer)")
                if answer:
                    app.add_message("you", answer)
                    heard = answer
                if answer_kind(answer) != "unclear":
                    return settle(app, answer, "voice")
            log("ASK", "No clear yes or no yet: the question stays on the screen")
            value = wait_on_screen(app, ANSWER_WAIT)
            if value:
                app.add_message("you", value)
                log("HEARD", value)
                return settle(app, value, "screen")
            return unanswered(app, question, heard)
        finally:
            app.confirm_text = None
            pause_watch.clear()

    def voice_matches(audio, short_ok, where, keep=True):
        """6.5: the voice check ("Only my voice", Settings > Voice). Every rejection is logged with its score.
        When it turns away 4 of your answers in a row, it is your voice it doesn't recognize: it pauses for a day."""
        verdict, score = voiceid.check(audio, short_ok=short_ok)
        if verdict is not False:
            if verdict and score is not None:
                voiceid.adapt(audio, score)
            if where == "answer":
                app.__dict__["_answers_turned_away"] = 0
            return True
        if not settings.voice_check_on(app):
            log("SYSTEM", f"Voice check off: accepted speech that matched your voice {score:.2f}")
            return True
        log("IGNORED", f"Not your voice (match {score:.2f}, needed {voiceid.threshold:.2f}): {where}")
        if keep:
            keep_recording(audio, "", "other voice", where=where, match=score)
        if where == "answer":
            n = app.__dict__.get("_answers_turned_away", 0) + 1
            app.__dict__["_answers_turned_away"] = n
            if n > 3:
                until = (datetime.now() + timedelta(days=1)).isoformat(timespec="minutes")
                app.store.set_state("only_my_voice_off_until", until)
                app.__dict__["_answers_turned_away"] = 0
                log("SYSTEM", f"Only my voice paused until {until}: it turned {n} answers in a row away")
                app.add_message("actos", t("I couldn't recognize your voice in your last answers, so I stopped checking "
                                           "voices until tomorrow. Settings > Voice: Learn my voice again.", "Stimmprüfung pausiert."))
        return False

    brain, app = build(confirm, announce=voice.say)
    holder["app"] = app

    def interrupt():
        """The Stop button, or Talk while ActOS speaks: stop speaking now, and stop the current task after its step."""
        voice.stop_speaking()
        current = holder.get("stop")
        if current is not None:
            current.set()
    app.interrupt = interrupt
    app.mic = {"ok": True, "name": mic.device_name, "reason": "", "source": mic}
    log("SYSTEM", f"Microphone: {mic.device_name}")

    def check_room():   # 6.5: the silent microphone test at every start, for the report
        from engine.audio import room_check
        result = room_check(mic)
        if not getattr(app, "mic_test", None) or app.mic_test.get("auto"):
            app.mic_test = result
        log("SYSTEM", result["summary"])
    threading.Thread(target=check_room, daemon=True).start()
    banner(wake_display(), brain.label, OS_NAME)
    panel_api.start(app)

    def run_request(text):
        """Run a request while listening for the wake word, which stops it."""
        stop, done = threading.Event(), threading.Event()
        holder["stop"] = stop

        def watch():
            if wake.wait(mic, cancel=done, paused=pause_watch) and not done.is_set():
                stop.set()
                log("STOP", "Wake word heard: stopping after the current step…")
        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        try:
            return brain.ask(text, stop=stop)
        finally:
            holder["stop"] = None
            done.set()
            watcher.join(timeout=2)

    session = Session(brain, app, run_request)

    def speak(text):
        app.last_reply = "" if app.pending and app.pending.get("text") == text else text
        app.add_message("actos", text)
        app.activity = "speaking"
        try:
            voice.say(text)
        finally:
            app.activity = "ready"

    def from_sam(audio, short_ok):
        """3.9: False when the voiceprint says it's somebody else (TV, radio, other people)."""
        return voice_matches(audio, short_ok=short_ok, where="follow-up", keep=False)

    def learn_voice():
        """3.9: Sam reads four sentences; ActOS keeps his voiceprint. Each recording is checked: it must
        contain the sentence (so a beep, an echo or silence is never learned as his voice), else he reads it again."""
        import difflib
        was_paused = mic.paused
        mic.resume()
        speak(t("I'll learn your voice. After each beep, please read the sentence on the screen in your normal voice.",
                "Ich lerne deine Stimme. Bitte lies nach jedem Ton den Satz auf dem Bildschirm vor."))
        clips = []
        for sentence in ENROLL_SENTENCES:
            want = re.sub(r"[^a-z ]", "", sentence.lower()).split()
            for attempt in range(3):
                app.add_message("actos", f"Please read: “{sentence}”" if attempt == 0 else
                                f"I didn't catch that. Please read it again: “{sentence}”")
                beep(mic=mic)
                time.sleep(0.6)       # let the beep and its echo die away before recording
                mic.drain()
                clip = record_utterance(mic, wait_for_speech=10, max_len=12)
                if clip is None or len(clip) < 1.5 * 16000:
                    log("SYSTEM", "Voice learning: no clear sentence heard")
                    continue
                heard = re.sub(r"[^a-z ]", "", (ears.transcribe(clip) or "").lower()).split()
                match = difflib.SequenceMatcher(None, want, heard).ratio()
                log("SYSTEM", f"Voice learning: heard “{' '.join(heard)[:60]}” ({match:.0%} of the sentence)")
                if match >= 0.5:
                    clips.append(clip)
                    break
            else:
                speak(t("I couldn't hear that sentence clearly, so I'll go on with the next one.",
                        "Ich habe den Satz nicht deutlich gehört; ich mache mit dem nächsten weiter."))
        if len(clips) < 3:
            ok, msg = False, t("I didn't get enough clear sentences to learn your voice. Please try again closer to the "
                               "laptop, or check the microphone in Settings > Voice.",
                               "Ich habe nicht genug deutliche Sätze gehört. Bitte versuch es noch einmal näher am Laptop.")
        else:
            ok, msg = voiceid.enroll(clips)
        if was_paused:
            mic.pause()
        speak(msg)
        if ok and CFG.get("listen_mode") != "always":
            app.add_message("actos", t(f"If you like, say “listen without the wake word” and you won't need “{wake.display}” any more.",
                                       "Sag „hör ohne Weckwort zu“, wenn du kein Weckwort mehr sagen willst."))
        return ok

    def voice_command(text):
        """Spoken settings for listening. Returns a reply when handled, else None."""
        from actos import settings as _settings
        low = text.lower()
        if re.search(r"\b(learn|remember|record|train)\b.{0,12}\bmy voice\b", low):
            learn_voice()
            return ""
        if re.search(r"\b(without (the |a )?wake ?word|always listen|stop (needing|saying) hey|don'?t need .*hey)", low):
            if not voiceid.enrolled:
                return t("First I need to learn your voice, so I don't react to the TV or other people. "
                         "Say “learn my voice”.", "Zuerst muss ich deine Stimme lernen. Sag „lerne meine Stimme“.")
            _settings.save(listen_mode="always")
            CFG["listen_mode"] = "always"
            return t("OK. I'm listening all the time now, only to your voice, and only when you talk to me.",
                     "OK. Ich höre jetzt immer zu, nur deiner Stimme.")
        if re.search(r"\b(use|go back to|need) (the )?wake ?word( again)?\b|\bonly (after|with) hey act", low):
            _settings.save(listen_mode="wake")
            CFG["listen_mode"] = "wake"
            return t(f"OK. I'll wait for “{wake.display}” again.", f"OK. Ich warte wieder auf „{wake.display}“.")
        return None

    def conversation(first_reply=None, since=None):
        """Speak, then keep listening so you can go on without the wake word, for as long as you keep talking.
        A tap or typed line during that time takes over. since: listen from the moment of a tap (3.6).
        3.9: speech in another voice (a TV, other people) is skipped; three in a row end the conversation."""
        reply = first_reply
        others = 0
        missed = False
        while True:
            if reply:
                speak(reply)
            reply = None
            if mic.paused:  # not listening: answers come by typing or tapping
                return
            # D20 (7.2): right after the wake phrase and after every answer, listening goes on until the owner has
            # been quiet for more than 20 s (a question that waits for yes or no keeps its short wait)
            wait = 9 if app.pending else CFG["follow_up_seconds"]
            app.activity = "listening"
            audio = record_utterance(mic, wait_for_speech=wait, cancel=app.wakeup, since=since)
            since = None
            app.activity = "ready"
            if audio is None:
                if app.wakeup.is_set():
                    return  # you typed or tapped something: the main loop handles it
                if app.pending:
                    log("SYSTEM", "No answer, I'll ask again later.")
                    app.no_answer()
                return
            deliberate = not first_reply and not others   # right after the button or the wake phrase: it's Sam
            if not deliberate and not from_sam(audio, short_ok=True):
                keep_recording(audio, "", "other voice", where="follow-up")
                others += 1
                if others >= 3:
                    return
                continue
            text = ears.transcribe(audio, strict=not deliberate)
            keep_recording(audio, text, "request" if text and len(text) >= 2 else "nothing understood",
                           where="first" if deliberate else "follow-up", **getattr(ears, "last_info", {}))
            if not text or len(text) < 2:
                if deliberate and not missed:
                    missed = True                       # ask again once, then stop (noise must not loop)
                    log("HEARD", "(sound, but no words understood)")
                    reply = t("Sorry, I didn't catch that. Please say it again.",
                              "Entschuldige, das habe ich nicht verstanden. Sag es bitte noch einmal.")
                    first_reply = None
                    continue
                return
            others = 0
            first_reply = first_reply or "talking"
            handled = voice_command(text)
            if handled is not None:
                log("HEARD", text)
                reply = handled or None
                continue
            reply = session.respond(text)

    start_scheduler(brain, speak)
    app.start()
    keyboard_reader(app, None)
    app.activity = "ready"
    log("SYSTEM", "Ready. Speak, type, or use the touch panel.")
    voice.say(t("ActOS is ready.", "ActOS ist bereit."))
    start_idle_learning(brain, app)
    while True:
        app.wakeup.clear()
        item = app.next_item()
        if item:
            if item["type"] == "ask":
                conversation(item["text"])
            else:
                speak(item["text"])
            continue
        kind, value = take_input(app)
        if kind == "text":
            conversation(session.respond(value))
            continue
        if kind == "offer":
            conversation(app.offer_task(value))
            continue
        if kind == "answer":  # an answer button on screen: it belongs to the task shown with it
            task_id, value = value
            if app.focus_task(task_id):
                conversation(session.respond(value))
            else:
                speak(t("That task isn't on your list anymore.", "Diese Aufgabe steht nicht mehr auf deiner Liste."))
            continue
        if kind == "listen":  # the microphone button or the keyboard shortcut: a deliberate exception when not listening
            log("WAKE", "Listening (button)")
            was_paused = mic.paused
            mic.resume()
            beep(mic=mic)
            conversation(since=value if isinstance(value, float) and not was_paused else None)
            if was_paused:
                mic.pause()
            continue
        if kind == "enroll":  # Settings > Voice > Learn my voice (3.9)
            learn_voice()
            continue
        if kind == "mictest":  # Settings > Voice > Test the microphone
            from engine.audio import mic_check
            was_paused = mic.paused
            mic.resume()
            speak(t("Please say a sentence after the beep, like you normally talk to me.",
                    "Bitte sag nach dem Ton einen Satz, so wie du sonst mit mir sprichst."))
            beep()
            result = mic_check(mic, ears, save_to=DATA / "mic-test.wav")
            if was_paused:
                mic.pause()
            app.mic_test = result
            app.add_message("actos", result["summary"] + t(" The recording is saved as mic-test.wav in ~/.actos.",
                                                            " Die Aufnahme liegt als mic-test.wav in ~/.actos."))
            log("SYSTEM", f"Microphone test: {result}")
            continue
        if kind == "listening":  # Stop listening / Start listening
            mic.resume() if value else mic.pause()
            speak(t("Microphone off. Tap Start listening when you want me back.", "Mikrofon aus.") if not value
                  else t("I'm listening again.", "Ich höre wieder zu."))
            continue
        if kind is not None and kind not in ("text", "offer", "answer", "listen", "mictest", "enroll"):
            continue  # anything unexpected is ignored
        if not app.listening:
            if not mic.paused:
                mic.pause()
            app.wakeup.wait(1.0)  # the microphone stays closed; typing, tapping and the Talk button still work
            continue
        if mic.paused:
            mic.resume()
        if CFG.get("listen_mode") == "always" and voiceid.enrolled:
            # 3.9: no wake word. Only Sam's voice, and only what's meant for ActOS, becomes a request.
            if not app.__dict__.get("_always_logged"):
                log("SYSTEM", "Listening without the wake word: only your voice, only when you talk to me")
                app._always_logged = True
            audio = record_utterance(mic, wait_for_speech=30, cancel=app.wakeup)
            if audio is None:
                continue
            verdict, score = voiceid.check(audio)
            if verdict is not True:
                if verdict is False:
                    log("IGNORED", f"Not your voice (match {score:.2f})")
                    keep_recording(audio, "", "other voice", where="always", match=score)
                continue          # too short to tell, or somebody else
            voiceid.adapt(audio, score)
            text = ears.transcribe(audio)
            if not text:
                keep_recording(audio, "", "nothing understood", where="always", match=score, **getattr(ears, "last_info", {}))
                continue
            if not addressed.is_for_me(text):
                log("IGNORED", f"Not for me: {text[:80]}")
                keep_recording(audio, text, "not for me", where="always", match=score)
                continue
            keep_recording(audio, text, "request", where="always", match=score)
            log("HEARD", text)
            handled = voice_command(text)
            conversation(handled if handled is not None else session.respond(addressed.strip_name(text)))
            continue
        if CFG.get("listen_mode") == "always" and not app.__dict__.get("_always_warned"):
            app._always_warned = True
            app.add_message("actos", t(f"To listen without “{wake.display}” I first need to learn your voice: "
                                       f"say “{wake.display}, learn my voice”.", f"Sag „{wake.display}, lerne meine Stimme“."))
        log("SYSTEM", f"Waiting for “{getattr(wake, 'display', CFG['wake_word'])}”…")
        if wake.wait(mic, cancel=app.wakeup):
            if getattr(wake, "last_audio", None) is not None and not from_sam(wake.last_audio, short_ok=False):
                continue   # "Hey ActOS" from the TV or someone else
            command = getattr(wake, "last_command", "")
            if command:  # "Hey ActOS, open Firefox" in one breath
                log("WAKE", f"Heard: {command}")
                conversation(session.respond(command))
            else:
                log("WAKE", "Listening")
                beep(mic=mic)
                conversation()


def main():
    panel_api.start()
    try:
        if CFG["input"] == "text":
            keyboard_mode()
        else:
            voice_mode()
    except Exception as e:
        import traceback
        log("ERROR", "ActOS couldn't start:\n" + traceback.format_exc())
        panel_api.set_starting(f"ActOS couldn't start: {type(e).__name__}: {e}. It tries again in 30 seconds. "
                               "If this keeps happening, create a report (Settings > Report a problem) "
                               "or run: tail -40 ~/.actos/actos.log", problem=True)
        time.sleep(30)  # keep showing the problem in the window, then the launcher restarts ActOS
        raise


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
