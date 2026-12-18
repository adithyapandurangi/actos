"""Version 3.9: big jobs go to Claude Code, and to Antigravity when Claude is at its limit.

Fake `claude` and `agy` programs on PATH play each case, so no real agent or usage is involved.
"""
import json
import threading
import time

import pytest

from actos import delegate
from engine.tools import CTX, GUARDED, READS_OUTSIDE, REGISTRY

CLAUDE_OK = '#!/bin/bash\necho "$@" > "$LOG_DIR/claude.args"\npwd > "$LOG_DIR/claude.cwd"\n' \
            'echo \'{"type":"result","is_error":false,"result":"Tidied 4 scripts and added a README."}\'\n'
CLAUDE_LIMIT = '#!/bin/bash\necho "$@" > "$LOG_DIR/claude.args"\n' \
               'echo \'{"type":"result","is_error":true,"result":"Claude AI usage limit reached|1764633600"}\'\nexit 1\n'
CLAUDE_LOGIN = '#!/bin/bash\necho "Invalid API key · Please run /login"\nexit 1\n'
CLAUDE_FAIL = '#!/bin/bash\necho \'{"type":"result","is_error":true,"result":"The folder has no Python files."}\'\nexit 1\n'
CLAUDE_SLOW = '#!/bin/bash\n/bin/sleep 30\n'
AGY_OK = '#!/bin/bash\necho "$@" > "$LOG_DIR/agy.args"\necho \'{"response":"Antigravity tidied the scripts."}\'\n'


@pytest.fixture
def fakes(tmp_path, monkeypatch):
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    monkeypatch.setenv("PATH", str(bin_))
    monkeypatch.setenv("LOG_DIR", str(tmp_path))
    monkeypatch.setattr(delegate, "EXTRA_PATHS", [])
    asked = []
    monkeypatch.setattr(delegate, "confirm", lambda q: asked.append(q) or True)
    CTX.stop = None
    work = tmp_path / "scripts"
    work.mkdir()

    def put(name, text):
        f = bin_ / name
        f.write_text(text)
        f.chmod(0o755)
    return {"put": put, "dir": tmp_path, "work": work, "asked": asked}


def run(fakes, task="Tidy up the scripts in this folder"):
    return delegate.t_delegate_coding_agent(task, str(fakes["work"]))


def test_the_tool_is_registered_and_guarded():
    assert "delegate_coding_agent" in REGISTRY
    assert "delegate_coding_agent" in GUARDED and "delegate_coding_agent" in READS_OUTSIDE


def test_claude_code_does_the_job_in_the_folder(fakes):
    fakes["put"]("claude", CLAUDE_OK)
    out = run(fakes)
    assert out.startswith("Claude Code finished.") and "Tidied 4 scripts" in out
    assert (fakes["dir"] / "claude.cwd").read_text().strip() == str(fakes["work"])
    args = (fakes["dir"] / "claude.args").read_text()
    assert "-p" in args and "never pay" in args.lower() and "acceptEdits" in args
    assert len(fakes["asked"]) == 1 and "Claude Code" in fakes["asked"][0]


def test_antigravity_takes_over_at_claude_s_limit(fakes):
    fakes["put"]("claude", CLAUDE_LIMIT)
    fakes["put"]("agy", AGY_OK)
    out = run(fakes)
    assert "Claude Code is at its usage limit, so Antigravity did it" in out
    assert "Antigravity tidied the scripts" in out
    assert "never pay" in (fakes["dir"] / "agy.args").read_text().lower()


def test_antigravity_when_claude_is_not_signed_in(fakes):
    fakes["put"]("claude", CLAUDE_LOGIN)
    fakes["put"]("agy", AGY_OK)
    assert "not signed in, so Antigravity did it" in run(fakes)


def test_antigravity_alone_when_claude_is_missing(fakes):
    fakes["put"]("agy", AGY_OK)
    out = run(fakes)
    assert out.startswith("Antigravity finished.") and "Antigravity" in fakes["asked"][0]


def test_a_real_failure_is_reported_not_retried(fakes):
    fakes["put"]("claude", CLAUDE_FAIL)
    fakes["put"]("agy", AGY_OK)
    out = run(fakes)
    assert "couldn't do it" in out and "no Python files" in out and not (fakes["dir"] / "agy.args").exists()


