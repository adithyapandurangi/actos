"""3.4: Inkling 2 Mini as a large-brain option, with a safety net if it can't run here."""
import pytest

from engine import brain as B, config
from engine.tools import CTX

INK = "hf.co/unsloth/Inkling-2-Mini-GGUF:UD-IQ3_XXS"


def test_inkling_is_offered_as_a_large_brain_with_its_needs():
    from actos import settings
    assert INK in [m for m, _, _ in settings.BRAINS]
    assert config.is_big(INK) and settings.NEEDS_RAM_MB[INK] == 14000 and settings.DOWNLOAD_GB[INK] == 12


def test_inkling_answers_are_capped_against_reasoning_loops(monkeypatch):
    sent = {}
    o = B.Ollama(INK)
    monkeypatch.setattr(o, "_send", lambda body, stream: sent.update(body) or {"content": "ok"})
    o.chat([{"role": "user", "content": "hi"}], num_predict=2000)
    assert sent["options"]["num_predict"] == 900 and sent["options"]["repeat_penalty"] == 1.1 and sent["think"] is False
    assert sent["keep_alive"] == config.CFG["keep_alive_large"] and o.num_ctx == 8192


def test_a_model_too_new_for_this_ollama_is_recognized(monkeypatch):
    import requests
    o = B.Ollama(INK)
    resp = type("R", (), {"status_code": 500, "text": 'error loading model: unknown model architecture: "inkling2"',
                          "raise_for_status": lambda s: None})()
    monkeypatch.setattr(requests, "post", lambda *a, **k: resp)
    with pytest.raises(B.ModelBroken):
        o._send({"model": INK}, False)


class FakeLLM:
    def __init__(self, model, broken=False):
        self.model, self.broken, self.num_ctx, self.calls = model, broken, 8192, 0

    def chat(self, messages, tools=None, **kw):
        self.calls += 1
        if self.broken:
            raise B.ModelBroken('unknown model architecture: "inkling2"')
        return {"content": "Here is the summary."}

    def json(self, system, text, schema, **kw):
        return {"mode": "act"}


def test_if_inkling_cant_run_the_fast_brain_does_the_task_and_you_are_told_once(monkeypatch):
    monkeypatch.setitem(config.CFG, "brain_mix", "auto")
    monkeypatch.setattr(B, "gather", lambda text: "")
    monkeypatch.setattr(CTX, "learning", type("L", (), {"add": lambda *a, **k: None})())
    told = []
    monkeypatch.setattr(CTX, "notify", told.append)
    b = B.LocalBrain()
    b.fast_llm = b.llm = FakeLLM("qwen3:4b-instruct-2507-q4_K_M")
    b.large_llm = FakeLLM(INK, broken=True)
    assert b.ask("summarize my notes about the reactor") == "Here is the summary."
    assert b.large_llm is None and len(told) == 1 and "update Ollama" in told[0]
    b.ask("write a letter to the landlord")
    assert len(told) == 1
