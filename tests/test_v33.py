"""2.1 (build 33): fast and large brain side by side, workers that clean up, version names."""
import threading
import zipfile
from datetime import datetime, timedelta

import pytest

from engine import brain as B, config
from engine.tools import CTX


class FakeLLM:
    def __init__(self, model, reply="Done.", ok=True):
        self.model, self.reply, self.num_ctx, self.calls = model, reply, 8192, []

    def chat(self, messages, tools=None, **kw):
        self.calls.append(messages[-1]["content"])
        return {"content": self.reply}

    def json(self, system, text, schema, **kw):
        self.calls.append("route:" + text)
        return {"mode": "act"}


@pytest.fixture
def two(monkeypatch):
    monkeypatch.setitem(config.CFG, "brain_mix", "auto")
    b = B.LocalBrain()
    b.fast_llm = b.llm = FakeLLM("qwen3:4b-instruct-2507-q4_K_M")
    b.large_llm = FakeLLM("qwen3.5:9b")
    monkeypatch.setattr(B, "gather", lambda text: "")
    monkeypatch.setattr(CTX, "learning", type("L", (), {"add": lambda *a, **k: None})())
    return b


def test_quick_commands_use_the_fast_brain(two):
    two.ask("open firefox")
    assert two.fast_llm.calls and not two.large_llm.calls
    assert two.llm is two.fast_llm


def test_tasks_that_need_thinking_use_the_large_brain(two):
    two.ask("write a short email to a colleague about the CFD results")
    assert two.large_llm.calls and "write a short email" in two.large_llm.calls[-1]
    assert two.llm is two.fast_llm            # back to fast afterwards


def test_when_the_fast_brain_gives_up_the_large_one_takes_over(two):
    two.fast_llm.reply = "Sorry, I can't do that."
    reply = two.ask("set up the printer")
    assert reply == "Done." and two.large_llm.calls


def test_always_large_and_always_fast(two, monkeypatch):
    monkeypatch.setitem(config.CFG, "brain_mix", "large")
    two.ask("open firefox")
    assert two.large_llm.calls
    monkeypatch.setitem(config.CFG, "brain_mix", "fast")
    two.large_llm.calls.clear()
    two.ask("write a long report about microalgae")
    assert not two.large_llm.calls


def test_both_brains_are_kept_when_cleaning(monkeypatch):
    import requests
    from actos import settings
    models = {"qwen3.5:9b": 6.6e9, "qwen3:4b-instruct-2507-q4_K_M": 2.5e9, "qwen3:4b": 2.5e9, "nomic-embed-text:latest": 2.7e8}
    deleted = []
    monkeypatch.setattr(requests, "get", lambda *a, **k: type("R", (), {"json": lambda s: {"models": [{"name": n, "size": z} for n, z in models.items()]}})())
    monkeypatch.setattr(requests, "delete", lambda url, json=None, timeout=None: deleted.append(json["model"]) or type("R", (), {"ok": True})())
    monkeypatch.setitem(config.CFG, "local_model", "qwen3:4b-instruct-2507-q4_K_M")
    monkeypatch.setitem(config.CFG, "large_model", "qwen3.5:9b")
    settings.clean_models(None)
    assert deleted == ["qwen3:4b"]


# ------------------------------------------------------------------ workers
@pytest.fixture
def app(tmp_path, monkeypatch):
    from actos import tools as actos_tools
    from actos.calendar_ics import Calendar
    from actos.core import ActOS
    from actos.mail import Mail
    from actos.sources import DocumentWatcher
    from actos.store import Store

    class Brain:
        lock = threading.RLock()

        def act(self, text):
            return "Found three suppliers of bio-polycarbonate filament."
    store = Store(tmp_path / "t.db")
    a = ActOS(store, Calendar(""), Mail(), DocumentWatcher(store, ""), Brain())
    a.deliver = lambda x: None
    monkeypatch.setattr(actos_tools, "APP", a)
    CTX.ask_user = lambda q: True
    CTX.allowed_tools = None
    return a


def test_a_one_off_worker_runs_once_and_cleans_itself_up(app):
    reply = app.workers.create("research bio-polycarbonate filament suppliers once and report")
    assert "does the job once" in reply
    assert app.run_workers(datetime.now()).startswith("Found three suppliers")
    assert app.run_workers(datetime.now() + timedelta(hours=2)) is None         # never again
    assert app.workers.all()[0]["status"] == "done"                              # visible for a day
    assert app.workers.clean(datetime.now() + timedelta(days=2)) == 1 and app.workers.all() == []


def test_a_worker_that_keeps_finding_nothing_is_mentioned_once(app):
    app.brain.act = lambda text: "Nothing new."
    app.workers.create("check my email every hour")
    now = datetime.now()
    for i in range(22):
        app.run_workers(now + timedelta(hours=i))
    notes = [m for m in app.conversation if "found nothing 20 times" in m["text"]]
    assert len(notes) == 1


def test_stopped_workers_are_cleaned_up(app):
    app.workers.create("check my email every hour")
    app.workers.stop_all()
    from engine.tools import REGISTRY
    assert REGISTRY["clean_workers"]["fn"]() == "Removed 1 old worker(s)."


# ------------------------------------------------------------------ version names
def test_version_names_follow_the_build_number(tmp_path):
    from actos import updates
    assert [updates.release_name(b) for b in (32, 33, 39, 40)] == ["3.2", "3.3", "3.9", "4.0"]
    z = tmp_path / "actos.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("actos-os/VERSION", "33\n")
    assert updates.zip_version(z) == 33 and updates.zip_release(z) == "3.3"
