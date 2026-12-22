"""6.5 (TASKS.md): the microphone is never switched off by the brain, and every start listens again."""
import threading

import pytest

from actos import tools as actos_tools
from actos.calendar_ics import Calendar
from actos.core import ActOS
from actos.mail import Mail
from actos.sources import DocumentWatcher
from actos.store import Store
from engine.tools import CTX, REGISTRY, run_tool

import actos_main


class Brain:
    lock = threading.RLock()

    def __init__(self):
        self.llm = None
        self.requests = []


@pytest.fixture
def app(tmp_path, monkeypatch):
    store = Store(tmp_path / "t.db")
    a = ActOS(store, Calendar(""), Mail(), DocumentWatcher(store, ""), Brain())
    a.deliver = lambda x: None
    monkeypatch.setattr(actos_tools, "APP", a)
    CTX.untrusted, CTX.run_records, CTX.rag, CTX.allowed_tools = "", [], None, None
    return a


# ---------------------------------------------------------------- 1A
def test_the_brain_cannot_switch_the_microphone_off(app):
    assert "stop_listening" not in REGISTRY
    run_tool("stop_listening", {}, [])            # a brain that still asks for it gets nothing
    assert app.listening is True


def session(app):
    asked = []
    s = actos_main.Session(app.brain, app, lambda text: asked.append(text) or "done")
    return s, asked


@pytest.mark.parametrize("words", ["stop listening", "Okay Nova, microphone off", "please turn the microphone off",
                                   "mic off"])
def test_the_words_themselves_still_switch_it_off(app, words):
    s, asked = session(app)
    reply = s.respond(words)
    assert app.listening is False and asked == [] and "Microphone off" in reply
    assert app.listening_history()[-1].endswith(f"Stopped listening: you said '{words}'")


@pytest.mark.parametrize("words", ["why did you stop listening?", "don't stop listening", "what's on my calendar",
                                   "turn on the microphone", "how do I turn the mic off on Zoom"])
def test_other_sentences_never_switch_it_off(app, words):
    s, asked = session(app)
    s.respond(words)
    assert app.listening is True and asked == [words]


def test_the_button_is_logged_and_the_last_five_are_kept(app):
    for i in range(4):
        app.set_listening(False)
        app.set_listening(True)
    history = app.listening_history()
    assert len(history) == 5 and history[-1].endswith("Listening on: button")
    assert any(h.endswith("Stopped listening: button") for h in history)


def test_a_restart_after_stop_listening_starts_listening(app, monkeypatch):
    app.set_listening(False)
    monkeypatch.setattr(app, "check_update", lambda *x, **k: None)
    monkeypatch.setattr(threading, "Thread", lambda *x, **k: type("T", (), {"start": lambda self: None})())
    app.start()
    assert app.listening is True
    assert app.listening_history()[-1].endswith("Listening on: start of ActOS")


def test_the_home_screen_shows_a_banner_when_the_microphone_is_off():
    from pathlib import Path
    html = (Path(actos_main.__file__).parent / "web" / "index.html").read_text()
    assert 'id="micoff"' in html and "Microphone off: tap to turn on" in html
    assert '$("micoff").onclick = () => api("/listening", {on: true})' in html


def test_the_report_lists_who_switched_listening(app):
    from actos import settings
    import inspect
    assert "Listening switched on or off (last 5)" in inspect.getsource(settings)


# ---------------------------------------------------------------- 1B: microphone levels
import subprocess
import time
from pathlib import Path

import numpy as np

from engine import audio, miclevels

ROOT = Path(__file__).resolve().parents[1]


class FakeAmixer:
    """amixer and arecord for a Realtek laptop chip on card 1."""

    def __init__(self, capture=63, boost=1):
        self.capture, self.boost, self.calls = capture, boost, []

    def __call__(self, cmd, **k):
        self.calls.append(cmd)
        out = ""
        if cmd[0] == "arecord":
            out = "**** List of CAPTURE Hardware Devices ****\ncard 1: PCH [HDA Intel PCH], device 0: ALC269VC Analog\n"
        elif cmd[:4] == ["amixer", "-c", "1", "scontrols"]:
            out = "Simple mixer control 'Master',0\nSimple mixer control 'Capture',0\nSimple mixer control 'Internal Mic Boost',0\n"
        elif cmd[:4] == ["amixer", "-c", "1", "sget"]:
            if cmd[4] == "Capture":
                out = f"  Limits: Capture 0 - 63\n  Front Left: Capture {self.capture} [x%] [on]\n"
            else:
                out = f"  Limits: 0 - 3\n  Front Left: {self.boost} [x%] [10.00dB]\n"
        elif cmd[:5] == ["amixer", "-q", "-c", "1", "sset"]:
            if cmd[5] == "Capture":
                self.capture = int(cmd[6])
            else:
                self.boost = int(cmd[6])
        elif cmd[:3] == ["amixer", "-c", "0"]:
            raise AssertionError("card 0 used, but arecord lists card 1")
        return subprocess.CompletedProcess(cmd, 0, out, "")


