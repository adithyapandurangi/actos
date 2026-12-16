"""Version 4.9: ActOS ignores Chrome Remote Desktop's audio settings; updates restart the sound system as a whole."""
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CRD = {"PIPEWIRE_REMOTE": "crd_audio/pipewire", "PULSE_RUNTIME_PATH": "/run/user/1000/crd_audio",
       "PULSE_SINK": "chrome_remote_desktop_session", "CHROME_REMOTE_DESKTOP_AUDIO_PIPE": "/run/user/1000/crd_audio/fifo"}


def after(env):
    script = f'. "{ROOT / "app" / "no-remote-audio.sh"}"; env'
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", **env},
                         timeout=10).stdout
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def test_remote_desktop_audio_is_ignored():
    env = after(CRD)
    assert not set(CRD) & set(env)


def test_other_audio_settings_are_kept():
    mine = {"PULSE_SINK": "alsa_output.usb-headset", "PIPEWIRE_REMOTE": "pipewire-0"}
    assert {k: after(mine)[k] for k in mine} == mine


def test_both_launchers_use_it_and_the_installer_ships_it():
    for name in ("run.sh", "start-desktop.sh"):
        assert ". /opt/actos/no-remote-audio.sh" in (ROOT / "app" / name).read_text(), name
    install = (ROOT / "install.sh").read_text()
    assert '"$SRC/app/no-remote-audio.sh" "$APP/no-remote-audio.sh"' in install


def test_updates_restart_the_whole_sound_system_and_only_when_needed():
    install = (ROOT / "install.sh").read_text()
    assert "systemctl --user restart wireplumber " not in install
    block = install[install.index("WP_CONF="):install.index("sudo rm -f /usr/share/applications/actos-panel.desktop")]
    assert "if ! cmp -s" in block and "systemctl --user restart pipewire pipewire-pulse wireplumber" in block
    assert block.index("unset-environment") < block.index("restart pipewire")
