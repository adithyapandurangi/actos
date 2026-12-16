"""Version 30: fixes from the 22 November report, and keeping only the big brain."""
import json
import threading
from datetime import datetime, timedelta

import pytest

from engine import config, memory, rag, tools as T


class FakeOllama:
    def __init__(self, models):
        self.models = {m: int(gb * 1e9) for m, gb in models.items()}
        self.deleted, self.pulled = [], []

    def get(self, url, timeout=None):
        return type("R", (), {"json": lambda s: {"models": [{"name": m, "size": z} for m, z in self.models.items()]}})()

    def delete(self, url, json=None, timeout=None):
        self.deleted.append(json["model"]); self.models.pop(json["model"], None)
        return type("R", (), {"ok": True})()

    def post(self, url, json=None, timeout=None):
        if url.endswith("/api/pull"):
            self.pulled.append(json["model"])
        return type("R", (), {"status_code": 404, "raise_for_status": lambda s: None, "json": lambda s: {}})()


@pytest.fixture
def ollama(monkeypatch):
    import requests
    fake = FakeOllama({"qwen3.5:9b": 6.6, "qwen3.5:4b": 3.3, "qwen3:4b-instruct-2507-q4_K_M": 2.5, "qwen3:4b": 2.5,
                       "nomic-embed-text:latest": 0.27})
    for name in ("get", "delete", "post"):
        monkeypatch.setattr(requests, name, getattr(fake, name))
    return fake


def test_only_the_big_brain_and_the_memory_model_are_kept(ollama, monkeypatch):
    from actos import settings
    monkeypatch.setitem(config.CFG, "local_model", "qwen3.5:9b")
    monkeypatch.setitem(config.CFG, "embed_model", "nomic-embed-text")
    removed, freed = settings.clean_models(None)
    # 3.8: the shared fast brain (qwen3:4b-instruct) is never removed; it's half of the pair every app uses
    assert set(ollama.models) == {"qwen3.5:9b", "nomic-embed-text:latest", "qwen3:4b-instruct-2507-q4_K_M"}
    assert sorted(removed) == ["qwen3.5:4b", "qwen3:4b"]


def test_nothing_is_removed_while_the_new_brain_is_still_missing(ollama, monkeypatch):
    from actos import settings
    monkeypatch.setitem(config.CFG, "local_model", "gpt-oss:20b")
    assert settings.clean_models(None) == ([], 0.0) and not ollama.deleted


def test_a_missing_memory_model_is_downloaded_again(ollama, monkeypatch):
    monkeypatch.setitem(config.CFG, "embed_model", "nomic-embed-text")
    memory._FETCHING["started"] = 0
    memory._VECTORS.clear()
    with pytest.raises(RuntimeError, match="downloaded again"):
        memory.embed(["hello there"])
    for _ in range(50):
        if ollama.pulled:
            break
        threading.Event().wait(0.02)
    assert ollama.pulled == ["nomic-embed-text"]


def test_the_same_piece_twice_in_a_batch_no_longer_blocks_memory(tmp_path, monkeypatch):
    import numpy as np
    monkeypatch.setattr(rag, "_embed", lambda texts: np.ones((len(texts), 3), dtype=np.float32))
    monkeypatch.setattr(rag, "DATA", tmp_path)
    store = rag.VectorStore(tmp_path / "vectors")
    store.add("The landlord raises the rent to 950 euros from January.", "document", source="a")
    store.add("The landlord raises the rent to 950 euros from January.", "document", source="a")
    store.flush(10)
    assert store.count() == 1 and not store.queue


@pytest.mark.parametrize("command,ask", [("ollama list", False), ("ollama ps", False), ("git status", False),
                                         ("amixer -c 0 sget 'Internal Mic Boost'", False), ("ollama rm qwen3:4b", True),
                                         ("amixer -c 0 sset 'Internal Mic Boost' 3", True), ("git push", True)])
def test_read_only_commands_are_not_asked_about(command, ask):
    assert T.needs_confirmation(command) is ask


def test_a_guessed_home_folder_means_yours(monkeypatch, tmp_path):
    monkeypatch.setattr(T.Path, "home", classmethod(lambda cls: tmp_path))
    assert T.resolve_path("/home/user/outreach.txt") == tmp_path / "outreach.txt"


def test_saving_a_draft_after_reading_an_email_needs_no_warning(monkeypatch, tmp_path):
    monkeypatch.setitem(config.CFG, "workspace", tmp_path)
    monkeypatch.setattr(T.CTX, "untrusted", "an email")
    monkeypatch.setattr(T.CTX, "task_yes_for_outside", False)
    monkeypatch.setattr(T.CTX, "ask_user", lambda q: (_ for _ in ()).throw(AssertionError("asked: " + q)))
    assert T.guard("write_file", {"path": "producer_outreach_message.txt"}) is None
    asked = []
    monkeypatch.setattr(T.CTX, "ask_user", lambda q: asked.append(q) or False)
    assert T.guard("write_file", {"path": "/etc/hosts"}) is not None and asked


def test_gemini_can_take_over_a_task_halfway():
    from engine.cloud import _with_signature
    groq_step = {"role": "assistant", "content": "", "tool_calls": [{"id": "1", "type": "function",
                 "function": {"name": "run_command", "arguments": "{}"}}]}
    fixed = _with_signature(groq_step)
    assert fixed["tool_calls"][0]["extra_content"]["google"]["thought_signature"] == "skip_thought_signature_validator"
    own = {"role": "assistant", "tool_calls": [{"id": "2", "extra_content": {"google": {"thought_signature": "abc"}}}]}
    assert _with_signature(own) == own


def test_markdown_lines_are_not_spoken(monkeypatch):
    from engine import audio
    spoken = []
    v = audio.Voice.__new__(audio.Voice)
    v.lock, v.mic, v.kokoro, v.player = threading.Lock(), None, None, None
    monkeypatch.setattr(audio, "log", lambda kind, text: spoken.append(text))
    v.say("---")
    assert spoken == []
