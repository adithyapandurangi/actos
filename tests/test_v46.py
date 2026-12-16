"""Version 4.6: the window comes back when its port is free again; the log keeps growing after it is trimmed."""
import os
import re
import socket
import subprocess
from pathlib import Path

import pytest

from actos import phone

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def panel(tmp_path, monkeypatch):
    from actos import panel_api
    monkeypatch.setattr(panel_api, "_CURRENT", {"app": panel_api.Starting(), "server": None})
    monkeypatch.setattr(panel_api, "TOKEN_FILE", tmp_path / "panel.token")
    monkeypatch.setattr(phone, "enabled", lambda: False)
    return panel_api


def test_a_taken_port_is_tried_again_until_it_is_free(panel, monkeypatch):
    other = socket.socket()                     # another program (Falcon Studio on 15 Dec 2026) holds the port
    other.bind(("127.0.0.1", 0))
    other.listen()
    port = other.getsockname()[1]
    monkeypatch.setenv("ACT_PANEL_PORT", str(port))
    assert panel.start() is None and panel._CURRENT["local_error"]
    panel.sync_lan()
    assert panel._CURRENT["server"] is None     # still taken: no crash, tried again later
    other.close()
    panel.sync_lan()                            # the next round
    server = panel._CURRENT["server"]
    try:
        assert server is not None and server.server_address == ("127.0.0.1", port)
        assert not panel._CURRENT["local_error"]
    finally:
        server.shutdown()
        server.server_close()


def trim_line():
    text = (ROOT / "app" / "run.sh").read_text()
    line = next(l for l in text.splitlines() if "tail -c 1000000" in l)
    assert "mv " not in line
    return line.strip()


def test_the_log_is_trimmed_in_place_so_actos_keeps_writing_into_it(tmp_path):
    log = tmp_path / "actos.log"
    log.write_bytes(b"x" * 6_000_000)
    writer = open(log, "ab")                    # ActOS's output, opened with >> by start-desktop.sh
    inode = os.stat(log).st_ino
    subprocess.run(["bash", "-c", f'LOG="{log}"; {trim_line()}'], check=True, timeout=30)
    writer.write(b"after the trim\n")
    writer.flush()
    writer.close()
    assert os.stat(log).st_ino == inode         # the same file: what ActOS writes stays visible
    data = log.read_bytes()
    assert len(data) == 1_000_000 + len(b"after the trim\n") and data.endswith(b"after the trim\n")
    assert not (tmp_path / "actos.log.tmp").exists()


def test_the_phone_https_port_is_outside_hariterras_ports(monkeypatch):
    monkeypatch.setenv("ACT_PANEL_PORT", "8765")
    assert phone.remote_port() == 8766
    hts = (Path.home() / "Downloads" / "falcon-studio" / "studio" / "config.py")
    if hts.exists():
        port = int(re.search(r'HTS_PORT", "(\d+)"', hts.read_text()).group(1))
        tries = int(re.search(r"PORT_TRIES = (\d+)", hts.read_text()).group(1))
        assert not set(range(port, port + tries)) & {8765, 8766}
