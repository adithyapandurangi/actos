"""Version 5.7: settings count after a restart, the first Windows step, the public copy.

Tests with "windows" or "host" in their name also run on a real Windows computer (GitHub Actions, --noconftest),
so they import only engine.host.
"""
import importlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from engine import host  # noqa: E402

import pytest  # noqa: E402

# the public copy itself has no public/ folder (its files are already in place), so these tests run only in the source
source_only = pytest.mark.skipif(not (ROOT / "public").is_dir(), reason="only in the source, not in the public copy")


def _as_windows(monkeypatch, tmp_path):
    monkeypatch.setattr(host, "IS_WINDOWS", True)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))


# --- the host helpers: on this computer, then as Windows ---

def test_host_on_this_computer_behaves_as_before():
    if host.IS_WINDOWS:
        assert host.opener("C:\\a b.txt")[0] == "rundll32"
        return
    assert host.app_dir() == Path("/opt/actos")
    assert host.opener("/tmp/a b.txt") == ["xdg-open", "/tmp/a b.txt"]
    assert host.not_here("run_command") == "" and host.not_here("click") == ""
    assert host.ram_mb() > 1000


def test_windows_install_folder_and_opener(monkeypatch, tmp_path):
    _as_windows(monkeypatch, tmp_path)
    assert host.app_dir() == tmp_path / "Local" / "ActOS"
    url = "https://duckduckgo.com/?q=a&b=c d"
    assert host.opener(url) == ["rundll32", "url.dll,FileProtocolHandler", url]   # one argument, no shell
    assert host.can_open()


def test_windows_linux_only_abilities_say_so(monkeypatch, tmp_path):
    _as_windows(monkeypatch, tmp_path)
    for name in ("click", "type_text", "wifi", "run_command", "install_software", "update_system"):
        msg = host.not_here(name)
        assert msg.startswith("Not done:") and "not on Windows yet" in msg
    for name in ("add_task", "read_document", "open_file", "web_search", "browser_open"):
        assert host.not_here(name) == ""


def test_windows_private_files_skip_chmod(monkeypatch, tmp_path):
    f = tmp_path / "secret"
    f.write_text("x")
    f.chmod(0o644)
    if not host.IS_WINDOWS:
        host.private(f)
        assert f.stat().st_mode & 0o777 == 0o600
        f.chmod(0o644)
    _as_windows(monkeypatch, tmp_path)
    calls = []
    monkeypatch.setattr(host.os, "chmod", lambda *a: calls.append(a))
    host.private(f)
    assert calls == []


def test_windows_downloads_only_asked_on_windows(monkeypatch, tmp_path):
    if not host.IS_WINDOWS:
        assert host.windows_downloads() is None


# --- the rest of ActOS uses the helpers (Linux test run only) ---

def test_run_tool_answers_politely_for_linux_only_tools(monkeypatch, tmp_path):
    from engine import tools
    _as_windows(monkeypatch, tmp_path)
    ran = []
    monkeypatch.setitem(tools.REGISTRY["run_command"], "fn", lambda **k: ran.append(k) or "ran")
    records = []
    text, failed = tools.run_tool("run_command", {"command": "echo hi"}, records)
    assert failed and "not on Windows yet" in text and ran == []
    assert records[-1]["refused"]


def test_open_file_and_website_use_the_opener(monkeypatch, tmp_path):
    from engine import tools
    from actos import abilities
    started = []
    monkeypatch.setattr(tools, "launch", lambda cmd, what: started.append(cmd))
    f = tmp_path / "letter.txt"
    f.write_text("hi")
    _as_windows(monkeypatch, tmp_path)
    tools.REGISTRY["open_file"]["fn"](path=str(f))
    abilities.t_open_website("example.org")
    assert started[0] == ["rundll32", "url.dll,FileProtocolHandler", str(f)]
    assert started[1] == ["rundll32", "url.dll,FileProtocolHandler", "https://example.org"]


def test_downloads_folder_comes_from_windows_when_it_knows(monkeypatch, tmp_path):
    from engine import config
    moved = tmp_path / "D" / "Downloads"
    monkeypatch.delenv("ACT_DOWNLOADS", raising=False)
    monkeypatch.setattr(host, "windows_downloads", lambda: moved)
    monkeypatch.setattr(config.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError()))
    assert config.downloads_dir() == moved and moved.is_dir()


