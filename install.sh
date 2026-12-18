#!/usr/bin/env bash
# ActOS installer
# Turns a fresh Ubuntu 26.04 LTS Server into ActOS on the Ubuntu desktop.
# The brain runs locally through Ollama: no cloud AI is needed.
# Run as your normal user (not root):   bash install.sh
# Running it again updates ActOS and keeps your settings, tasks and memory.
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"
# app (default): ActOS is installed as an app, the rest of the system stays as it is.
# os: ActOS takes over the laptop (start menu with Windows, no passwords). Choose with: bash install.sh --os
MODE=app
[ -f /etc/actos/mode ] && MODE="$(cat /etc/actos/mode)"
[ "${1:-}" = "--os" ] && MODE=os
[ "${1:-}" = "--app" ] && MODE=app

SRC="$(cd "$(dirname "$0")" && pwd)"
USER_NAME="$(id -un)"
APP=/opt/actos

say() { printf "\n\033[1;35m==> %s\033[0m\n" "$*"; }

# ---- Version 3.7: an update gets through even when a package server can't be reached.
# apt-get stops with "code 100" when one source fails. Here that is a warning: the failing sources are named,
# apt tries once more, and then the lists already on the laptop are used. Packages that can't be installed are
# tried one by one, named at the end, and never stop the install.
APT_OPTS=(-o DPkg::Lock::Timeout=300 -o Acquire::Retries=3)
SKIPPED=()
failed_sources() {   # the servers named in apt's error lines
  grep -E "^(Err|E:|W:)" | grep -oE "https?://[^/ ]+|resolving '[^']+'|connect to [^ :]+" \
    | sed -E "s#https?://##; s#resolving '##; s#'##; s#connect to ##" | sort -u | tr '\n' ' '
}
apt_update() {
  local out try
  for try in 1 2; do
    if out="$(sudo apt-get "${APT_OPTS[@]}" update 2>&1)"; then
      if printf '%s\n' "$out" | grep -qE "^(W:|Err)"; then
        echo "  Some package sources could not be reached: $(printf '%s\n' "$out" | failed_sources)"
      fi
      return 0
    fi
    echo "  Package sources not reachable: $(printf '%s\n' "$out" | failed_sources)"
    if [ "$try" = 1 ]; then echo "  Trying again in 15 seconds..."; sleep 15; fi
  done
  echo "  Using the package lists already on this laptop. The update goes on."
  return 0
}
apt_install() {   # apt_install [--recommends] pkg ... : all at once, else one by one; never stops the install
  local rec=(--no-install-recommends) p
  if [ "${1:-}" = "--recommends" ]; then rec=(); shift; fi
  sudo apt-get "${APT_OPTS[@]}" install -y "${rec[@]}" "$@" && return 0
  echo "  Not everything could be installed in one go; trying the packages one by one."
  for p in "$@"; do
    dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q "ok installed" && continue
    sudo apt-get "${APT_OPTS[@]}" install -y "${rec[@]}" "$p" || SKIPPED+=("$p")
  done
  return 0
}
fetch() {   # fetch URL FILE : resumes, retries, and only keeps a complete file (a broken one is never kept)
  [ -s "$2" ] && return 0
  if curl -fL --retry 5 --retry-delay 5 --retry-all-errors -C - -o "$2.part" "$1"; then
    mv "$2.part" "$2"
  else
    echo "  Could not download $(basename "$2") now (it resumes on the next update)."
    SKIPPED+=("$(basename "$2")")
  fi
  return 0
}
# ---- end of the 3.7 helpers (tests/test_v37.py loads the lines above)

if [ "$(id -u)" -eq 0 ]; then
  echo "Run this as your normal user. It will ask for sudo when needed."; exit 1
fi

sudo dpkg --configure -a < /dev/null || true     # finish an install that a crash or a drop interrupted
apt_update
if [ "$MODE" = os ] || ! systemctl get-default 2>/dev/null | grep -q graphical; then
  say "Installing the Ubuntu desktop (this is the biggest download, about 1 to 2 GB)"
  apt_install --recommends ubuntu-desktop-minimal
fi

say "Installing system packages (audio, apps)"
apt_install \
  foot xwayland xdg-utils fonts-jetbrains-mono fonts-dejavu \
  pipewire pipewire-pulse pipewire-alsa wireplumber alsa-utils libportaudio2 pulseaudio-utils \
  poppler-utils espeak-ng curl ca-certificates git unzip python3-tk os-prober \
  tesseract-ocr tesseract-ocr-deu tesseract-ocr-eng \
  mpv gnome-calculator gnome-text-editor zenity
