"""The permanent record of everything ActOS heard, did, was refused, and checked.

One JSON line per event in ~/.actos/ledger.jsonl, only ever added to, readable only by you.
It survives restarts, so ActOS can answer "what did you do yesterday?", and a problem report
shows exactly what happened. When the file reaches 20 MB it is renamed with the date and a new
one starts; the 5 newest old files are kept (about 100 MB at most).
"""
import json
import os
import threading
from datetime import datetime
from pathlib import Path

from .config import DATA

MAX_BYTES = 20_000_000
KEEP_OLD = 5
FIELD_LIMIT = 300  # long texts (an email, a whole file) are shortened: the ledger records what happened, not the data


def _short(value):
    if isinstance(value, str):
        return value if len(value) <= FIELD_LIMIT else value[:FIELD_LIMIT] + "…"
    if isinstance(value, dict):
        return {k: _short(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_short(v) for v in list(value)[:20]]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return _short(str(value))


class Ledger:
    def __init__(self, path=None):
        self.path = Path(path or DATA / "ledger.jsonl")
        self.lock = threading.Lock()

    def write(self, kind, **fields):
        """Add one event. Never raises: a full disk must not stop ActOS from working."""
        row = {"time": datetime.now().isoformat(timespec="seconds"), "kind": kind, **_short(fields)}
        from .ui import redact
        line = redact(json.dumps(row, ensure_ascii=False)) + "\n"
        with self.lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                if self.path.exists() and self.path.stat().st_size > MAX_BYTES:
                    self._rotate()
                fd = os.open(str(self.path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                with os.fdopen(fd, "a", encoding="utf-8") as f:
                    f.write(line)
            except OSError:
                pass
        return row

    def _rotate(self):
        self.path.rename(self.path.with_name(f"ledger-{datetime.now():%Y%m%d-%H%M%S}.jsonl"))
        old = sorted(self.path.parent.glob("ledger-*.jsonl"))
        for p in old[:-KEEP_OLD]:
            p.unlink(missing_ok=True)

    def tail(self, n=40, kinds=None):
        """The newest events, read from the end of the file only, so starting up stays fast."""
        try:
            with open(self.path, "rb") as f:
                f.seek(0, os.SEEK_END)
                start = max(0, f.tell() - 400_000)
                f.seek(start)
                lines = f.read().decode("utf-8", errors="replace").splitlines()
                if start:
                    lines = lines[1:]  # the first line was cut in the middle
        except OSError:
            return []
        out = []
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not kinds or row.get("kind") in kinds:
                out.append(row)
        return out[-n:]

    def rows(self, day=None, kinds=None, limit=None):
        """Events, oldest first: all of them, or those of one day (a date) and of some kinds."""
        files = sorted(self.path.parent.glob("ledger-*.jsonl")) + [self.path]
        prefix = day.isoformat() if day else None
        out = []
        for p in files:
            try:
                with open(p, encoding="utf-8") as f:
                    for line in f:
                        if prefix and not line.startswith('{"time": "' + prefix):
                            continue
                        try:
                            row = json.loads(line)
                        except ValueError:
                            continue
                        if kinds and row.get("kind") not in kinds:
                            continue
                        out.append(row)
            except OSError:
                continue
        return out[-limit:] if limit else out


LEDGER = Ledger()