def test_window_uses_webview_before_a_browser(monkeypatch):
    import window
    order = []
    monkeypatch.setattr(window, "webkit_window", lambda u: (_ for _ in ()).throw(ImportError("no WebKitGTK")))
    monkeypatch.setattr(window, "address", lambda: "http://127.0.0.1:1/#t=x")
    monkeypatch.setattr(window, "webview_window", lambda u: order.append(("webview", u)))
    monkeypatch.setattr(window, "browser_window", lambda u: order.append(("browser", u)))
    assert window.main() == 0
    assert order == [("webview", "http://127.0.0.1:1/#t=x")]
    monkeypatch.setattr(window, "webview_window", lambda u: (_ for _ in ()).throw(ImportError("no pywebview")))
    order.clear()
    assert window.main() == 0 and order[0][0] == "browser"


# --- run.sh reads the settings before every start ---

def test_run_sh_reads_settings_inside_the_loop():
    text = (ROOT / "app" / "run.sh").read_text()
    loop = text[text.index("while true; do"):]
    assert loop.index(". /etc/actos/actos.env") < loop.index("actos_main.py")


def test_run_sh_restart_sees_a_changed_setting(tmp_path):
    """Run the loop part of run.sh with a fake env file and a fake ActOS that records one setting."""
    env_file, seen, fake = tmp_path / "actos.env", tmp_path / "seen", tmp_path / "fake_actos.sh"
    env_file.write_text('ACT_TEST_VALUE="one"\n')
    fake.write_text(f'#!/bin/bash\necho "$ACT_TEST_VALUE" >> {seen}\n'
                    f'[ "$(wc -l < {seen})" -eq 1 ] && echo \'ACT_TEST_VALUE="two"\' > {env_file}\n'
                    f'[ "$(wc -l < {seen})" -ge 2 ] && kill $PPID\nexit 0\n')
    fake.chmod(0o755)
    text = (ROOT / "app" / "run.sh").read_text()
    loop = text[text.index("while true; do"):]
    loop = (loop.replace("/etc/actos/actos.env", str(env_file))
                .replace("/opt/actos/venv/bin/python /opt/actos/actos_main.py", str(fake))
                .replace("sleep 3", "sleep 0.1"))
    script = tmp_path / "loop.sh"
    script.write_text(f'LOG={tmp_path}/log\n' + loop)
    subprocess.run(["bash", str(script)], timeout=20, capture_output=True)
    assert seen.read_text().split() == ["one", "two"]


# --- Windows installer draft and the GitHub package ---

def test_windows_installer_draft_needs_no_admin_and_keeps_settings():
    ps = (ROOT / "install.ps1").read_text()
    assert "DRAFT" in ps and "LOCALAPPDATA" in ps and "pywebview" in ps
    assert "sudo" not in ps and "RunAs" not in ps
    assert "if (-not (Test-Path $EnvFile))" in ps          # your settings are never overwritten
    assert "while (`$true)" in ps and "actos.env" in ps    # settings read before every start, like run.sh


@source_only
def test_public_package_files_are_there():
    pub = ROOT / "public"
    for name in ("LICENSE", "DISCLAIMER.md", "gitignore", "README-intro.md", "workflows/windows.yml"):
        assert (pub / name).is_file(), name
    assert "MIT" in (pub / "LICENSE").read_text()
    assert "--noconftest" in (pub / "workflows" / "windows.yml").read_text()


def test_make_public_replaces_words_and_finds_leftovers(tmp_path):
    spec = importlib.util.spec_from_file_location("make_public", ROOT / "tools" / "make-public.py")
    mp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mp)
    pairs = [("Zorbatron", "Falcon"), ("Quillby", "Sam")]
    assert mp.replace_all("Quillby opened Zorbatron Studio", pairs) == "Sam opened Falcon Studio"
    assert mp.replace_all("Quillbyx", pairs) == "Quillbyx"   # whole words only
    assert mp.replace_all("Quillbys", pairs) == "Sams"       # 7.3: a plural is replaced too
    assert mp.replace_all("a\\nQuillby", pairs) == "a\\nSam"  # 7.3: also right after \\n in code


@source_only
def test_make_public_rebuild_keeps_git_history(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("make_public", ROOT / "tools" / "make-public.py")
    mp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mp)
    dest = tmp_path / "public"
    (dest / ".git").mkdir(parents=True)
    (dest / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (dest / "stale.txt").write_text("old")
    mp.build(dest, [])
    assert (dest / ".git" / "HEAD").read_text().startswith("ref:")
    assert not (dest / "stale.txt").exists() and (dest / "LICENSE").is_file()