def test_both_at_their_limit(fakes):
    fakes["put"]("claude", CLAUDE_LIMIT)
    fakes["put"]("agy", '#!/bin/bash\necho "RESOURCE_EXHAUSTED: quota exceeded"\nexit 1\n')
    out = run(fakes)
    assert out.startswith("Not done:") and "Claude Code is at its usage limit" in out and "Antigravity" in out


def test_nothing_runs_without_approval(fakes, monkeypatch):
    fakes["put"]("claude", CLAUDE_OK)
    monkeypatch.setattr(delegate, "confirm", lambda q: False)
    assert "did not approve" in run(fakes) and not (fakes["dir"] / "claude.args").exists()


def test_stop_ends_a_running_job(fakes):
    fakes["put"]("claude", CLAUDE_SLOW)
    CTX.stop = threading.Event()
    threading.Timer(0.5, CTX.stop.set).start()
    t0 = time.time()
    try:
        out = run(fakes)
    finally:
        CTX.stop = None
    assert out.startswith("Stopped.") and time.time() - t0 < 10


@pytest.mark.parametrize("task,folder", [
    ("Send the Falcon panel design to a CFD service and compare the channel depth", None),
    ("Summarize these results", "~/.falcon-studio/runs/R0002"),
])
def test_falcon_design_data_never_leaves_the_laptop(fakes, task, folder, monkeypatch, tmp_path):
    fakes["put"]("claude", CLAUDE_OK)
    where = fakes["work"]
    if folder:
        where = tmp_path / ".falcon-studio" / "runs"
        where.mkdir(parents=True)
    out = delegate.t_delegate_coding_agent(task, str(where))
    assert "stay on this laptop" in out and not fakes["asked"]


def test_code_work_on_the_studio_page_without_design_details_is_allowed(fakes):   # 4.2: renamed, the test folder's name had the word in it
    fakes["put"]("claude", CLAUDE_OK)
    assert run(fakes, "Fix the typo on the Falcon Studio setup page").startswith("Claude Code finished.")


def test_a_missing_folder_or_no_agent(fakes):
    assert "doesn't exist" in delegate.t_delegate_coding_agent("x", "/no/such/folder")
    assert "neither Claude Code nor Antigravity is installed" in run(fakes)


def test_answer_reads_json_and_plain_text():
    assert delegate._answer('{"result": "done", "is_error": false}') == ("done", False)
    assert delegate._answer('progress...\n{"response": "ok"}') == ("ok", False)
    assert delegate._answer("plain words") == ("plain words", False)


def test_an_agent_waiting_for_a_sign_in_code_is_not_waited_for(fakes):
    fakes["put"]("claude", CLAUDE_LIMIT)
    fakes["put"]("agy", '#!/bin/bash\necho "Or, paste the authorization code here and press Enter:"\n/bin/sleep 60\n')
    t0 = time.time()
    out = run(fakes)
    assert time.time() - t0 < 10
    assert out.startswith("Not done:") and "Antigravity is not signed in (run agy once" in out


# ------------------------------------------------------------------ speech recognition (3.9)
from types import SimpleNamespace  # noqa: E402

from engine import audio  # noqa: E402


@pytest.mark.parametrize("text", ["You", " you.", "Thank you.", "Thanks for watching!", "...", ""])
def test_what_whisper_invents_on_silence_is_dropped(text):
    assert audio.clean_transcript(text) == ""


@pytest.mark.parametrize("text", ["yes", "Thank you, now open Falcon Studio", "you can stop now", "do it"])
def test_real_words_are_kept(text):
    assert audio.clean_transcript(text) == text.strip()


def test_the_vocabulary_hint_repeated_back_is_dropped():
    p = audio.vocabulary_prompt()
    assert audio.clean_transcript("Words that may come up: ActOS, Falcon Studio, Inkling.", p) == ""


def test_the_vocabulary_names_the_tricky_words_and_takes_your_own(monkeypatch):
    monkeypatch.setenv("ACT_STT_WORDS", "Alex, HomeWiFi")
    p = audio.vocabulary_prompt()
    for w in ("ActOS", "Falcon Studio", "Antigravity", "Claude Code", "Nova", "Alex", "HomeWiFi"):
        assert w in p
    monkeypatch.delenv("ACT_STT_SENTENCE")       # 5.6: without your own sentence, the general one plus your words
    p = audio.vocabulary_prompt()
    assert "ActOS" in p and "Claude Code" in p and "Alex" in p and "Falcon" not in p


