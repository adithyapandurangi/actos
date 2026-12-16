"""Version 4.8: updates never download a brain you don't use; the launcher isn't fooled by other programs.
Only the brain part of install.sh runs here, with a fake `ollama` and fake `sudo`, inside tmp_path."""
import os
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FAST, BIG = "qwen3:4b-instruct-2507-q4_K_M", "qwen3.5:9b-q8_0"


def brain_part():
    lines = (ROOT / "install.sh").read_text().splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith("for i in $(seq 1 30); do ollama list"))
    end = next(i for i, l in enumerate(lines) if l.startswith('say "Installing ActOS into'))
    sync_start = next(i for i, l in enumerate(lines) if l.startswith("# 4.8: actos.env names the brain"))
    sync_end = next(i for i in range(sync_start + 1, len(lines)) if lines[i] == "fi")
    helpers = [l for l in lines[:start] if l.startswith(("pull()", "installed()", "is_large()"))]
    return "\n".join(helpers + lines[start:end] + lines[sync_start:sync_end + 1])


def run(tmp_path, models, env_model="qwen3.5:4b", chosen=FAST, inherited="qwen3.5:4b", ollama_up=True):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    pulls = tmp_path / "pulls.txt"
    ollama = bin_dir / "ollama"
    ollama.write_text(f"""#!/bin/bash
if [ "$1" = list ]; then {'true' if ollama_up else 'exit 1'}; echo "NAME ID SIZE"; for m in {' '.join(models)}; do echo "$m x 1GB"; done; exit 0; fi
if [ "$1" = pull ]; then echo "$2" >> {pulls}; exit 0; fi
""")
    ollama.chmod(ollama.stat().st_mode | stat.S_IEXEC)
    home = tmp_path / "home"
    (home / ".actos").mkdir(parents=True, exist_ok=True)
    (home / ".actos" / "settings.json").write_text(f'{{"local_model": "{chosen}"}}' if chosen else "{}")
    envfile = tmp_path / "actos.env"
    envfile.write_text(f"ACT_WAKE_ENGINE=phrase\nACT_LOCAL_MODEL={env_model}\n")
    script = brain_part().replace("/etc/actos/actos.env", str(envfile))
    script = 'say() { echo "SAY $*"; }\nsudo() { "$@"; }\nsleep() { :; }\nSKIPPED=()\nEMBED=nomic-embed-text\n' + script
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(home), "ACT_LOCAL_MODEL": inherited}
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env, cwd=tmp_path, timeout=60)
    assert out.returncode == 0, out.stderr
    return (pulls.read_text().split() if pulls.exists() else []), envfile.read_text(), out.stdout


def test_an_update_from_the_window_downloads_nothing_you_already_have(tmp_path):
    pulls, envtext, said = run(tmp_path, [FAST, BIG, "nomic-embed-text:latest"])
    assert pulls == []                                     # 15 Dec 2026: it downloaded qwen3.5:4b every time
    assert f"ACT_LOCAL_MODEL={FAST}" in envtext            # actos.env now names the brain in use
    assert "Brain already on this laptop: " + FAST in said


def test_a_slow_ollama_never_makes_the_brains_look_missing(tmp_path):
    pulls, envtext, said = run(tmp_path, [FAST, BIG], ollama_up=False)
    assert pulls == [] and "not downloaded this time" in said
    assert "Brain already on this laptop" not in said and "ACT_LOCAL_MODEL=qwen3.5:4b" in envtext   # nothing claimed


def test_a_new_laptop_still_gets_a_brain(tmp_path):
    pulls, _, _ = run(tmp_path, [], chosen="", env_model="", inherited="")
    assert pulls and pulls[-1] == "nomic-embed-text"
    assert pulls[0] in (FAST, "qwen3.5:4b")


def test_a_large_brain_is_never_written_as_the_fast_one(tmp_path):
    _, envtext, _ = run(tmp_path, [BIG, "nomic-embed-text:latest"], chosen="", env_model="qwen3.5:4b")
    assert "ACT_LOCAL_MODEL=qwen3.5:4b" in envtext         # unchanged: only a small brain goes there


def test_the_launcher_check_only_matches_the_real_actos_process():
    start = (ROOT / "app" / "start-desktop.sh").read_text()
    assert 'pgrep -f "^/opt/actos/venv/bin/python /opt/actos/actos_main.py"' in start
    assert 'pgrep -f "/opt/actos/actos_main.py"' not in start