# What lets ActOS see the screen, operate apps, and control brightness (each one optional)
for pkg in gnome-screenshot ydotool ydotoold wl-clipboard xclip brightnessctl gir1.2-atspi-2.0 python3-gi at-spi2-core \
           upower bluez network-manager gir1.2-webkit-6.0 gir1.2-webkit2-4.1 gnome-calculator \
           python3-venv python3-pip pipx p7zip-full; do
  sudo apt-get "${APT_OPTS[@]}" install -y --no-install-recommends "$pkg" || echo "  ($pkg not available, skipping)"
done
# Programs packed as AppImage need FUSE 2 (called libfuse2t64 since Ubuntu 24.04)
sudo apt-get install -y --no-install-recommends libfuse2t64 2>/dev/null || \
  sudo apt-get install -y --no-install-recommends libfuse2 2>/dev/null || true
# Background service for typing and key presses (works on every desktop, including GNOME on Wayland).
# Version 3.6: Ubuntu 24.04 ships the service as its own package (ydotoold 0.1.8), which has a fixed socket in /tmp
# and no options; newer versions (1.0) take the socket as an option. The service runs as administrator (it needs the
# virtual keyboard device), and only your user may talk to it.
echo uinput | sudo tee /etc/modules-load.d/actos-uinput.conf >/dev/null
sudo modprobe uinput 2>/dev/null || true
if command -v ydotoold >/dev/null 2>&1; then
  case "$(dpkg-query -W -f='${Version}' ydotoold 2>/dev/null || dpkg-query -W -f='${Version}' ydotool 2>/dev/null)" in
    0.*) SOCK=/tmp/.ydotool_socket; START="/usr/bin/ydotoold" ;;
    *)   SOCK=/run/ydotool.sock;    START="/usr/bin/ydotoold --socket-path=$SOCK --socket-perm=0600" ;;
  esac
  sudo tee /etc/systemd/system/ydotoold.service >/dev/null <<EOF2
[Unit]
Description=Keyboard and mouse control for ActOS
After=systemd-modules-load.service
[Service]
ExecStartPre=-/sbin/modprobe uinput
ExecStartPre=-/bin/rm -f $SOCK
ExecStart=$START
ExecStartPost=/bin/sh -c 'for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do [ -S $SOCK ] && break; sleep 0.25; done; chown $(id -u):$(id -g) $SOCK; chmod 0600 $SOCK'
Restart=always
RestartSec=2
[Install]
WantedBy=multi-user.target
EOF2
  sudo mkdir -p /etc/actos && echo "$SOCK" | sudo tee /etc/actos/ydotool-socket >/dev/null
  echo "x $SOCK" | sudo tee /etc/tmpfiles.d/actos-ydotool.conf >/dev/null   # the daily /tmp cleanup leaves it alone
  sudo systemctl daemon-reload
  sudo systemctl enable ydotoold.service || true
  sudo systemctl restart ydotoold.service || true
fi
# Apps tell ActOS their buttons and fields through the accessibility service (Chrome and Electron apps only when
# it is switched on). Nothing changes on screen.
gsettings set org.gnome.desktop.interface toolkit-accessibility true 2>/dev/null || true
# Drivers for built-in laptop microphones (Intel "SOF" audio). Not every system has these packages.
sudo apt-get install -y --no-install-recommends firmware-sof-signed alsa-ucm-conf 2>/dev/null || \
  sudo apt-get install -y --no-install-recommends alsa-ucm-conf || true
# Browser (Ubuntu ships Firefox as a snap)
sudo snap install firefox 2>/dev/null || sudo apt-get install -y firefox || true
if [ "${WITH_OFFICE:-0}" = "1" ]; then
  apt_install --recommends libreoffice-writer libreoffice-calc libreoffice-gtk3
fi

if lspci 2>/dev/null | grep -qi nvidia; then
  say "NVIDIA graphics card found: installing the driver"
  apt_install --recommends ubuntu-drivers-common
  sudo ubuntu-drivers install || true
fi

say "Installing the local AI engine (Ollama)"
if ! command -v ollama >/dev/null 2>&1; then
  curl -fsSL --retry 5 --retry-all-errors https://ollama.com/install.sh | sh || \
    { echo "  Ollama could not be installed now (no connection). Run the update again when online."; SKIPPED+=(ollama); }