def test_unsure_stretches_are_dropped():
    assert audio.keep_segment(SimpleNamespace(no_speech_prob=0.05, avg_logprob=-0.3))
    assert not audio.keep_segment(SimpleNamespace(no_speech_prob=0.9, avg_logprob=-1.1))    # almost surely no speech
    assert audio.keep_segment(SimpleNamespace(no_speech_prob=0.1, avg_logprob=-2.0))    # unclear words: the voice check decides
    assert audio.keep_segment(SimpleNamespace(no_speech_prob=0.7, avg_logprob=-0.4))        # quiet but clear


def test_a_missing_better_model_falls_back_to_small(monkeypatch):
    import faster_whisper
    made = []

    class Fake:
        def __init__(self, name, **kw):
            if name != "small":
                raise RuntimeError("model not found locally")
            made.append(name)
    monkeypatch.setattr(faster_whisper, "WhisperModel", Fake)
    monkeypatch.setitem(audio.CFG, "whisper_size", "large-v3-turbo")
    ears = audio.Ears()
    assert ears.size == "small" and made == ["small"]


# ------------------------------------------------------------------ one ActOS at a time
def test_run_sh_starts_only_one_actos(tmp_path):
    import subprocess
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "app" / "run.sh").read_text()
    assert "flock -n 9" in src
    fake = tmp_path / "run.sh"
    fake.write_text(src.replace("/opt/actos/venv/bin/python /opt/actos/actos_main.py", "/bin/sleep 5")
                       .replace("while true; do", "for once in 1; do").replace("sleep 3", "true"))
    env = {"XDG_RUNTIME_DIR": str(tmp_path), "PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "ACT_DATA": str(tmp_path)}
    first = subprocess.Popen(["bash", str(fake)], env=env)
    import time
    time.sleep(0.5)
    second = subprocess.run(["bash", str(fake)], env=env, capture_output=True, text=True, timeout=10)
    first.kill()
    assert second.returncode == 0 and "already running" in second.stdout


def test_the_update_restart_stops_the_old_loop_first():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "app" / "actos" / "core.py").read_text()
    i, j = src.index("pkill -f /opt/actos/run.sh"), src.index("pkill -f /opt/actos/actos_main.py")
    assert i < j


# ------------------------------------------------------------------ Sam's voice (3.9)
import numpy as np  # noqa: E402

from engine import addressed, speaker  # noqa: E402


class FakeVoices(speaker.VoiceID):
    """Audio is tagged by its first sample: 1000 = Sam, 2000 = the TV. Each 'voice' has its own direction."""
    DIRS = {1000: np.array([1.0, 0.1, 0.0]), 2000: np.array([0.1, 1.0, 0.2])}

    def _extract(self):
        self.available = True
        return object()

    def embed(self, audio):
        v = self.DIRS[int(audio[0])] + np.random.default_rng(int(len(audio))).normal(0, 0.03, 3)
        return v / np.linalg.norm(v)


def clip(who, seconds=2.0):
    x = np.zeros(int(16000 * seconds), dtype=np.int16)
    x[0] = who
    return x


@pytest.fixture
def voices(tmp_path):
    return FakeVoices(model=tmp_path / "m.onnx", path=tmp_path / "voiceprint.json")


def test_without_a_voiceprint_every_voice_counts_as_before(voices):
    assert not voices.enrolled and voices.check(clip(2000)) == (None, None)


def test_learning_and_recognizing_the_voice(voices, tmp_path):
    ok, msg = voices.enroll([clip(1000, 2.0 + i / 10) for i in range(4)])
    assert ok and "learned your voice" in msg
    assert (tmp_path / "voiceprint.json").stat().st_mode & 0o777 == 0o600
    assert voices.check(clip(1000, 3.1))[0] is True
    verdict, score = voices.check(clip(2000, 3.1))
    assert verdict is False and score < 0.6
    again = FakeVoices(model=tmp_path / "m.onnx", path=tmp_path / "voiceprint.json")   # after a restart
    assert again.enrolled and again.check(clip(1000, 2.7))[0] is True


def test_short_answers_only_count_inside_a_conversation(voices):
    voices.enroll([clip(1000, 2.0 + i / 10) for i in range(4)])
    assert voices.check(clip(2000, 0.5)) == (None, None)               # too short to tell: not a request on its own
    assert voices.check(clip(2000, 0.5), short_ok=True) == (True, None)  # "yes" right after Sam spoke


