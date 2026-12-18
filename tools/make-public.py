#!/usr/bin/env python3
"""Make the public copy of ActOS for GitHub, without anything personal, and check it.

    python3 tools/make-public.py [--dest ~/Downloads/actos-public] [--words ~/.config/actos-release/personal-words.txt]

1. Copies the project to --dest, leaving out CLAUDE.md (notes for the owner's assistant), caches and build files.
2. Replaces personal words in every text file. The list lives outside the project (it is personal itself):
   "old => new" lines are replaced as whole words, "scan: word" lines are only searched for.
3. Adds LICENSE, DISCLAIMER.md, .gitignore, the README intro and cleaned reports from public/reports and a public CLAUDE.md (a guide for Claude agents,
   written without personal details; the private CLAUDE.md never goes out) from public/.
4. Scans the copy: every personal word (any case), secret-looking keys (GitHub, OpenAI, Anthropic, Google, Groq,
   Slack, private keys), private calendar links and home folders. Writes a report (--report) listing what was found
   plus every email address and web address, for a person to look over. Exit code 1 if anything personal or secret
   is left.
"""
import argparse
import re
import shutil
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent
LEAVE_OUT = {"CLAUDE.md", "__pycache__", ".pytest_cache", "public"}
LEAVE_OUT_SUFFIX = {".pyc", ".zip", ".sig"}
TEXT_SUFFIX = {".py", ".md", ".sh", ".txt", ".html", ".js", ".css", ".json", ".example", ".desktop", ".conf", ".svg",
               ".yml", ".yaml", ".toml", ".ini", ".cfg", ".ps1", ""}
SECRETS = {
    "GitHub token": r"\b(?:github_pat_[A-Za-z0-9_]{30,}|gh[pousr]_[A-Za-z0-9]{30,})",
    "Anthropic key": r"\bsk-ant-[A-Za-z0-9_\-]{20,}",
    "OpenAI-style key": r"\bsk-(?:proj-)?[A-Za-z0-9]{32,}",
    "Google key": r"\bAIza[0-9A-Za-z_\-]{35}",
    "Groq key": r"\bgsk_[A-Za-z0-9]{40,}",
    "Slack token": r"\bxox[abprs]-[A-Za-z0-9-]{10,}",
    "private key": r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----",
    "private calendar link": r"calendar\.google\.com/calendar/ical/[^\s\"']*private-[0-9a-f]{8,}",
}
MADE_UP = ("private-0123456789abcdef",)    # test values that only look like secrets
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
URL = re.compile(r"https?://[^\s\"'<>)`]+")


def read_words(path):
    pairs, scan = [], []
    for line in Path(path).expanduser().read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("scan:"):
            scan.append(line[5:].strip())
        elif "=>" in line:
            old, new = (x.strip() for x in line.split("=>", 1))
            if old:
                pairs.append((old, new))
    pairs.sort(key=lambda p: -len(p[0]))          # longer first: "Falcon Studio" before "Falcon"
    return pairs, scan


def replace_all(text, pairs):
    for old, new in pairs:
        # 7.3: a word right after an escape like \n in code ("a\nWord") counts as a whole word too
        # and its plural or "'s" ("Words", "words_ports" in a test name) as well
        text = re.sub(rf"(?:(?<![A-Za-z])|(?<=\\[nrt])){re.escape(old)}(s?)(?![A-Za-z])", lambda m, n=new: n + m.group(1), text)
    return text


def is_text(path):
    if path.suffix.lower() in TEXT_SUFFIX:
        try:
            path.read_text(encoding="utf-8")
            return True
        except (UnicodeDecodeError, OSError):
            return False
    return False


