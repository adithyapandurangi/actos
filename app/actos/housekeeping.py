"""Keeping the laptop tidy: where disk space goes, duplicate files, and sorting photos.

Everything that moves or removes files goes through the undo journal first.
Only emptying the trash is final, and it always asks before doing so.
"""
import hashlib
import os
import re
import shutil
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from engine import brain as engine_brain
from engine.config import DATA, HOME
from engine.tools import CTX, I, S, resolve_path, tool

PHOTO_EXT = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".gif", ".tif", ".tiff", ".dng", ".cr2", ".nef", ".arw"}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".cache", "snap"}


def human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024


def folder_size(path, limit_files=200000):
    total, count = 0, 0
    for root, dirs, files in os.walk(path, onerror=lambda e: None):
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
            count += 1
            if count > limit_files:
                return total
    return total


def walk_files(root, max_files=100000):
    n = 0
    for dirpath, dirs, files in os.walk(root, onerror=lambda e: None):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for f in files:
            p = Path(dirpath) / f
            if p.is_symlink():
                continue
            yield p
            n += 1
            if n >= max_files:
                return


def find_duplicates(roots, min_size=1_000_000):
    """Groups of identical files (same size, then same content)."""
    by_size = defaultdict(list)
    for root in roots:
        for p in walk_files(root):
            try:
                size = p.stat().st_size
            except OSError:
                continue
            if size >= min_size:
                by_size[size].append(p)
    groups = []
    for size, paths in by_size.items():
        if len(paths) < 2:
            continue
        by_hash = defaultdict(list)
        for p in paths:
            try:
                h = hashlib.sha1()
                with open(p, "rb") as f:
                    for block in iter(lambda: f.read(1 << 20), b""):
                        h.update(block)
                by_hash[h.hexdigest()].append(p)
            except OSError:
                continue
        groups += [sorted(g, key=lambda x: (len(str(x)), str(x))) for g in by_hash.values() if len(g) > 1]
    groups.sort(key=lambda g: g[0].stat().st_size * (len(g) - 1), reverse=True)
    return groups


def common_roots():
    return [d for d in (HOME / "Downloads", HOME / "Documents", HOME / "Pictures", HOME / "Videos",
                        HOME / "Music", HOME / "Desktop") if d.is_dir()]


@tool("disk_report", "Show how full the disk is, which folders and files use the most space, and what could be cleaned up.")
def t_disk_report():
    usage = shutil.disk_usage(HOME)
    lines = [f"Disk: {human(usage.used)} used of {human(usage.total)} ({usage.used / usage.total * 100:.0f}%), "
             f"{human(usage.free)} free."]
    folders = []
    for d in sorted(HOME.iterdir()):
        if d.is_dir() and not d.is_symlink() and d.name not in ("snap",):
            folders.append((folder_size(d), d))
    folders.sort(reverse=True)
    lines.append("Biggest folders: " + ", ".join(f"{d.name} {human(s)}" for s, d in folders[:6] if s > 0))
    big = []
    for root in common_roots():
        for p in walk_files(root):
            try:
                size = p.stat().st_size
            except OSError:
                continue
            if size >= 300_000_000:
                big.append((size, p))
    big.sort(reverse=True)
    if big:
        lines.append("Biggest files: " + "; ".join(f"{p.relative_to(HOME)} {human(s)}" for s, p in big[:5]))
    dups = find_duplicates(common_roots())
    if dups:
        wasted = sum(g[0].stat().st_size * (len(g) - 1) for g in dups)
        lines.append(f"Duplicates: {len(dups)} group{'s' if len(dups) != 1 else ''} of identical files waste {human(wasted)} "
                     f"(remove_duplicates can move the extra copies to the trash).")
    cache = HOME / ".cache"
    if cache.is_dir():
        lines.append(f"App caches (~/.cache): {human(folder_size(cache))}.")
    trash_size = sum(folder_size(t) for t in (DATA / "trash", HOME / ".local/share/Trash") if t.is_dir())
    if trash_size:
        lines.append(f"Trash: {human(trash_size)} (empty_trash frees it for good).")
    installers = [p for p in walk_files(HOME / "Downloads")
                  if p.suffix.lower() in (".iso", ".zip", ".deb", ".exe", ".msi", ".dmg", ".tar", ".gz", ".7z")] \
        if (HOME / "Downloads").is_dir() else []
    if installers:
        size = sum(p.stat().st_size for p in installers)
        lines.append(f"Downloads holds {len(installers)} installers and archives ({human(size)}), often no longer needed.")
    return "\n".join(lines)