def test_too_little_speech_to_learn(voices):
    ok, msg = voices.enroll([clip(1000, 0.4), None, clip(1000, 2.0)])
    assert not ok and "try again" in msg and not voices.enrolled


def test_forgetting_the_voice(voices, tmp_path):
    voices.enroll([clip(1000, 2.0 + i / 10) for i in range(4)])
    voices.forget()
    assert not voices.enrolled and not (tmp_path / "voiceprint.json").exists()


@pytest.mark.parametrize("text,want", [
    ("Hey ActOS, what's on my calendar", "yes"), ("open firefox", "yes"), ("please install the update", "yes"),
    ("learn my voice", "yes"), ("remind me to call the landlord", "yes"),
    ("Mom, I'm going to go to the toilet", "no"), ("ok", "no"),
    ("I think the movie was too long", None), ("Doot, doot, doot", None),
])
def test_quick_rules_for_what_is_meant_for_actos(text, want):
    assert addressed.rules(text) == want


def test_the_brain_decides_the_unclear_cases_and_silence_wins_without_it():
    assert addressed.is_for_me("could you look at this for me", brain=lambda t: True)
    assert not addressed.is_for_me("I think the movie was too long", brain=lambda t: False)
    assert not addressed.is_for_me("I think the movie was too long", brain=lambda t: None)
    assert addressed.is_for_me("open firefox", brain=lambda t: pytest.fail("rules decide this"))


def test_the_name_is_not_part_of_the_request():
    assert addressed.strip_name("Hey ActOS, open Firefox") == "open Firefox"
    assert addressed.strip_name("open Firefox") == "open Firefox"


def test_always_listening_needs_the_voice_first(monkeypatch, tmp_path):
    from actos import settings as st
    monkeypatch.setattr(st, "FILE", tmp_path / "settings.json")
    monkeypatch.setattr(st, "DATA", tmp_path)
    monkeypatch.setattr(st, "apply", lambda app: None)
    ok, msg = st.set_voice(None, listen_mode="always")
    assert not ok and "learn your voice" in msg
    (tmp_path / "voiceprint.json").write_text("{}")
    ok, _ = st.set_voice(None, listen_mode="always")
    assert ok and st.load()["listen_mode"] == "always"


# ------------------------------------------------------------------ the wake phrase "Okay Nova" (3.9)
def wake(phrase="okay nova"):
    w = object.__new__(audio.WakePhrase)
    w._fixed = None
    w.set_phrase(phrase)
    return w


@pytest.mark.parametrize("heard,rest", [("Okay, Nova.", ""), ("OK Nova, open Firefox.", "open firefox"),
                                        ("Hey Nova what's on my calendar", "what s on my calendar"),
                                        ("okay nover", ""), ("Hi Nova.", "")])
def test_okay_nova_is_heard(heard, rest):
    ok, got = wake().match(heard)
    assert ok and got == rest


@pytest.mark.parametrize("heard", ["okay now let's go", "the nova scotia trip", "I bought a Nova last year",
                                   "okay, so what now"])
def test_ordinary_talk_does_not_wake_it(heard):
    assert not wake().match(heard)[0]


def test_the_wake_phrase_can_change_while_running(monkeypatch):
    w = wake()
    monkeypatch.setitem(audio.CFG, "wake_phrase", "hey buddy")
    w.refresh()
    assert w.display == "Hey Buddy" and w.match("Hey Buddy, stop")[0] and not w.match("Okay Nova")[0]


def test_the_wake_phrase_setting_is_checked(monkeypatch, tmp_path):
    from actos import settings as st
    monkeypatch.setattr(st, "FILE", tmp_path / "settings.json")
    monkeypatch.setattr(st, "apply", lambda app: None)
    assert not st.set_voice(None, wake_phrase="nova")[0]
    assert st.set_voice(None, wake_phrase="Okay, Nova!")[0] and st.load()["wake_phrase"] == "okay nova"


def test_okay_nova_is_the_default():
    """7.2: the owner chose "Hey Nova" (test_decisions.py); "Okay Nova" still works when set."""
    from engine import config
    import os
    assert os.environ.get("ACT_WAKE_PHRASE") or config.CFG["wake_phrase"] == "hey nova"


