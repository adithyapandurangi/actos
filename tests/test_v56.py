"""Version 5.6: personal things are settings (confidential projects, speech words); the built-in microphone is
never overloaded; Intel Wi-Fi firmware crashes get the measured fix."""
import subprocess
from pathlib import Path

import numpy as np
import pytest

from actos import delegate
from engine import audio
from engine import tools as T

ROOT = Path(__file__).resolve().parents[1]


# ------------------------------------------------------------------ confidential projects
def test_nothing_is_confidential_without_the_setting(monkeypatch):
    monkeypatch.setenv("ACT_CONFIDENTIAL_WORDS", "")
    assert T.CONFIDENTIAL.search("Falcon panel design") is None and T.CONFIDENTIAL.words() == []
    assert T.CONFIDENTIAL.label() == "confidential"


def test_confidential_words_match_any_case_and_separator(monkeypatch):
    monkeypatch.setenv("ACT_CONFIDENTIAL_WORDS", "Project Falcon, Globex")
    for text in ("projectfalcon", "PROJECT_FALCON specs", "project-falcon.zip", "the Globex contract"):
        assert T.CONFIDENTIAL.search(text), text
    assert not T.CONFIDENTIAL.search("a falcon project")
    assert T.CONFIDENTIAL.label("notes for globex") == "Globex"
    monkeypatch.setenv("ACT_CONFIDENTIAL_WORDS", "Other")        # a changed setting is seen at once
    assert not T.CONFIDENTIAL.search("Globex") and T.CONFIDENTIAL.search("other")


def test_confidential_folders_are_denied_to_coding_agents(monkeypatch, tmp_path):
    secret = tmp_path / "falcon-data"
    secret.mkdir()
    monkeypatch.setenv("ACT_CONFIDENTIAL_WORDS", "Falcon")
    monkeypatch.setenv("ACT_CONFIDENTIAL_DIRS", f"{secret}, ~/.falcon")
    places = delegate.denied_places()
    assert str(secret) in places and "~/.falcon" in places and "~/.ssh" in places
    assert f"Read({secret}/**)" in delegate.claude_deny()
    assert delegate.confidential("tidy up", secret)
    assert delegate.confidential("change the falcon panel geometry", tmp_path)
    assert not delegate.confidential("tidy up my scripts", tmp_path)


def test_a_confidential_file_is_never_read_by_request(monkeypatch, tmp_path):
    monkeypatch.setenv("ACT_CONFIDENTIAL_WORDS", "Falcon")
    with pytest.raises(RuntimeError, match="Falcon material"):
        T.check_readable(tmp_path / "Falcon Studio" / "specs" / "panel.json")


def test_installer_and_example_start_empty_and_keep_your_values():
    install = (ROOT / "install.sh").read_text()
    for line in ("'ACT_WORK_WORDS=\"\"'", "'ACT_CONFIDENTIAL_WORDS=\"\"'", "'ACT_CONFIDENTIAL_DIRS=\"\"'"):
        assert line in install
    assert 'grep -q "^${line%%=*}=" /etc/actos/actos.env ||' in install       # only added when missing
    example = (ROOT / "actos.env.example").read_text()
    for key in ("ACT_CONFIDENTIAL_WORDS", "ACT_CONFIDENTIAL_DIRS", "ACT_WORK_WORDS", "ACT_STT_WORDS"):
        assert f'\n{key}=""' in example, key            # ships empty: nobody else's names


def test_speech_hint_is_general_unless_you_set_your_own(monkeypatch):
    monkeypatch.delenv("ACT_STT_SENTENCE", raising=False)
    monkeypatch.setenv("ACT_STT_WORDS", "")
    p = audio.vocabulary_prompt()
    assert "ActOS" in p and "Falcon" not in p and "greenhouse" not in p
    monkeypatch.setenv("ACT_STT_SENTENCE", "Okay Nova, open Falcon Studio.")
    monkeypatch.setenv("ACT_STT_WORDS", "Falcon Studio, Globex")
    assert audio.vocabulary_prompt() == "Okay Nova, open Falcon Studio. Globex."