@pytest.fixture
def amixer(tmp_path, monkeypatch):
    fake = FakeAmixer()
    monkeypatch.setattr(miclevels.subprocess, "run", fake)
    monkeypatch.setattr(miclevels.shutil, "which", lambda n: "/usr/bin/" + n)
    monkeypatch.setattr(miclevels, "STATE", tmp_path / "mic-levels.json")
    monkeypatch.delenv("ACT_MIC_LEVELS", raising=False)
    monkeypatch.delenv("ACT_MIC_CAPTURE", raising=False)
    return fake


def test_levels_are_set_once_on_the_card_that_records(amixer):
    assert miclevels.apply_at_start() == "set"
    assert (amixer.capture, amixer.boost) == (38, 0)               # 60 % of 63, boost off
    assert miclevels.apply_at_start() == "kept"
    assert miclevels.read()["percent"] == 60


def test_levels_you_change_yourself_are_kept(amixer):
    miclevels.apply_at_start()
    amixer.capture, amixer.boost = 50, 2                            # changed in alsamixer
    assert miclevels.apply_at_start() == "yours"
    assert (amixer.capture, amixer.boost) == (50, 2)
    assert miclevels.apply_at_start() == "kept"


def test_louder_and_quieter_move_in_10_percent_steps(amixer):
    miclevels.apply_at_start()
    assert miclevels.step(+1) == (True, "Microphone level 70 %.")
    assert miclevels.step(-1) == (True, "Microphone level 60 %.")
    assert miclevels.step(-1) == (True, "Microphone level 51 %.")
    amixer.capture = 63
    assert miclevels.step(+1)[0] is False
    assert miclevels.apply_at_start() == "yours"                    # louder at the top is a change of yours too


def test_levels_are_left_alone_when_switched_off_or_on_windows(amixer, monkeypatch):
    monkeypatch.setenv("ACT_MIC_LEVELS", "off")
    assert miclevels.apply_at_start() == "skipped" and amixer.capture == 63
    monkeypatch.delenv("ACT_MIC_LEVELS")
    monkeypatch.setattr(miclevels.os, "name", "nt")
    assert miclevels.apply_at_start() == "skipped" and amixer.calls == []


def test_the_microphone_start_uses_the_hardware_levels_not_the_pipewire_volume(amixer, monkeypatch):
    monkeypatch.setattr(audio.subprocess, "run", amixer)
    monkeypatch.setattr(audio.shutil, "which", lambda n: "/usr/bin/" + n)
    monkeypatch.setattr(audio, "_hardware_mic_level", lambda: pytest.fail("the 5.6 way must not run as well"))
    audio._unmute_default_input()
    assert (amixer.capture, amixer.boost) == (38, 0)
    assert not any(c[:2] == ["wpctl", "set-volume"] for c in amixer.calls)


def test_the_installer_sets_the_levels_too():
    text = (ROOT / "install.sh").read_text()
    assert "miclevels.apply_at_start" in text and "command -v amixer" in text


class Feed:
    """Runs frames through Mic's feed without a real microphone."""

    def __init__(self, monkeypatch):
        m = audio.Mic.__new__(audio.Mic)
        m._lock, m._gen, m.q, m.recent = threading.Lock(), 0, audio.queue.Queue(), audio.collections.deque(maxlen=64)
        m.muted = threading.Event()
        self.mic, self.feed = m, m._feeder()

    def push(self, frame, n=1):
        for _ in range(n):
            self.feed(frame.astype(np.int16))


def tone(amplitude, n=audio.FRAME):
    return np.sin(np.arange(n) / 3) * amplitude