# ------------------------------------------------------------------ hearing fixes after Sam's morning log (3.9)
@pytest.mark.parametrize("text", [
    "OpenFOAM, Antigravity, CFD, Ollama, Qwen, greenhouse,",        # heard at 10:33 when nothing was said
    "Okay Nova, open Falcon Studio, ask Claude Code or Antigravity, run the CFD in OpenFOAM",
    "Inkling, Claude Code, Antigravity."])
def test_the_vocabulary_hint_coming_back_is_not_taken_as_speech(text):
    assert audio.clean_transcript(text, audio.vocabulary_prompt()) == ""


@pytest.mark.parametrize("text", ["open Falcon Studio", "ask Claude Code to tidy my scripts",
                                  "remind me to take my PhD degree certificate", "yes", "add XAVI work to my list"])
def test_real_requests_with_those_names_are_kept(text):
    assert audio.clean_transcript(text, audio.vocabulary_prompt()) == text


def test_soft_real_speech_is_kept_and_answers_are_never_filtered():
    soft = SimpleNamespace(no_speech_prob=0.7, avg_logprob=-1.2)         # a quiet "yes" from across the room
    assert audio.keep_segment(soft)                                       # 3.9 first version dropped this
    assert not audio.keep_segment(SimpleNamespace(no_speech_prob=0.95, avg_logprob=-1.4))   # plain silence
    assert audio.keep_segment(SimpleNamespace(no_speech_prob=0.95, avg_logprob=-1.4), strict=False)


def test_recent_recordings_are_kept_for_finding_problems(tmp_path, monkeypatch):
    monkeypatch.setattr(audio, "HEARD_DIR", tmp_path / "heard")
    monkeypatch.setattr(audio, "KEEP_HEARD", 3)
    for i in range(5):
        audio.keep_recording(np.full(8000, 100 * (i + 1), dtype=np.int16), f"text {i}", "request", where="first")
    files = sorted((tmp_path / "heard").glob("*.wav"))
    assert len(files) == 3
    lines = (tmp_path / "heard" / "heard.jsonl").read_text().splitlines()
    assert len(lines) == 5 and json.loads(lines[-1])["text"] == "text 4" and json.loads(lines[-1])["level"] == 500
    assert (tmp_path / "heard").stat().st_mode & 0o777 == 0o700
    monkeypatch.setenv("ACT_KEEP_RECORDINGS", "0")
    audio.keep_recording(np.full(8000, 1, dtype=np.int16), "off", "request")
    assert len((tmp_path / "heard" / "heard.jsonl").read_text().splitlines()) == 5


# ------------------------------------------------------------------ tasks: every one, urgent and later (3.9)
def test_every_task_is_shown_in_urgent_or_later(tmp_path, monkeypatch):
    from datetime import datetime, timedelta
    from actos.calendar_ics import Calendar
    from actos.core import ActOS
    from actos.mail import Mail
    from actos.sources import DocumentWatcher
    from actos.store import Store

    class Brain:
        lock = threading.Lock()
        llm = object()
    store = Store(tmp_path / "t.db")
    app = ActOS(store, Calendar(""), Mail(), DocumentWatcher(store, ""), Brain())
    now = datetime.now()
    iso = lambda d: d.isoformat(timespec="seconds")   # noqa: E731
    for i in range(12):                                   # more than the old limit of 8
        store.add_task(f"Someday task {i}", importance=3, effort_min=10, category="personal", who="user")
    store.add_task("Pay the HDFC bill", deadline=iso(now + timedelta(hours=5)), importance=4, effort_min=10)
    store.add_task("Prepare the Messe trip", deadline=iso(now + timedelta(days=10)), importance=3, effort_min=30)   # 5.0: 7 days is "this week" now, so Urgent
    put_off, _ = store.add_task("Reply to Priya", deadline=iso(now + timedelta(hours=3)), importance=4, effort_min=10)
    store.update(put_off, status="snoozed", snooze_until=iso(now + timedelta(days=1)))
    sections = {t["title"]: t for t in app.task_sections(now)}
    assert len(sections) == 15
    assert sections["Pay the HDFC bill"]["section"] == "urgent"
    assert sections["Prepare the Messe trip"]["section"] == "later"
    assert sections["Someday task 3"]["section"] == "later"
    assert sections["Reply to Priya"]["section"] == "later" and sections["Reply to Priya"]["back"]
    assert app.panel_state()["tasks"] == app.task_sections(now) or len(app.panel_state()["tasks"]) == 15