@tool("remove_duplicates", "Move extra copies of identical files to the trash, keeping one of each. Can be undone.",
      {"folder": S("folder to clean, empty for Downloads, Documents, Pictures, Videos, Music and Desktop")})
def t_remove_duplicates(folder=""):
    roots = [resolve_path(folder)] if folder else common_roots()
    groups = find_duplicates(roots)
    if not groups:
        return "No duplicate files found."
    extra = [p for g in groups for p in g[1:]]
    size = sum(p.stat().st_size for p in extra)
    if CTX.confirm and not CTX.confirm(f"Move {len(extra)} duplicate files ({human(size)}) to the trash?"):
        return "Cancelled. Nothing was moved."
    for p in extra:
        trashed = CTX.journal.to_trash(p)
        CTX.journal.deleted(p, trashed)
    return f"Moved {len(extra)} duplicate copies ({human(size)}) to the trash, one copy of each kept. Say undo to bring them back."


@tool("empty_trash", "Permanently delete everything in the trash to free disk space. Asks first; cannot be undone.")
def t_empty_trash():
    bins = [t for t in (DATA / "trash", HOME / ".local/share/Trash") if t.is_dir()]
    size = sum(folder_size(t) for t in bins)
    if size == 0:
        return "The trash is already empty."
    if not CTX.confirm or not CTX.confirm(f"Permanently delete {human(size)} in the trash? This can't be undone."):
        return "Cancelled. The trash was not emptied."
    for t in bins:
        for child in t.iterdir():
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
    journal = DATA / "undo" / "journal.jsonl"
    if journal.exists():  # entries pointing into the emptied trash can no longer be undone
        keep = [line for line in journal.read_text().splitlines() if '"action": "delete"' not in line]
        journal.write_text("\n".join(keep) + ("\n" if keep else ""))
    return f"Emptied the trash and freed {human(size)}."


def photo_date(p):
    try:
        from PIL import Image
        with Image.open(p) as img:
            exif = img.getexif()
            raw = exif.get_ifd(0x8769).get(36867) or exif.get(306)  # DateTimeOriginal, then DateTime
            if raw:
                return datetime.strptime(str(raw)[:19], "%Y:%m:%d %H:%M:%S")
    except Exception:
        pass
    m = re.search(r"(20\d\d|19\d\d)[-_]?(0[1-9]|1[0-2])[-_]?(0[1-9]|[12]\d|3[01])", p.name)
    if m:
        return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return datetime.fromtimestamp(p.stat().st_mtime)


@tool("sort_photos", "Sort photos into year and month folders (screenshots get their own folder). Can be undone.",
      {"folder": S("photo folder, default Pictures"), "by": S("month or year")})
def t_sort_photos(folder="", by="month"):
    root = resolve_path(folder) if folder else HOME / "Pictures"
    if not root.is_dir():
        raise RuntimeError(f"{root} is not a folder")
    sorted_pattern = re.compile(r"^(\d{4}|\d{4}-\d{2}|Screenshots|Bildschirmfotos)$")
    photos = [p for p in walk_files(root) if p.suffix.lower() in PHOTO_EXT
              and not any(sorted_pattern.match(part) for part in p.relative_to(root).parts[:-1])]
    if not photos:
        return f"All photos in {root.name} are already sorted."
    folders, moved = set(), 0
    for p in photos:
        if re.search(r"screenshot|bildschirmfoto|screen shot", p.name, re.I):
            target_dir = root / "Screenshots"
        else:
            d = photo_date(p)
            target_dir = root / f"{d:%Y}" if by == "year" else root / f"{d:%Y}" / f"{d:%Y-%m}"
        target = target_dir / p.name
        n = 1
        while target.exists():
            target = target_dir / f"{p.stem}_{n}{p.suffix}"
            n += 1
        target_dir.mkdir(parents=True, exist_ok=True)
        shutil.move(str(p), str(target))
        CTX.journal.moved(p, target)
        folders.add(target_dir)
        moved += 1
    for d in sorted({p.parent for p in photos}, key=lambda x: len(str(x)), reverse=True):
        if d != root and d.is_dir() and not any(d.iterdir()):
            d.rmdir()
    return f"Sorted {moved} photos into {len(folders)} folders in {root.name}. Say undo {moved} to put them back."


engine_brain.EXTRA_ACT_RULES += [
    "For questions about disk space or what fills the disk, call disk_report. To sort photos, call sort_photos.",
]
engine_brain.EXTRA_ROUTER_EXAMPLES += [
    '"where is my disk space going" -> {"mode":"act"}',
    '"sort my photos" -> {"mode":"act"}',
]

__all__ = ["find_duplicates", "photo_date", "I"]