def test_the_meter_says_too_loud_when_speech_hits_full_scale(monkeypatch):
    f = Feed(monkeypatch)
    f.push(tone(200), 10)
    f.push(np.clip(tone(60000), -32768, 32767), 10)
    assert f.mic.loudness()["advice"] == "too_loud" and f.mic.loudness()["clip"] > 1


def test_the_meter_says_too_quiet_and_good(monkeypatch):
    f = Feed(monkeypatch)
    f.push(tone(40), 120)                                        # the room: the noise floor settles
    f.push(tone(700), 10)                                        # about -36 dBFS
    assert f.mic.loudness()["advice"] == "too_quiet"
    f.push(tone(6000), 10)                                       # about -18 dBFS
    assert f.mic.loudness()["advice"] == "ok"
    f.mic._speech_at = time.time() - 5                           # nobody speaking: no advice
    assert f.mic.loudness()["advice"] == ""


def test_the_room_check_at_start_measures_noise_peak_and_clipping(monkeypatch):
    class Mic:
        recent = audio.collections.deque()
    mic = Mic()
    monkeypatch.setattr(audio.time, "sleep", lambda s: [mic.recent.append((time.time() + 1, tone(300).astype(np.int16)))
                                                         for _ in range(30)])
    r = audio.room_check(mic)
    assert r["auto"] and r["clipped_percent"] == 0 and -45 < r["noise_dbfs"] < -38 and "Looks fine" in r["summary"]
    mic.recent.clear()
    monkeypatch.setattr(audio.time, "sleep", lambda s: None)
    assert "no sound" in audio.room_check(mic)["summary"]


def test_the_wake_listener_keeps_its_near_misses_for_the_report():
    import inspect
    src = inspect.getsource(audio.WakePhrase.wait)
    assert 'keep_recording(self.last_audio, joined, "wake phrase not matched", where="wake")' in src
    from actos import settings
    assert "Missed speech (last 20, newest last)" in inspect.getsource(settings)


def test_only_my_voice_can_be_switched_off_and_pauses_itself(app):
    from actos import settings
    from engine.config import CFG
    assert settings.voice_check_on(app) is True
    settings.set_voice(app, only_my_voice=False)
    assert CFG["only_my_voice"] is False and settings.voice_check_on(app) is False
    settings.set_voice(app, only_my_voice=True)
    assert settings.voice_check_on(app) is True
    from datetime import datetime, timedelta
    app.store.set_state("only_my_voice_off_until", (datetime.now() + timedelta(hours=5)).isoformat())
    assert settings.voice_check_on(app) is False and settings.only_my_voice_paused(app)
    app.store.set_state("only_my_voice_off_until", (datetime.now() - timedelta(hours=1)).isoformat())
    assert settings.voice_check_on(app) is True


def test_the_voice_check_logs_scores_and_pauses_after_four_turned_away_answers():
    import inspect
    src = inspect.getsource(actos_main.voice_mode)
    assert 'log("IGNORED", f"Not your voice (match {score:.2f}, needed {voiceid.threshold:.2f}): {where}")' in src
    assert "if n > 3:" in src and "only_my_voice_off_until" in src


# ---------------------------------------------------------------- 1C: yes and no
@pytest.mark.parametrize("text,kind", [("yes", "yes"), ("Okay Nova, go ahead", "yes"), ("haan", "yes"), ("no", "no"),
                                       ("no, don't", "no"), ("nahi", "no"), ("", "unclear"), ("the weather in Madrid", "unclear"),
                                       ("hmm", "unclear")])
def test_only_a_real_no_is_a_no(text, kind):
    assert actos_main.answer_kind(text) == kind


def test_a_question_without_an_answer_waits_on_the_list_instead_of_being_no(app):
    CTX.request_text = "install the studio"
    assert actos_main.wait_for_typed_answer(app, "Install Falcon Studio?", timeout=0.3) is False
    waiting = [t for t in app.store.all_open() if t["title"].startswith("Waiting for your answer:")]
    assert len(waiting) == 1 and waiting[0]["title"] == "Waiting for your answer: Install Falcon Studio?"
    assert waiting[0]["action"] == "install the studio" and waiting[0]["who"] == "actos"
    assert app.last_answer["answer"] == "no answer"
    assert any("haven't done it" in m["text"] for m in app.conversation)