def build(dest, pairs):
    if dest.exists():   # everything goes, except its git history: a rebuild becomes the next commit
        for old in dest.iterdir():
            if old.name != ".git":
                shutil.rmtree(old) if old.is_dir() and not old.is_symlink() else old.unlink()
    for item in sorted(SRC.rglob("*")):
        rel = item.relative_to(SRC)
        if any(part in LEAVE_OUT for part in rel.parts) or item.suffix in LEAVE_OUT_SUFFIX:
            continue
        target = dest / Path(replace_all(str(rel), pairs))
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if is_text(item):
            target.write_text(replace_all(item.read_text(encoding="utf-8"), pairs), encoding="utf-8")
            shutil.copymode(item, target)
        else:
            shutil.copy2(item, target)
    pub = SRC / "public"
    shutil.copy2(pub / "LICENSE", dest / "LICENSE")
    shutil.copy2(pub / "DISCLAIMER.md", dest / "DISCLAIMER.md")
    shutil.copy2(pub / "gitignore", dest / ".gitignore")
    (dest / "CLAUDE.md").write_text(replace_all((pub / "CLAUDE.md").read_text(encoding="utf-8"), pairs), encoding="utf-8")
    readme = (dest / "README.md").read_text()
    head, rest = readme.split("\n", 1)
    (dest / "README.md").write_text(head + "\n\n" + (pub / "README-intro.md").read_text() + rest)
    for report in sorted((pub / "reports").glob("*.txt")) if (pub / "reports").is_dir() else []:
        (dest / "reports").mkdir(exist_ok=True)   # cleaned ActOS reports, for readers of the repository
        (dest / "reports" / report.name).write_text(replace_all(report.read_text(encoding="utf-8"), pairs), encoding="utf-8")
    if (pub / "workflows").is_dir():
        shutil.copytree(pub / "workflows", dest / ".github" / "workflows", dirs_exist_ok=True)


def scan(dest, pairs, extra):
    words = sorted({old for old, _ in pairs} | set(extra), key=str.lower)
    word_rx = re.compile(r"(?:(?<![A-Za-z])|(?<=\\[nrt]))(?:" + "|".join(re.escape(w) for w in words) + ")s?(?![A-Za-z])",
                         re.I) if words else None
    found, emails, urls = [], {}, {}
    for f in sorted(dest.rglob("*")):
        if not f.is_file() or ".git" in f.relative_to(dest).parts:
            continue
        rel = str(f.relative_to(dest))
        if word_rx and word_rx.search(rel):
            found.append(f"{rel}: personal word in the file name")
        data = f.read_bytes()
        text = data.decode("utf-8", errors="replace")
        for n, line in enumerate(text.splitlines(), 1):
            if word_rx:
                for m in word_rx.finditer(line):
                    found.append(f"{rel}:{n}: personal word \"{m.group(0)}\"")
            for label, rx in SECRETS.items():
                if re.search(rx, line) and not any(fake in line for fake in MADE_UP):
                    found.append(f"{rel}:{n}: looks like a {label}")
            for m in re.finditer(r"/home/([a-z_][a-z0-9_-]*)", line):
                if len(m.group(1)) > 1 and m.group(1) not in ("user", "username", "you", "me", "USER", "sam", "runner"):
                    found.append(f"{rel}:{n}: a real home folder ({m.group(0)})")
            for m in EMAIL.finditer(line):
                emails.setdefault(m.group(0), rel)
            for m in URL.finditer(line):
                urls.setdefault(m.group(0).rstrip(".,;"), rel)
    return found, emails, urls


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dest", default="~/Downloads/actos-public")
    ap.add_argument("--words", default="~/.config/actos-release/personal-words.txt")
    ap.add_argument("--report", default="~/Downloads/actos-public-scan.txt")
    ap.add_argument("--scan-only", action="store_true", help="check an existing copy without rebuilding it")
    a = ap.parse_args()
    dest = Path(a.dest).expanduser()
    pairs, extra = read_words(a.words)
    if not a.scan_only:
        build(dest, pairs)
    found, emails, urls = scan(dest, pairs, extra)
    files = sum(1 for f in dest.rglob("*") if f.is_file() and ".git" not in f.relative_to(dest).parts)
    lines = [f"ActOS public copy: {dest}", f"Files: {files}",
             f"Result: {'NOT READY, ' + str(len(found)) + ' finding(s)' if found else 'nothing personal or secret found'}", ""]
    if found:
        lines += ["Findings (fix these before uploading):"] + [f"  {x}" for x in found] + [""]
    lines += [f"Email addresses in the copy ({len(emails)}), please look them over (examples should be made up):"]
    lines += [f"  {e}    ({where})" for e, where in sorted(emails.items())]
    lines += ["", f"Web addresses in the copy ({len(urls)}):"] + [f"  {u}" for u in sorted(urls)]
    Path(a.report).expanduser().write_text("\n".join(lines) + "\n")
    print("\n".join(lines[:4 + (len(found) + 2 if found else 0)]))
    print(f"Report: {Path(a.report).expanduser()}")
    sys.exit(1 if found else 0)


if __name__ == "__main__":
    main()