fi
# Fit the brain into small graphics cards: compress the model's working memory (KV cache)
# to 8 bits with flash attention, keep the model loaded, and allow the small search model
# to run next to it on the processor.
sudo mkdir -p /etc/systemd/system/ollama.service.d
# 5.8: how long a brain stays in memory: ACT_KEEP_ALIVE from actos.env, else the value already set here, else 30m
KEEP="$(grep -E '^ACT_KEEP_ALIVE=' /etc/actos/actos.env 2>/dev/null | cut -d= -f2- | sed 's/#.*//' | tr -d '" ' || true)"
[ -z "$KEEP" ] && KEEP="$(grep -oE 'OLLAMA_KEEP_ALIVE=[^"]+' /etc/systemd/system/ollama.service.d/actos.conf 2>/dev/null | cut -d= -f2 || true)"
KEEP="${KEEP:-30m}"
sudo tee /etc/systemd/system/ollama.service.d/actos.conf >/dev/null <<EOF2
[Service]
Environment="OLLAMA_FLASH_ATTENTION=1"
Environment="OLLAMA_KV_CACHE_TYPE=q8_0"
Environment="OLLAMA_MAX_LOADED_MODELS=2"
Environment="OLLAMA_NUM_PARALLEL=1"
Environment="OLLAMA_KEEP_ALIVE=$KEEP"
EOF2
sudo systemctl daemon-reload
sudo systemctl enable --now ollama || true
sudo systemctl restart ollama || true
# 4.8: an update started from the ActOS window inherits ActOS's own settings (ACT_LOCAL_MODEL from actos.env).
# That old value named a brain that was never installed (qwen3.5:4b), so every update downloaded it. Only an
# explicit ACTOS_MODEL picks the brain now; otherwise the brain chosen in Settings, then actos.env, as below.
MODEL="${ACTOS_MODEL:-}"
EMBED="${ACT_EMBED_MODEL:-nomic-embed-text}"
# 4.1: wait up to a minute for Ollama after its restart. Before, 10 seconds were sometimes too short: every brain
# then looked missing, the update tried to download them again, and a weak connection stopped the whole update.
for i in $(seq 1 30); do ollama list >/dev/null 2>&1 && break; sleep 2; done
# 4.8: still not answering: the brains are left as they are. Before, they all looked missing and were downloaded.
SKIP_BRAINS=""
if ! ollama list >/dev/null 2>&1; then
  SKIP_BRAINS=1
  echo "  Ollama is still starting: the brains are kept as they are and not downloaded this time."
  MODEL="${MODEL:-unchanged}"   # skips choosing and downloading below; actos.env is left as it is
fi
# 4.1: a brain that can't be downloaded now never stops the update; ActOS downloads it later in the background.
pull() { ollama pull "$1" || { echo "  Couldn't download $1 now (connection). ActOS gets it later."; SKIPPED+=("$1"); return 1; }; }
is_large() { case "$1" in *9b*|*20b*|*14b*|*30b*|*32b*|*Inkling*) return 0;; *) return 1;; esac; }
installed() { [ -n "$SKIP_BRAINS" ] && return 0; ollama list 2>/dev/null | awk 'NR>1 {print $1}' | grep -qx -e "$1" -e "$1:latest"; }
# Version 32: an update never downloads a brain you already have. The brain you use (chosen in Settings, or set
# in the configuration) is kept as it is; a large brain already on the laptop counts too.
if [ -z "$MODEL" ]; then
  CHOSEN="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("local_model", ""))' \
            "$HOME/.actos/settings.json" 2>/dev/null || true)"
  [ -z "$CHOSEN" ] && CHOSEN="$(grep -E '^ACT_LOCAL_MODEL=' /etc/actos/actos.env 2>/dev/null | cut -d= -f2- || true)"
  if [ -n "$CHOSEN" ] && installed "$CHOSEN"; then
    MODEL="$CHOSEN"
  else
    for big in gpt-oss:20b qwen3.5:9b-q8_0 qwen3.5:9b; do installed "$big" && { MODEL="$big"; break; }; done
  fi
  [ -n "$MODEL" ] && say "Brain already on this laptop: $MODEL (nothing to download)"
