"""Version 5.8: how long a brain stays in memory is one setting (ACT_KEEP_ALIVE), and updates keep it."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_no_fixed_keep_alive_left_in_the_app():
    for f in (ROOT / "app").rglob("*.py"):
        text = f.read_text()
        assert not re.search(r'"keep_alive":\s*"\d+m"', text), f


def test_keep_alive_setting_is_read(tmp_path):
    import os
    import sys
    env = dict(os.environ, ACT_KEEP_ALIVE="1m", ACT_DATA=str(tmp_path))
    out = subprocess.run([sys.executable, "-c", "from engine.config import CFG; print(CFG['keep_alive'])"],
                         cwd=ROOT / "app", env=env, capture_output=True, text=True).stdout.strip()
    assert out == "1m"


def test_brain_requests_send_the_setting(monkeypatch):
    from engine import brain
    monkeypatch.setitem(brain.CFG, "keep_alive", "1m")
    sent = []

    class Reply:
        status_code = 200
        def raise_for_status(self): pass
        def json(self): return {"message": {"role": "assistant", "content": "ok"}}
        def iter_lines(self): return iter([])

    monkeypatch.setattr(brain.requests, "post", lambda url, json=None, **k: sent.append(json) or Reply())
    try:
        brain.Ollama("qwen3:4b-instruct-2507-q4_K_M").chat([{"role": "user", "content": "hi"}])
    except Exception:
        pass
    assert sent and all(s.get("keep_alive") == "1m" for s in sent)


def _keep_block(tmp_path, env_text, conf_text):
    sh = (ROOT / "install.sh").read_text()
    start = sh.index("KEEP=\"$(grep -E '^ACT_KEEP_ALIVE=")
    end = sh.index('KEEP="${KEEP:-30m}"') + len('KEEP="${KEEP:-30m}"')
    env, conf = tmp_path / "actos.env", tmp_path / "actos.conf"
    env.write_text(env_text)
    conf.write_text(conf_text)
    block = (sh[start:end].replace("/etc/actos/actos.env", str(env))
             .replace("/etc/systemd/system/ollama.service.d/actos.conf", str(conf)))
    return subprocess.run(["bash", "-c", block + '\necho "$KEEP"'], capture_output=True, text=True).stdout.strip()


def test_update_keeps_your_keep_alive(tmp_path):
    assert _keep_block(tmp_path, 'ACT_KEEP_ALIVE=1m              # comment\n', "") == "1m"
    assert _keep_block(tmp_path, 'ACT_KEEP_ALIVE="5m"\n', "") == "5m"
    assert _keep_block(tmp_path, "", 'Environment="OLLAMA_KEEP_ALIVE=2m"\n') == "2m"
    assert _keep_block(tmp_path, "", "") == "30m"


def test_ollama_setting_written_with_the_value():
    sh = (ROOT / "install.sh").read_text()
    assert 'Environment="OLLAMA_KEEP_ALIVE=$KEEP"' in sh and "<<'EOF2'\n[Service]" not in sh