def test_a_tap_answers_and_the_ledger_keeps_the_words_heard(app, tmp_path, monkeypatch):
    from engine import ledger
    monkeypatch.setattr(ledger, "LEDGER", ledger.Ledger(tmp_path / "ledger.jsonl"))
    asked = actos_main.recorded(lambda q: actos_main.wait_for_typed_answer(app, q, timeout=2))
    app.inputs.put(("text", "yes please"))
    assert asked("Delete 3 old files?") is True
    app.inputs.put(("text", "no"))
    assert asked("Delete 3 old files?") is False
    rows = [r for r in ledger.LEDGER.tail(10, kinds={"asked"})]
    assert [(r["answer"], r["heard"], r["by"]) for r in rows[-2:]] == [("yes", "yes please", "screen"), ("no", "no", "screen")]
    assert app.store.all_open() == []                    # a real no doesn't put a question on the list


def test_the_voice_question_tries_twice_then_waits_on_the_screen():
    import inspect
    src = inspect.getsource(actos_main.voice_mode)
    assert 'for attempt, prompt in enumerate((question, t("Yes or no?", "Ja oder nein?"))):' in src
    assert "value = wait_on_screen(app, ANSWER_WAIT)" in src and "return unanswered(app, question, heard)" in src
    assert src.index("app.confirm_text = question") < src.index("voice.say(prompt)")   # the buttons show while it speaks


# ---------------------------------------------------------------- 2: email checking you can see
from datetime import datetime, timedelta

from actos import core


def gate(act=True, sender="person", reason="person_waiting"):
    return {"sender": sender, "about_event": False, "must_act": act, "reason": reason, "evidence": ""}


class MailLLM:
    def __init__(self, answers):
        self.answers = answers

    def json(self, system, user, schema, num_predict=1200):
        subject = user.split("Subject: ")[1].split("\n")[0]
        a = self.answers.get(subject, gate(act=False, reason="none"))
        if a == "fail":
            raise RuntimeError("the brain gave no JSON")
        return a


class MailBrain:
    lock = threading.RLock()

    def __init__(self, answers):
        self.llm = MailLLM(answers)


class Box(Mail):
    def __init__(self, messages):
        super().__init__()
        self.messages, self.fetches, self.fail = messages, 0, None

    @property
    def enabled(self):
        return True

    def addresses(self):
        return ["me@example.com"]

    def fetch_recent(self, seen):
        self.fetches += 1
        if self.fail:
            raise self.fail
        return [m for m in self.messages if not seen(m["key"])]


def letter(subject, sender="Anna Weber <anna@example.com>", bulk=False):
    return {"key": subject, "bulk": bulk, "subject": subject, "from": sender, "to": "me", "date": "",
            "message_id": f"<{subject}>", "references": "", "body": "Please send the report.", "reply_to": ""}


@pytest.fixture
def mailapp(tmp_path, monkeypatch):
    said, notes = [], []

    def make(messages, answers):
        store = Store(tmp_path / "m.db")
        a = ActOS(store, Calendar(""), Box(messages), DocumentWatcher(store, ""), MailBrain(answers))
        a.deliver = lambda item: said.append(item["text"])
        a.activity = "ready"
        a.said, a.notes = said, notes
        monkeypatch.setattr(actos_tools, "APP", a)
        monkeypatch.setattr(a, "check_update", lambda *x, **k: None)
        monkeypatch.setattr(a, "check_disk", lambda now: None)
        monkeypatch.setattr(core, "notify_desktop", lambda title, body: notes.append(body))
        monkeypatch.setattr(core, "quiet_night", lambda now: False)
        from actos import sources
        monkeypatch.setattr(core, "gate_mail", sources.gate_mail)   # the real door (conftest opens it for older tests)
        monkeypatch.setattr(core, "extract_tasks", lambda llm, ctx, label, extra="": [{
            "title": "Send Anna the report", "deadline": None, "effort_min": 20, "importance": 4, "consequence": "",
            "category": "work", "kind": "general", "who": "user", "action": "send the report"}])
        CTX.untrusted, CTX.run_records, CTX.rag = "", [], None
        return a
    return make