fi
[ -z "$MODEL" ] && say "Downloading the brain (a few GB, this takes a while)"
if [ -z "$MODEL" ]; then
  # The "instruct" version answers directly without writing out its reasoning: faster and quieter.
  # Newest first: Qwen3.5 4B (better at using tools, can see images), then older versions as fallbacks
  VRAM="$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits 2>/dev/null | head -1 || echo 0)"
  if [ "${VRAM:-0}" -gt 0 ] 2>/dev/null && [ "${VRAM:-0}" -le 4600 ] 2>/dev/null; then
    ORDER="qwen3:4b-instruct-2507-q4_K_M qwen3.5:4b qwen3:4b"   # 4 GB cards: the brain that fits with 8K working memory
  else
    ORDER="qwen3.5:4b qwen3:4b-instruct-2507-q4_K_M qwen3:4b"
  fi
  for candidate in $ORDER; do
    if pull "$candidate"; then MODEL="$candidate"; break; fi
  done
elif ! installed "$MODEL"; then
  pull "$MODEL" || true
fi
if installed "$EMBED"; then
  say "Memory model already on this laptop: $EMBED"
else
  say "Downloading the memory model: $EMBED"
  pull "$EMBED" || true
fi

say "Installing ActOS into $APP"
sudo mkdir -p "$APP/models/piper" "$APP/models/wakeword" "$APP/models/whisper" "$APP/models/kokoro"
sudo rm -rf "$APP/engine" "$APP/actos"
sudo cp -r "$SRC/app/engine" "$SRC/app/actos" "$APP/"
sudo rm -rf "$APP/web" && sudo cp -r "$SRC/app/web" "$APP/"
sudo cp "$SRC/app/actos_main.py" "$SRC/app/panel.py" "$SRC/app/window.py" "$SRC/app/atspi_helper.py" "$SRC/app/screen_portal.py" "$SRC/app/run.sh" "$SRC/app/export_training_data.py" "$SRC/VERSION" "$APP/"
sudo install -m 755 "$SRC/tools/wifi-fix.sh" "$APP/wifi-fix.sh"   # sudo bash /opt/actos/wifi-fix.sh
sudo install -m 755 "$SRC/app/actos-listen" "$APP/actos-listen"
sudo install -m 644 "$SRC/app/no-remote-audio.sh" "$APP/no-remote-audio.sh"   # 4.9
sudo install -m 755 "$SRC/actos-update" /usr/local/bin/actos-update
sudo install -m 755 "$SRC/actos-cli" /usr/local/bin/actos   # 7.0: "actos mcp" (ActOS as an MCP server)
sudo install -m 644 "$SRC/config/release-pubkey" "$APP/release-pubkey"   # 4.2: updates must be signed with this key
sudo chmod +x "$APP/run.sh"
sudo chown -R "$USER_NAME":"$USER_NAME" "$APP"

say "Setting up Python (via uv)"
if ! command -v uv >/dev/null 2>&1; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi
[ -x "$APP/venv/bin/python" ] || uv venv --python 3.12 "$APP/venv"
VPY="$APP/venv/bin/python"
uv pip install --python "$VPY" icalendar python-dateutil anthropic requests faster-whisper sounddevice numpy rich piper-tts python-docx \
  onnxruntime scipy scikit-learn tqdm requests pillow kokoro-onnx qrcode noisereduce chromadb cryptography
# ActOS's own browser (version 28): Playwright with its Chromium, about 150 MB, kept with ActOS
uv pip install --python "$VPY" playwright
PLAYWRIGHT_BROWSERS_PATH="$APP/browsers" "$VPY" -m playwright install --with-deps chromium || \
  echo "  (Browser part couldn't be installed now; ActOS works without it and retries on the next install.)"
# 3.9: recognizing your voice (speaker check, on the processor, about 40 ms)
uv pip install --python "$VPY" sherpa-onnx || echo "  (Voice recognition part couldn't be installed now; every voice counts as before.)"
# openWakeWord without the tflite dependency (we use its ONNX models)
uv pip install --python "$VPY" --no-deps openwakeword
# 7.0: MCP (Model Context Protocol), the official SDK: more tools from MCP servers, and ActOS as one
uv pip install --python "$VPY" "mcp>=2.3,<3" || echo "  (The MCP part couldn't be installed now; ActOS works without it and retries on the next install.)"

