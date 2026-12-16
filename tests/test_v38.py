"""Version 3.8: shared brains, and saying when the cloud brains are at their limit.

ActOS writes its fast and large brain to ~/.config/local-brains.json, so other apps (Falcon Studio) use the
same two local models. Once both are on the laptop, the fast qwen3 4B and Inkling 2 Mini become the pair.
When every cloud brain (Claude, Groq, Gemini ...) is at its limit, ActOS says so, uses the local brains, and
says when the cloud is back.
"""
import json
import threading
import time
from types import SimpleNamespace

import pytest

from actos import settings
from actos import tools as actos_tools
from actos.calendar_ics import Calendar
from actos.core import ActOS
from actos.mail import Mail
from actos.sources import DocumentWatcher
from actos.store import Store
from engine import cloud, config
from engine.tools import CTX


class Brain:
    lock = threading.Lock()

    def __init__(self):
        self.llm = SimpleNamespace(model="", num_ctx=0)


@pytest.fixture
def app(tmp_path, monkeypatch):
    store = Store(tmp_path / "t.db")
    a = ActOS(store, Calendar(""), Mail(), DocumentWatcher(store, ""), Brain())
    a.said = []
    a.deliver = a.said.append
    a.llm = SimpleNamespace(model="", num_ctx=0)
    monkeypatch.setattr(actos_tools, "APP", a)
    CTX.untrusted, CTX.run_records = "", []
    monkeypatch.setattr(settings, "SHARED_FILE", tmp_path / ".config" / "local-brains.json")
    monkeypatch.setattr(settings, "FILE", tmp_path / "settings.json")
    monkeypatch.setitem(config.CFG, "local_model", "qwen3.5:9b-q8_0")
    monkeypatch.setitem(config.CFG, "large_model", "gpt-oss:20b")
    monkeypatch.setitem(config.CFG, "embed_model", "nomic-embed-text")
    return a


def shared(app_):
    return json.loads(settings.SHARED_FILE.read_text())


def test_the_shared_file_names_fast_large_and_memory_model(app):
    assert settings.write_shared()
    d = shared(app)
    assert d["fast"] == "qwen3.5:9b-q8_0" and d["large"] == "gpt-oss:20b" and d["embed"] == "nomic-embed-text"
    assert d["owner"] == "ActOS"
    assert not settings.write_shared()                     # unchanged: not written again


def test_changing_a_brain_updates_the_shared_file(app):
    settings.write_shared()
    config.CFG["large_model"] = "hf.co/unsloth/Inkling-2-Mini-GGUF:UD-IQ3_XXS"
    settings.save(large_model=config.CFG["large_model"])
    assert shared(app)["large"].startswith("hf.co/unsloth/Inkling")


def test_the_pair_is_switched_on_once_both_are_here(app):
    msgs = []
    app.add_message = lambda who, text: msgs.append(text)
    have = [settings.FAST_DEFAULT, settings.INKLING, "gpt-oss:20b", "nomic-embed-text:latest"]
    assert settings.shared_brains_v38(app, have)
    assert config.CFG["local_model"] == settings.FAST_DEFAULT and config.CFG["large_model"] == settings.INKLING
    d = shared(app)
    assert d["fast"] == settings.FAST_DEFAULT and d["large"] == settings.INKLING
    assert len(msgs) == 1 and "Inkling 2 Mini" in msgs[0] and "local-brains.json" in msgs[0]
    assert not settings.shared_brains_v38(app, have)       # once only


def test_a_missing_half_is_downloaded_first(app):
    have = [settings.FAST_DEFAULT, "gpt-oss:20b", "nomic-embed-text:latest"]
    assert not settings.shared_brains_v38(app, have)
    assert app.store.get_state("big_brain_pending") == settings.INKLING
    assert config.CFG["large_model"] == "gpt-oss:20b"      # the current brains keep working meanwhile


def test_the_pair_is_never_removed_while_switching(app, monkeypatch):
    deleted = []

    class R:
        def __init__(self, models=None):
            self.ok, self._m = True, models

        def json(self):
            return {"models": self._m}
    models = [{"name": n, "size": 1e9} for n in (settings.FAST_DEFAULT, settings.INKLING, "qwen3.5:9b-q8_0",
                                                  "gpt-oss:20b", "nomic-embed-text:latest", "llama3.1:8b")]
    import requests
    monkeypatch.setattr(requests, "get", lambda *a, **k: R(models))
    monkeypatch.setattr(requests, "delete", lambda url, json=None, **k: deleted.append(json["model"]) or R())
    settings.clean_models(app)
    assert settings.FAST_DEFAULT not in deleted and settings.INKLING not in deleted
    assert "llama3.1:8b" in deleted


# ------------------------------------------------------------------ cloud limits
def test_all_clouds_limited_is_said_once_and_the_return_too(monkeypatch):
    brain = cloud.CloudBrain()
    said = []
    brain.notify = said.append
    providers = [{"name": "claude"}, {"name": "groq"}]
    monkeypatch.setattr(cloud, "load_settings", lambda: {"providers": providers})
    now = time.time()
    brain.cooldown = {"claude": now + 3600, "groq": now + 600}
    for _ in range(3):
        with pytest.raises(RuntimeError, match="local brains"):
            brain._providers()
    assert len(said) == 1 and "Claude, Groq" in said[0] and "limit until about" in said[0]
    brain.cooldown["groq"] = now - 1
    assert brain._providers()[0]["name"] == "groq"
    assert len(said) == 2 and "back (Groq)" in said[1]


def test_the_hybrid_brain_wires_the_notice(monkeypatch):
    spoken = []
    local = SimpleNamespace(lock=threading.Lock(), llm=None)
    c = cloud.CloudBrain()
    cloud.HybridBrain(local, c, announce=spoken.append)
    c.notify("The cloud brains have reached their limit.")
    assert spoken == ["The cloud brains have reached their limit."]


def test_after_the_switch_old_brain_steps_never_undo_sam_s_choice(app, monkeypatch):
    """Sam later picks qwen3.5:9b as the large brain; reloading settings must not switch back to Inkling
    (the 3.6 step) or download it again."""
    calls = []
    monkeypatch.setattr(settings, "installed_models", lambda: [settings.FAST_DEFAULT, settings.INKLING, "qwen3.5:9b-q8_0"])
    monkeypatch.setattr(settings, "inkling_default", lambda a: calls.append("inkling"))
    monkeypatch.setattr(settings, "two_brains", lambda a: calls.append("two"))
    app.store.set_state("shared_brains_v38", "1")
    config.CFG["local_model"], config.CFG["large_model"] = settings.FAST_DEFAULT, "qwen3.5:9b-q8_0"
    settings.apply(app)
    assert calls == [] and config.CFG["large_model"] == "qwen3.5:9b-q8_0"