def test_the_line_under_the_task_list_says_what_was_checked(mailapp):
    a = mailapp([letter("Report please"), letter("Weekly digest"), letter("Big sale", bulk=True)],
                {"Report please": gate()})
    assert a.mail_line() == "Email: not checked yet"
    a.collect_mail()
    assert a.mail_line().endswith("· 3 new · 1 task · 2 no action")
    checked = {m["subject"]: m for m in a.mail_checked()}
    assert checked["Big sale"]["why"] == "newsletter or advert" and checked["Report please"]["verdict"] == "task"
    assert checked["Weekly digest"]["from"] == "Anna Weber"
    a.collect_mail()
    assert a.mail_line().endswith("· nothing new")
    assert a.panel_state()["mail_line"] == a.mail_line()


def test_make_a_task_from_an_email_that_got_none(mailapp):
    a = mailapp([letter("Weekly digest")], {})
    a.collect_mail()
    assert a.store.all_open() == []
    ok, title = a.task_from_checked("Weekly digest")
    assert ok and title == "Look at the email from Anna Weber: Weekly digest"
    assert [t["title"] for t in a.store.all_open()] == [title]
    assert a.task_from_checked("gone")[0] is False


def test_a_busy_brain_means_another_try_in_one_minute(mailapp):
    a = mailapp([letter("Report please")], {"Report please": gate()})
    start = datetime(2026, 12, 18, 9, 0)
    a.brain.lock.acquire()
    try:
        threading.Thread(target=lambda: a.collect(start)).start()
        time.sleep(0.3)
    finally:
        a.brain.lock.release()
    assert a.mail.fetches == 1 and a.store.all_open() == []
    a.collect(start + timedelta(seconds=59))
    assert a.mail.fetches == 1
    a.collect(start + timedelta(minutes=1))
    assert a.mail.fetches == 2 and len(a.store.all_open()) == 1


def test_an_email_the_brain_couldnt_sort_is_tried_three_times_then_shown(mailapp):
    a = mailapp([letter("Strange one")], {"Strange one": "fail"})
    a.collect_mail()
    a.collect_mail()
    assert not a.store.seen("Strange one")                    # not final: tried again
    a.collect_mail()
    assert a.store.seen("Strange one")
    assert [m["verdict"] for m in a.mail_checked()] == ["unsorted"]
    assert "1 couldn't sort" in a.mail_line()


def test_a_new_email_task_is_said_once_and_shown_on_the_desktop(mailapp):
    a = mailapp([letter("Report please")], {"Report please": gate()})
    a.collect_mail()
    assert a.said == ["New from email: Send Anna the report."]
    assert a.notes == ["Send Anna the report (from Anna Weber)"]
    a.collect_mail()
    assert len(a.said) == 1


def test_no_spoken_email_news_while_you_talk_to_actos(mailapp):
    a = mailapp([letter("Report please")], {"Report please": gate()})
    a.busy = True
    a.collect_mail()
    assert a.said == [] and len(a.notes) == 1 and len(a.store.all_open()) == 1


def test_offline_email_waits_quietly_and_checks_when_the_connection_is_back(mailapp, monkeypatch):
    from engine import ui
    lines = []
    monkeypatch.setattr(core, "log", lambda kind, text: lines.append((kind, text)))
    a = mailapp([letter("Report please")], {"Report please": gate()})
    a.mail.fail = OSError("[Errno -3] Temporary failure in name resolution")
    a.network.state = "no_dns"
    for _ in range(4):
        a.collect_mail()
    assert lines.count(("MAIL", "Email: waiting for internet")) == 1 and not [l for l in lines if l[0] == "ERROR"]
    assert a.mail_line() == "Email: waiting for internet"
    a.mail.fail, a.network.state = None, "online"
    monkeypatch.setattr(core.ActOS, "two_brains_done", True, raising=False)
    a.store.set_state("two_brains_v33", "1")
    a.back_online(60)
    assert a.flags["mail"] is True
    a.collect(datetime.now())
    assert len(a.store.all_open()) == 1 and a.mail_line().startswith("Email checked")


def test_the_window_shows_the_line_and_the_checked_list():
    html = (ROOT / "app" / "web" / "index.html").read_text()
    assert 'id="mailline"' in html and 'api("/mail/checked")' in html and 'api("/mail/task", {key: b.dataset.mk})' in html
    assert "Couldn't sort, please look" in html


