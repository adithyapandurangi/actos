"""Long-term memory and the learning log, both stored only on this device."""
import json
import re
from datetime import datetime

import numpy as np
import requests

from .config import CFG, DATA

WORD = re.compile(r"\w{3,}", re.U)


def _words(text):
    return set(WORD.findall(text.lower()))


_VECTORS = {}


_FETCHING = {"started": 0.0}


def ensure_embed_model():
    """The small memory model (about 270 MB) is needed for everything ActOS remembers. If it's missing
    (for example after cleaning up brains), it's downloaded again in the background (version 30)."""
    import threading
    import time as _t
    if _t.time() - _FETCHING["started"] < 600:
        return
    _FETCHING["started"] = _t.time()

    def pull():
        try:
            from .ui import log
            log("SYSTEM", f"Memory model {CFG['embed_model']} is missing: downloading it again (about 270 MB)")
            requests.post(CFG["ollama_url"] + "/api/pull", json={"model": CFG["embed_model"], "stream": False}, timeout=3600)
            log("SYSTEM", "Memory model is back")
        except Exception:
            pass
    threading.Thread(target=pull, daemon=True).start()


def embed(texts):
    """Meaning vectors from the local embedding model, kept on the processor so the brain keeps the graphics card."""
    missing = [t for t in texts if t not in _VECTORS]
    if missing:
        r = requests.post(CFG["ollama_url"] + "/api/embed", timeout=60, json={
            "model": CFG["embed_model"], "input": missing, "keep_alive": CFG["keep_alive"], "options": {"num_gpu": 0}})
        if r.status_code == 404:
            ensure_embed_model()
            raise RuntimeError("the memory model is being downloaded again; memory catches up when it's back")
        r.raise_for_status()
        for t, v in zip(missing, r.json()["embeddings"]):
            _VECTORS[t] = np.array(v, dtype=np.float32)
    return np.stack([_VECTORS[t] for t in texts])


def _to_store(fact):
    from .tools import CTX
    if CTX.rag is not None:
        CTX.rag.add(fact, "fact")


class Memory:
    """Facts the user told the OS. The most relevant ones are added to every request."""

    def __init__(self):
        self.path = DATA / "memory.json"
        try:
            self.facts = json.loads(self.path.read_text())
        except (OSError, ValueError):
            self.facts = []

    def _save(self):
        self.path.write_text(json.dumps(self.facts, indent=1, ensure_ascii=False))

    def remember(self, fact):
        fact = fact.strip()
        if not fact:
            raise RuntimeError("Nothing to remember")
        if fact not in self.facts:
            self.facts.append(fact)
            self._save()
            _to_store(fact)
        return f"Remembered: {fact}"

    def forget(self, match):
        before = len(self.facts)
        self.facts = [f for f in self.facts if match.lower() not in f.lower()]
        self._save()
        return f"Forgot {before - len(self.facts)} fact(s)"

    def known(self, fact):
        """True if this fact (or one almost identical) is already stored."""
        w = _words(fact)
        return any(len(w & _words(f)) >= 0.8 * max(1, min(len(w), len(_words(f)))) for f in self.facts)

    def add_learned(self, facts):
        added = [f.strip() for f in facts if f and len(f.strip()) > 8 and not self.known(f)]
        for f in added:
            self.facts.append(f)
            _to_store(f)
        if added:
            self._save()
        return added

    def relevant(self, query, k=12):
        """Small models have small working memory, so only send what matters for this request:
        the facts closest in meaning (embeddings), plus the newest ones."""
        if len(self.facts) <= k:
            return list(self.facts)
        top = []
        try:
            vecs = embed([query] + self.facts)
            q, rest = vecs[0], vecs[1:]
            scores = rest @ q / (np.linalg.norm(rest, axis=1) * np.linalg.norm(q) + 1e-9)
            order = np.argsort(-scores)
            top = [self.facts[i] for i in order[: k * 2 // 3]]  # the closest in meaning, whatever the wording
        except Exception:
            q = _words(query)
            ranked = sorted(self.facts, key=lambda f: len(q & _words(f)), reverse=True)
            top = [f for f in ranked[: k // 2] if q & _words(f)]
        recent = [f for f in reversed(self.facts) if f not in top][: k - len(top)]
        return top + list(reversed(recent))

    # ---------- the running summary of older conversation
    @property
    def summary(self):
        return self._summary().get("text", "")

    @property
    def summary_upto(self):
        return self._summary().get("upto", 0)

    def _summary(self):
        try:
            return json.loads((DATA / "conversation_summary.json").read_text())
        except (OSError, ValueError):
            return {}

    def set_summary(self, text, upto):
        (DATA / "conversation_summary.json").write_text(json.dumps({"text": text, "upto": upto}, ensure_ascii=False))

    def as_text(self, query=""):
        facts = self.relevant(query)
        out = "\n".join(f"- {f}" for f in facts) or "(nothing yet)"
        if self.summary:
            out += f"\nEarlier in this conversation: {self.summary}"
        from .tools import CTX, recent_results_note  # retrieval from everything stored: letters, emails, older conversation
        out += recent_results_note()   # 3.6: what the last steps found, for every brain (local, cloud, router)
        if query and CTX.rag is not None:
            recent = [m["text"] for m in (CTX.conversation() if CTX.conversation else [])[-10:]]
            found = CTX.rag.context(query, skip=recent, kinds=AUTO_CONTEXT_KINDS)
            if found:
                out += f"\nFrom your history (looked up for this request):\n{found}"
        return out


# 4.2: what someone else wrote (emails, letters, uploads) is not put into every prompt on its own: it would make
# every request "outside material". It stays reachable through search_memory, which marks the request.
AUTO_CONTEXT_KINDS = ("conversation", "fact")


class LearningLog:
    """Every finished request is saved, so the model can later be fine-tuned on what worked."""

    def __init__(self):
        self.path = DATA / "learning" / "episodes.jsonl"

    def add(self, user, mode, steps, reply, plan=None, skill=None):
        def short(v):
            return v[:2000] if isinstance(v, str) else v
        clean_steps = [{**s, "args": {k: short(v) for k, v in s.get("args", {}).items()}} for s in steps]
        episode = {"time": datetime.now().isoformat(timespec="seconds"), "user": user, "mode": mode,
                   "steps": clean_steps, "plan": plan, "skill": skill, "reply": reply, "rating": None}
        with open(self.path, "a") as f:
            f.write(json.dumps(episode, ensure_ascii=False) + "\n")

    def rate_last(self, good):
        try:
            lines = self.path.read_text().splitlines()
        except OSError:
            return "Nothing to rate yet"
        for i in range(len(lines) - 1, -1, -1):
            ep = json.loads(lines[i])
            if any(s.get("tool") == "rate_last_task" for s in ep.get("steps", [])):
                continue  # skip the rating request itself
            ep["rating"] = "good" if good else "bad"
            lines[i] = json.dumps(ep, ensure_ascii=False)
            self.path.write_text("\n".join(lines) + "\n")
            return f"Marked the previous task as {ep['rating']}"
        return "Nothing to rate yet"