say "Downloading voice and wake word models"
"$VPY" -c "import openwakeword.utils as u; u.download_models()"
# Kokoro: the natural English voice (Apache 2.0 model), about 120 MB
KR=https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0
for f in kokoro-v1.0.int8.onnx voices-v1.0.bin; do
  fetch "$KR/$f" "$APP/models/kokoro/$f"
done
# Piper: used for German
PV=https://huggingface.co/rhasspy/piper-voices/resolve/main
for v in en/en_US/lessac/medium/en_US-lessac-medium de/de_DE/thorsten/medium/de_DE-thorsten-medium; do
  n="$(basename "$v")"
  fetch "$PV/$v.onnx" "$APP/models/piper/$n.onnx"
  fetch "$PV/$v.onnx.json" "$APP/models/piper/$n.onnx.json"
done

# 3.9: the speaker model that recognizes your voice (CAM++, English, 30 MB)
sudo mkdir -p "$APP/models/speaker" && sudo chown "$USER_NAME":"$USER_NAME" "$APP/models/speaker"
fetch "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx" \
      "$APP/models/speaker/3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx"

say "Downloading speech recognition model"
"$VPY" -c "from faster_whisper import WhisperModel; [WhisperModel(m, device='cpu', compute_type='int8', download_root='$APP/models/whisper') for m in ('small', 'tiny.en', 'tiny')]"

# 6.3: Hindi is heard by a model trained on Hindi (Collabora, CC-BY-4.0); optional, ActOS works without it
"$VPY" -c "from faster_whisper import WhisperModel; WhisperModel('collabora/faster-whisper-small-hindi', device='cpu', compute_type='int8', download_root='$APP/models/whisper')" \
    || echo "The Hindi speech model couldn't be downloaded now; Hindi uses the main model until the next update."

say "Writing settings to /etc/actos/actos.env"
# Wake phrase "Hey ActOS" (older installs used "Hey Jarvis")
if [ -f /etc/actos/actos.env ] && ! grep -q '^ACT_WAKE_ENGINE=' /etc/actos/actos.env; then
  printf 'ACT_WAKE_ENGINE=phrase\nACT_WAKE_PHRASE="okay nova"\n' | sudo tee -a /etc/actos/actos.env >/dev/null
fi
# 4.8: actos.env names the brain actually in use, so it never points at one that isn't installed
if [ -z "$SKIP_BRAINS" ] && [ -f /etc/actos/actos.env ] && [ -n "$MODEL" ] && installed "$MODEL" && ! is_large "$MODEL"; then
  sudo sed -i "s|^ACT_LOCAL_MODEL=.*|ACT_LOCAL_MODEL=$MODEL|" /etc/actos/actos.env
fi
# 4.1: quiet nights, dark evenings, and the names that mean work (added once, your own values are kept)
# 5.6: confidential projects (never sent to a cloud service) and their folders: empty until you fill them in
if [ -f /etc/actos/actos.env ]; then
  for line in 'ACT_QUIET_FROM=22:00' 'ACT_QUIET_UNTIL=07:00' 'ACT_DARK_FROM=19:00' 'ACT_LIGHT_FROM=07:00' \
              'ACT_WORK_WORDS=""' 'ACT_CONFIDENTIAL_WORDS=""' 'ACT_CONFIDENTIAL_DIRS=""'; do
    grep -q "^${line%%=*}=" /etc/actos/actos.env || echo "$line" | sudo tee -a /etc/actos/actos.env >/dev/null
  done
fi
sudo mkdir -p /etc/actos
if [ ! -f /etc/actos/actos.env ]; then
  sed -e "s|^ACT_LOCAL_MODEL=.*|ACT_LOCAL_MODEL=$MODEL|" -e "s|^ACT_EMBED_MODEL=.*|ACT_EMBED_MODEL=$EMBED|" \
    "$SRC/actos.env.example" | sudo tee /etc/actos/actos.env >/dev/null
  sudo chmod 600 /etc/actos/actos.env
  sudo chown "$USER_NAME" /etc/actos/actos.env