# ---------------------------------------------------------------- 3: clear several, keep your place
def test_clear_several_tasks_at_once_and_bring_them_all_back(app):
    ids = [app.store.add_task(t, source="voice", who="user")[0] for t in ("Call the bank", "Buy milk", "Book the dentist")]
    ok, msg, done = app.clear_tasks([ids[0], ids[2], 9999])
    assert ok and msg == "Cleared 2 tasks." and done == [ids[0], ids[2]]
    assert [t["title"] for t in app.store.all_open()] == ["Buy milk"]
    assert app.undo_clear() == (True, "Brought 2 tasks back.")
    assert len(app.store.all_open()) == 3


def test_the_clear_endpoint_takes_a_list_of_ids_and_is_token_protected(app, monkeypatch, tmp_path):
    import json
    import urllib.request
    from actos import panel_api, phone
    monkeypatch.setenv("ACT_PANEL_PORT", "0")
    monkeypatch.setattr(panel_api, "_CURRENT", {"app": panel_api.Starting(), "server": None})
    monkeypatch.setattr(panel_api, "TOKEN_FILE", tmp_path / "panel.token")
    monkeypatch.setattr(phone, "enabled", lambda: False)
    ids = [app.store.add_task(t, source="voice", who="user")[0] for t in ("Call the bank", "Buy milk")]
    server = panel_api.start(app)
    port, secret = server.server_address[1], panel_api.token()

    def post(path, body, token=True):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", **({"X-ActOS-Token": secret} if token else {})})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, {}
    assert post("/tasks/clear", {"ids": ids}, token=False)[0] == 403
    assert post("/tasks/clear", {"ids": "1,2"})[0] == 400
    status, r = post("/tasks/clear", {"ids": ids})
    assert status == 200 and r["ids"] == ids and app.store.all_open() == []
    assert post("/tasks/undo_clear", {})[1]["ok"] and len(app.store.all_open()) == 2
    server.shutdown()


def _window_state(n=30):
    tasks = [dict(id=i, title=f"Task number {i}", who="user", minutes=5, area="work" if i % 2 else "personal", score=1 - i / 100,
                  due="", overdue=False, section="urgent", group="", back="") for i in range(1, n + 1)]
    return {"listening": True, "network": "online", "workers": [], "theme": "dark", "theme_mode": "dark", "activity_log": [],
            "activity_seq": 0, "question": None, "mode": None, "detail": None, "reply": "", "tasks": tasks, "today": [],
            "busy": False, "activity": "ready", "show_seq": 0, "wake_word": "Okay Nova", "calendar": True,
            "mic": {"ok": True, "name": "Mic", "reason": "", "level": 0}, "cloud": False, "conversation": [], "conversation_seq": 0}


def test_in_the_window_ticked_tasks_clear_at_once_and_the_list_keeps_its_place(tmp_path):
    pytest.importorskip("playwright")
    import json
    from playwright.sync_api import sync_playwright
    html = (ROOT / "app" / "web" / "index.html").read_text()
    state, posts = _window_state(), []

    def handle(route):
        url, req = route.request.url, route.request
        if url.split("#")[0].rstrip("/") == "http://localhost:9911":
            return route.fulfill(body=html, content_type="text/html")
        if url.endswith("/state"):
            return route.fulfill(body=json.dumps(state), content_type="application/json")
        if req.method == "POST":
            posts.append((url.split(":9911")[1], json.loads(req.post_data or "{}")))
            return route.fulfill(body=json.dumps({"ok": True, "message": "Cleared 2 tasks.", "ids": [3, 5]}), content_type="application/json")
        return route.fulfill(body="{}", content_type="application/json")
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as e:
            pytest.skip(f"no browser here: {e}")
        pg = browser.new_page(viewport={"width": 1600, "height": 900})
        pg.route("**/*", handle)
        pg.goto("http://localhost:9911/#t=x")
        pg.evaluate("localStorage.setItem('actos-group', 'all')")
        pg.reload()
        pg.wait_for_selector("#tasks .item")
        assert pg.is_hidden('[data-del="urgent"]')     # 7.4: the button moved to the title's line
        pg.click('[data-sel="3"]')
        pg.click('[data-sel="5"]')
        assert pg.inner_text('[data-del="urgent"]') == "Delete 2"
        scroller = pg.evaluate_handle("""() => { let el = document.getElementById('tasks');
            while (el && el.scrollHeight <= el.clientHeight + 1) el = el.parentElement; return el; }""")
        pg.evaluate("el => { el.scrollTop = 300; }", scroller)
        top = pg.evaluate("el => el.scrollTop", scroller)
        assert top > 0
        state["tasks"] = state["tasks"][:]          # a refresh with a changed list (one task done elsewhere)
        state["tasks"].pop(0)
        pg.wait_for_timeout(1300)
        assert pg.evaluate("el => el.scrollTop", scroller) == top          # the list didn't jump
        assert pg.is_checked('[data-sel="3"]')                             # the ticks survive a refresh
        pg.click('[data-del="urgent"]')
        pg.wait_for_timeout(300)
        assert ("/tasks/clear", {"ids": [3, 5]}) in posts
        assert "Deleted 2 tasks." in pg.inner_text("#undobar")
        pg.click("#undobtn")
        pg.wait_for_timeout(200)
        assert posts[-1][0] == "/tasks/undo_clear"
        pg.click('[data-selall="urgent"]')
        assert pg.inner_text('[data-del="urgent"]') == "Delete all"
        browser.close()


