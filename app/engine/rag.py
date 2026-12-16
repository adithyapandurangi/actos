"""Retrieval memory: everything you said, every letter and email ActOS read, and every fact it learned,
stored on this computer with meaning vectors, so the brain can look up what matters for each request.

Uses ChromaDB (local, telemetry off). Without it, a small built-in store does the same, more slowly.
Vectors come from the local embedding model, which runs on the processor.
"""
import hashlib
import json
import threading
import time

import numpy as np

from .config import DATA
from .ui import log

KINDS = ("conversation", "fact", "document", "email", "task")


def _embed(texts):
    from .memory import embed
    return embed(texts)


def chunks(text, size=700, overlap=120):
    """Long documents are stored in overlapping pieces, so a search finds the right part."""
    text = " ".join(text.split())
    if len(text) <= size:
        return [text] if text else []
    out, start = [], 0
    while start < len(text):
        out.append(text[start:start + size])
        start += size - overlap
    return out


class _SimpleStore:
    """Fallback when ChromaDB isn't installed: vectors in one file, searched with numpy."""

    def __init__(self, path):
        self.path = path
        self.items = {}
        try:
            for line in path.read_text().splitlines():
                d = json.loads(line)
                self.items[d["id"]] = d
        except OSError:
            pass

    def upsert(self, ids, documents, embeddings, metadatas):
        with open(self.path, "a") as f:
            for i, d, e, m in zip(ids, documents, embeddings, metadatas):
                item = {"id": i, "text": d, "vec": [round(float(x), 5) for x in e], "meta": m}
                self.items[i] = item
                f.write(json.dumps(item) + "\n")

    def query(self, vector, k, kinds):
        cands = [it for it in self.items.values() if not kinds or it["meta"].get("kind") in kinds]
        if not cands:
            return []
        mat = np.array([it["vec"] for it in cands], dtype=np.float32)
        q = np.asarray(vector, dtype=np.float32)
        sims = mat @ q / (np.linalg.norm(mat, axis=1) * np.linalg.norm(q) + 1e-9)
        order = np.argsort(-sims)[:k]
        return [(cands[i]["text"], cands[i]["meta"], float(sims[i])) for i in order]

    def count(self):
        return len(self.items)


class VectorStore:
    def __init__(self, path=None):
        self.path = path or (DATA / "vectors")
        self.lock = threading.Lock()
        self.kind = "chromadb"
        try:
            import chromadb
            from chromadb.config import Settings
            self.path.mkdir(parents=True, exist_ok=True)
            client = chromadb.PersistentClient(path=str(self.path), settings=Settings(anonymized_telemetry=False))
            self.col = client.get_or_create_collection("actos_memory", metadata={"hnsw:space": "cosine"})
        except Exception:
            self.kind = "built-in"
            self.col = _SimpleStore(DATA / "vectors.jsonl")
        self.queue = []
        threading.Thread(target=self._worker, daemon=True).start()

    # ---------- adding (in the background, so talking never waits for it)
    def add(self, text, kind, source="", when=None):
        text = (text or "").strip()
        if len(text) < 12 or kind not in KINDS:
            return
        when = when or time.strftime("%Y-%m-%d %H:%M")
        for n, piece in enumerate(chunks(text)):
            uid = hashlib.sha1(f"{kind}|{source}|{n}|{piece[:200]}".encode()).hexdigest()
            self.queue.append((uid, piece, {"kind": kind, "source": str(source)[:200], "when": when}))

    def _worker(self):
        while True:
            time.sleep(1.5)
            if not self.queue:
                continue
            batch, self.queue = self.queue[:32], self.queue[32:]
            batch = list({b[0]: b for b in batch}.values())  # the same piece twice in one batch made the store refuse it forever
            try:
                vecs = _embed([b[1] for b in batch])
                with self.lock:
                    self.col.upsert(ids=[b[0] for b in batch], documents=[b[1] for b in batch],
                                    embeddings=[v.tolist() for v in vecs], metadatas=[b[2] for b in batch])
            except Exception as e:
                self.queue = batch + self.queue  # embedding model not ready yet: try again later
                if len(self.queue) > 2000:
                    self.queue = self.queue[-2000:]
                message = str(e)[:120]
                if message != getattr(self, "_last_error", "") or time.time() - getattr(self, "_last_error_at", 0) > 600:
                    log("ERROR", f"memory store: {message}")  # once, not every 10 seconds
                    self._last_error, self._last_error_at = message, time.time()
                time.sleep(30)

    def flush(self, timeout=30):
        end = time.time() + timeout
        while self.queue and time.time() < end:
            time.sleep(0.2)

    # ---------- searching
    def search(self, query, k=6, kinds=None):
        """The k stored pieces closest in meaning to the query: [(text, meta, similarity)]."""
        if not query.strip():
            return []
        try:
            vec = _embed([query])[0]
            with self.lock:
                if self.kind == "chromadb":
                    if self.col.count() == 0:
                        return []
                    where = {"kind": {"$in": list(kinds)}} if kinds else None
                    r = self.col.query(query_embeddings=[vec.tolist()], n_results=min(k, self.col.count()), where=where)
                    return [(d, m, 1 - dist) for d, m, dist in zip(r["documents"][0], r["metadatas"][0], r["distances"][0])]
                return self.col.query(vec, k, kinds)
        except Exception as e:
            log("ERROR", f"memory search: {str(e)[:120]}")
            return []

    def count(self):
        try:
            with self.lock:
                return self.col.count()
        except Exception:
            return 0

    def context(self, query, budget_chars=1600, skip=(), kinds=("document", "email", "conversation", "task")):
        """What the brain gets for a request: the most relevant pieces from your history, within a fixed budget.
        Pieces already in the prompt (the recent conversation) are skipped."""
        out, used = [], 0
        for text, meta, sim in self.search(query, k=8, kinds=kinds):
            if sim < 0.3 or any(text[:80] in s for s in skip):
                continue
            line = f"- [{meta.get('kind')}, {meta.get('when', '')[:10]}] {text[:400]}"
            if used + len(line) > budget_chars:
                break
            out.append(line)
            used += len(line)
        return "\n".join(out)