else
  # Switch from the older reasoning model to the faster direct one, if you never changed it yourself
  if grep -qE '^ACT_LOCAL_MODEL=qwen3:4b' /etc/actos/actos.env && [ "$MODEL" != "qwen3:4b" ]; then
    sudo sed -i -E "s|^ACT_LOCAL_MODEL=qwen3:4b[^ ]*.*|ACT_LOCAL_MODEL=$MODEL|" /etc/actos/actos.env
  fi
  sudo sed -i 's|^ACT_PLAN_THINKING=1|ACT_PLAN_THINKING=0|' /etc/actos/actos.env
  # 3.9: "Hey ActOS" was rarely recognized (0 of 12 in tests); "Okay Nova" 12 of 12. Only if never changed.
  sudo sed -i 's|^ACT_WAKE_PHRASE="hey actos"|ACT_WAKE_PHRASE="okay nova"|' /etc/actos/actos.env
  # Keep your settings, and add any new settings this version introduced
  grep -E '^ACT_[A-Z_]+=' "$SRC/actos.env.example" | while IFS= read -r line; do
    key="${line%%=*}"
    grep -q "^$key=" /etc/actos/actos.env || echo "$line" | sudo tee -a /etc/actos/actos.env >/dev/null
  done
fi

say "Starting ActOS automatically on the desktop"
mkdir -p "$HOME/Documents" "$HOME/Downloads" "$HOME/Pictures" "$HOME/.config/autostart"
sudo install -m 755 "$SRC/app/start-desktop.sh" "$APP/start-desktop.sh"
sudo install -m 644 "$SRC/app/actos-icon.svg" "$APP/actos-icon.svg"
# App entry named after the window's app id, so the dock shows the ActOS icon instead of a generic one
for n in 16 24 32 48 64 128 256 512; do   # 4.1: every size, sharp in the dock, app list and top bar
  sudo install -D -m 644 "$SRC/config/icons/$n/ai.actos.assistant.png" "/usr/share/icons/hicolor/${n}x${n}/apps/ai.actos.assistant.png"
done
sudo install -D -m 644 "$SRC/app/actos-icon.svg" /usr/share/icons/hicolor/scalable/apps/ai.actos.assistant.svg
sudo gtk-update-icon-cache -q /usr/share/icons/hicolor 2>/dev/null || true
rm -f "$HOME/.config/autostart/actos.desktop"; sudo rm -f /usr/share/applications/actos.desktop
cp "$SRC/config/desktop/ai.actos.assistant.desktop" "$HOME/.config/autostart/ai.actos.assistant.desktop"
sudo install -m 644 "$SRC/config/desktop/ai.actos.assistant.desktop" /usr/share/applications/ai.actos.assistant.desktop
sudo update-desktop-database -q /usr/share/applications 2>/dev/null || true
sudo install -m 644 "$SRC/config/desktop/actos-update.desktop" /usr/share/applications/actos-update.desktop
# 6.5: the microphone's hardware levels: Capture 60 %, no boost (at +40 dB loud speech clipped). Once, and never
# over levels you set yourself (app/engine/miclevels.py). Skipped where amixer is missing.
if command -v amixer >/dev/null 2>&1; then
  (cd "$APP" && "$VPY" -c "from engine import miclevels; miclevels.apply_at_start(lambda k, t: print(t))") 2>/dev/null || true
fi
# Keep the microphone awake between sentences (WirePlumber 0.5+); harmless on older versions
mkdir -p "$HOME/.config/wireplumber/wireplumber.conf.d"
# 4.9: the sound system is restarted only when this file changed, and then as a whole. Restarting WirePlumber
# alone (every update before) left the laptop without microphone and speakers on 15 Dec 2026.
WP_CONF="$HOME/.config/wireplumber/wireplumber.conf.d/51-actos-mic-awake.conf"
if ! cmp -s "$SRC/config/audio/51-actos-mic-awake.conf" "$WP_CONF"; then
  cp "$SRC/config/audio/51-actos-mic-awake.conf" "$WP_CONF"
  # Chrome Remote Desktop's audio settings in the session would make the restarted sound system use its virtual
  # audio instead of the sound card; they are removed first (screen sharing keeps working).
  if systemctl --user show-environment 2>/dev/null | grep -q crd_audio; then
    systemctl --user unset-environment CHROME_REMOTE_DESKTOP_AUDIO_PIPE PIPEWIRE_REMOTE PULSE_RUNTIME_PATH PULSE_SINK || true
  fi
  systemctl --user restart pipewire pipewire-pulse wireplumber 2>/dev/null || true
fi
sudo rm -f /usr/share/applications/actos-panel.desktop
# Skip the desktop's welcome wizard
mkdir -p "$HOME/.config" && echo yes > "$HOME/.config/gnome-initial-setup-done"