# ------------------------------------------------------------------ the microphone
def test_highpass_removes_the_slow_drift_and_keeps_the_voice():
    rate, n = 16000, 16000 * 2
    t = np.arange(n) / rate
    drift = 20000 * np.sin(2 * np.pi * 0.7 * t)            # what the Realtek chip added: huge, below 3 Hz
    voice = 3000 * np.sin(2 * np.pi * 440 * t)
    x = np.clip(drift + voice, -32768, 32767).astype(np.int16)
    hp = audio.HighPass()
    out = np.concatenate([hp(x[i:i + audio.FRAME]) for i in range(0, n - audio.FRAME + 1, audio.FRAME)])
    tail = out[rate // 2:].astype(np.float64)
    assert np.abs(tail).max() < 4500                          # the drift is gone
    assert 1800 < np.sqrt((tail ** 2).mean()) < 2400          # the 440 Hz tone keeps its level (3000/sqrt 2 = 2121)
    assert out.dtype == np.int16


def test_highpass_can_be_switched_off(monkeypatch):
    monkeypatch.setenv("ACT_MIC_HIGHPASS", "0")
    frame = np.full(audio.FRAME, 5000, np.int16)
    assert np.array_equal(audio.HighPass()(frame), frame)


class FakePactl:
    def __init__(self, volumes, default="mic_noise_cancelled"):
        self.volumes, self.default, self.calls = volumes, default, []

    def __call__(self, cmd, **k):
        self.calls.append(cmd)
        out = ""
        if cmd[:3] == ["pactl", "list", "short"]:
            out = "".join(f"{i}\t{name}\tPipeWire\n" for i, name in enumerate(self.volumes))
        elif cmd[:2] == ["pactl", "get-source-volume"]:
            v = self.volumes[cmd[2]]
            out = f"Volume: front-left: 1 / {v}% / 0 dB,   front-right: 1 / {v}% / 0 dB\n"
        elif cmd[:2] == ["pactl", "set-source-volume"]:
            self.volumes[cmd[2]] = int(cmd[3].rstrip("%"))
        elif cmd[:2] == ["pactl", "get-default-source"]:
            out = self.default + "\n"
        elif cmd[:2] == ["wpctl", "get-volume"]:
            out = "Volume: 0.40\n"
        return subprocess.CompletedProcess(cmd, 0, out, "")


def test_the_built_in_microphone_is_brought_down_from_100(monkeypatch):
    fake = FakePactl({"alsa_input.pci-0000_00_1f.3.analog-stereo": 100, "alsa_input.usb-Headset": 100, "mic_noise_cancelled": 100})
    monkeypatch.setattr(audio.subprocess, "run", fake)
    monkeypatch.setattr(audio.shutil, "which", lambda n: "/usr/bin/" + n)
    audio._hardware_mic_level()
    assert fake.volumes["alsa_input.pci-0000_00_1f.3.analog-stereo"] == 50
    assert fake.volumes["alsa_input.usb-Headset"] == 100 and fake.volumes["mic_noise_cancelled"] == 100
    monkeypatch.setenv("ACT_MIC_HW_VOLUME", "0")
    fake.volumes["alsa_input.pci-0000_00_1f.3.analog-stereo"] = 100
    audio._hardware_mic_level()
    assert fake.volumes["alsa_input.pci-0000_00_1f.3.analog-stereo"] == 100       # 0: left alone


def test_a_built_in_default_microphone_is_never_pushed_to_100(monkeypatch):
    fake = FakePactl({"alsa_input.pci-0000_00_1f.3.analog-stereo": 40}, default="alsa_input.pci-0000_00_1f.3.analog-stereo")
    monkeypatch.setattr(audio.subprocess, "run", fake)
    monkeypatch.setattr(audio.shutil, "which", lambda n: "/usr/bin/" + n)
    monkeypatch.setattr(audio, "_mic_boost", lambda: None)
    audio._unmute_default_input()
    assert not any(c[:2] == ["wpctl", "set-volume"] for c in fake.calls)
    fake.default = "mic_noise_cancelled"                       # a software filter in front: 100% is fine there
    audio._unmute_default_input()
    assert ["wpctl", "set-volume", "@DEFAULT_AUDIO_SOURCE@", "1.0"] in fake.calls


# ------------------------------------------------------------------ Wi-Fi
def test_wifi_fix_uses_80211n_when_the_intel_firmware_keeps_crashing():
    text = (ROOT / "tools" / "wifi-fix.sh").read_text()
    assert "Microcode SW error" in text and "disable_11ac=1 bt_coex_active=0" in text
    assert subprocess.run(["bash", "-n", str(ROOT / "tools" / "wifi-fix.sh")]).returncode == 0