def test_the_phone_page_can_select_and_clear_several():
    html = (ROOT / "app" / "web" / "phone.html").read_text()
    assert "data-select" in html and "data-pickall" in html and "Clear selected (${picked.size})" in html
    assert 'HOME.call("/tasks/clear", {ids})' in html and 'HOME.call("/tasks/undo_clear", {})' in html
    assert "const y = scrollY;" in html and "scrollTo(0, y);" in html


# ---------------------------------------------------------------- task 4: tool errors from the report
import requests as _requests

from actos import abilities
from engine import network
from engine.tools import coerce_args


def test_every_text_argument_takes_a_number_without_breaking():
    """15 Dec: create_worker and dismiss_task failed with "'int' object has no attribute 'strip'"."""
    checked = 0
    for name, t in REGISTRY.items():
        props = t["schema"]["properties"]
        texts = [k for k, v in props.items() if v.get("type") == "string"]
        if not texts:
            continue
        out = coerce_args(t["schema"], {k: 3 for k in texts})
        assert all(out[k] == "3" for k in texts), name
        checked += 1
    assert checked > 50


def test_numbers_flags_and_lists_become_what_the_schema_says():
    schema = {"properties": {"s": {"type": "string"}, "i": {"type": "integer"}, "n": {"type": "number"},
                             "b": {"type": "boolean"}, "l": {"type": "string"}}}
    out = coerce_args(schema, {"s": 2.0, "i": "7", "n": "1.5", "b": "yes", "l": ["a", "b"]})
    assert out == {"s": "2", "i": 7, "n": 1.5, "b": True, "l": "a, b"}
    assert coerce_args(schema, {"i": "seven"}) == {"i": "seven"}       # nothing invented


def test_the_two_tools_from_the_report_take_a_number(app, monkeypatch):
    app.store.add_task("Water the plants", who="me")
    out, failed = run_tool("dismiss_task", {"match": 1}, [])
    assert "has no attribute" not in out
    made = []
    monkeypatch.setattr(type(app.workers), "create", lambda self, goal: made.append(goal) or "made")
    out, failed = run_tool("create_worker", {"goal": 5}, [])
    assert not failed and made == ["5"]


def test_web_search_says_the_internet_is_down_and_tries_again_when_back(monkeypatch):
    calls, states = [], iter(["no_internet", "no_internet", "online"])
    monkeypatch.setattr(abilities, "NET_POLL", 0)

    def search(q, n):
        calls.append(q)
        if len(calls) == 1:
            raise _requests.exceptions.SSLError("self-signed certificate in certificate chain")
        return [("Result", "https://example.org", "found")]
    monkeypatch.setattr(abilities, "search_web", search)
    monkeypatch.setattr(network, "check", lambda: next(states))
    assert "example.org" in abilities.t_web_search("weather")
    assert len(calls) == 2                                               # one retry, once it was back


def test_web_search_gives_plain_words_when_the_internet_stays_down(monkeypatch):
    monkeypatch.setattr(abilities, "NET_POLL", 0)
    monkeypatch.setattr(abilities, "NET_WAIT", 0.0001)
    monkeypatch.setattr(network, "check", lambda: "no_dns")

    def search(q, n):
        raise _requests.exceptions.ConnectionError("Name or service not known")
    monkeypatch.setattr(abilities, "search_web", search)
    out = abilities.t_web_search("weather")
    assert out == abilities.NO_INTERNET and "certificate" not in out