if [ "$MODE" = os ]; then
say "Showing a start menu (ActOS or Windows) every time the laptop starts"
sudo mkdir -p /etc/default/grub.d
sudo tee /etc/default/grub.d/99-actos.cfg >/dev/null <<'EOF2'
# Always show the start menu for 10 seconds, and list Windows too
GRUB_TIMEOUT_STYLE=menu
GRUB_TIMEOUT=10
GRUB_DISABLE_OS_PROBER=false
GRUB_DEFAULT=saved
GRUB_SAVEDEFAULT=true
EOF2
sudo update-grub || true

say "Removing Claude Code (not used by ActOS)"
rm -f "$HOME/.local/bin/claude"
rm -rf "$HOME/.local/share/claude" "$HOME/.claude" "$HOME/.claude.json"

say "Starting without a password"
# The desktop logs you in automatically
sudo mkdir -p /etc/gdm3
sudo tee /etc/gdm3/custom.conf >/dev/null <<EOF2
[daemon]
AutomaticLoginEnable=true
AutomaticLogin=$USER_NAME

[security]

[xdmcp]

[chooser]

[debug]
EOF2
sudo systemctl set-default graphical.target
# The text-screen login and the old minimal screen are no longer used
sudo rm -f /etc/systemd/system/getty@tty1.service.d/autologin.conf
sudo systemctl daemon-reload
if [ -f "$HOME/.bash_profile" ]; then
  sed -i '/# >>> actos >>>/,/# <<< actos <<</d' "$HOME/.bash_profile"
  printf '# >>> actos >>>\n[ -f ~/.profile ] && . ~/.profile\n# <<< actos <<<\n' >> "$HOME/.bash_profile"
fi
# 4.2: password-free admin rights are no longer written here without asking (also not in OS mode, and never
# during a background update): the question further down is asked in an interactive install.
sudo usermod -aG audio,video,input "$USER_NAME"

say "Letting the desktop manage Wi-Fi (your Wi-Fi settings are kept)"
if [ ! -f /etc/netplan/01-network-manager-all.yaml ]; then
  printf 'network:\n  version: 2\n  renderer: NetworkManager\n' | sudo tee /etc/netplan/01-network-manager-all.yaml >/dev/null
  sudo chmod 600 /etc/netplan/01-network-manager-all.yaml
fi

fi
sudo mkdir -p /etc/actos && echo "$MODE" | sudo tee /etc/actos/mode >/dev/null

# ---- Admin rights for ActOS in app mode (version 31): your explicit choice, asked only when you run the
# installer yourself in a terminal. Never switched on by a background update.
# Without them, updates, app installs and admin commands need your password each time; with them, ActOS can do
# these on its own (it still asks you once per kind of action, and never pays, sends or deletes permanently).
if [ -t 0 ] && [ -z "${ACTOS_NONINTERACTIVE:-}" ]; then   # 4.2: app mode and OS mode alike
  echo
  echo "  Optional: let ActOS run admin commands (updates, installing apps, system settings)"
  echo "  without your password? Anything running as your user could then do the same."
  read -r -p "  Allow password-free admin commands for ActOS? [y/N] " answer
  case "$answer" in
    [yY]*)
      echo "$USER_NAME ALL=(ALL) NOPASSWD: ALL" | sudo tee /etc/sudoers.d/90-actos-nopasswd >/dev/null
      sudo chmod 440 /etc/sudoers.d/90-actos-nopasswd
      sudo visudo -cf /etc/sudoers.d/90-actos-nopasswd >/dev/null || sudo rm -f /etc/sudoers.d/90-actos-nopasswd
      echo yes | sudo tee /etc/actos/admin >/dev/null
      say "ActOS can now run admin commands without your password (undo: sudo rm /etc/sudoers.d/90-actos-nopasswd)" ;;
    *)
      sudo rm -f /etc/sudoers.d/90-actos-nopasswd
      echo no | sudo tee /etc/actos/admin >/dev/null
      say "ActOS will show Ubuntu's password dialog when it needs admin rights" ;;
  esac
fi

if [ "${#SKIPPED[@]}" -gt 0 ]; then
  say "Not installed this time (their source could not be reached): ${SKIPPED[*]}. Run the update again when online."
fi
if [ "$MODE" = os ]; then
  say "Done. Restart with:   sudo reboot"
else
  say "Done. ActOS is in your app list and starts when you log in. Open it now from the app list, or restart."
fi