def test_a_connection_error_while_online_is_still_reported(monkeypatch):
    monkeypatch.setattr(network, "check", lambda: "online")
    monkeypatch.setattr(abilities, "search_web", lambda q, n: (_ for _ in ()).throw(
        _requests.exceptions.ConnectionError("reset by peer")))
    out, failed = run_tool("web_search", {"query": "x"}, [])
    assert failed and "reset by peer" in out


def test_the_local_log_names_the_confidential_word_and_where(monkeypatch):
    from engine import ui
    from engine.tools import why_confidential
    lines = []
    monkeypatch.setattr(ui, "LISTENERS", ui.LISTENERS + [lambda kind, msg: lines.append(msg)])
    assert why_confidential("the conversation", "notes on the Falcon channel")
    assert any("“Falcon”" in l and "the conversation" in l for l in lines)
    assert not why_confidential("the request", "open the calendar")


def test_the_report_hides_the_confidential_words():
    from engine.tools import hide_confidential
    assert hide_confidential("CLOUD Confidential word “Falcon” matched") == \
        "CLOUD Confidential word “[confidential word]” matched"


# ---------------------------------------------------------------- 6.5: ask before sending or posting
from engine import askpolicy as P
from engine import tools as T


@pytest.mark.parametrize("tool,args", [
    ("browser_click", {"text": "Send"}), ("click", {"name": "Post"}), ("browser_click", {"text": " Publish "}),
    ("click", {"name": "Submit"}), ("browser_click", {"text": "Reply all"}), ("click", {"name": "Upload"}),
    ("browser_press", {"keys": "Control+Enter"}), ("press_keys", {"keys": "ctrl+enter"}),
    ("run_command", {"command": "echo hi | mail -s test someone@example.org"}),
    ("run_command", {"command": "curl -X POST https://api.example.org/messages -d text=hi"}),
    ("run_command", {"command": "curl -F file=@notes.pdf https://upload.example.org"}),
    ("run_command", {"command": "cd ~/site && git push origin main"}),
    ("run_command", {"command": "gh pr create --fill"}),
    ("run_command", {"command": "scp report.pdf server:/srv/"}),
    ("run_command", {"command": "twine upload dist/*"}),
])
def test_sending_and_posting_steps_are_recognised(tool, args):
    assert P.sending_step(tool, args)


@pytest.mark.parametrize("tool,args", [
    ("browser_click", {"text": "Sign in"}), ("click", {"name": "Sent items"}), ("browser_click", {"text": "Posts"}),
    ("click", {"name": "Send feedback about this page later"}), ("browser_press", {"keys": "Enter"}),
    ("run_command", {"command": "curl -s https://wttr.in/Delhi"}), ("run_command", {"command": "git status"}),
    ("run_command", {"command": "ls ~/Uploads"}), ("open_website", {"address_or_search": "https://mail.google.com"}),
])
def test_ordinary_steps_are_not_sending(tool, args):
    assert not P.sending_step(tool, args)


def test_a_send_button_is_asked_and_no_means_not_sent(monkeypatch):
    asked = []
    monkeypatch.setattr(CTX, "untrusted", "")
    monkeypatch.setattr(CTX, "confirm", lambda q: asked.append(q) or False)
    assert T.guard("browser_click", {"text": "Send"}) == "not approved: it would send or post something"
    assert "sends or posts something in your name" in asked[0] and "“Send”" in asked[0]
    asked.clear()
    assert T.guard("browser_click", {"text": "Sign in"}) is None and asked == []


def test_a_yes_lets_it_send(monkeypatch):
    monkeypatch.setattr(CTX, "untrusted", "")
    monkeypatch.setattr(CTX, "confirm", lambda q: True)
    assert T.guard("run_command", {"command": "git push"}) is None


def test_the_policy_asks_for_the_sending_question():
    assert P.needs_asking("browser_click", "This sends or posts something in your name: clicking “Send”. Should I do it?")
    assert not P.needs_asking("browser_click", "Click “Send feedback”?")   # only the sending question counts


def test_the_cloud_brain_and_the_guides_name_sending():
    root = Path(__file__).resolve().parents[1]
    assert "sending or posting something" in (root / "app/engine/cloud.py").read_text()
    assert "sending or" in (root / "CLAUDE.md").read_text()
