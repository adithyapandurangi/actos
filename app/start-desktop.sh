#!/usr/bin/env bash
# Runs after you log in to the Ubuntu desktop (and when you open ActOS from the dock):
# makes the desktop password-free, starts ActOS in the background, and shows its home screen.

# No lock screen and no password prompts after the screen turns off; Num Lock on
gsettings set org.gnome.desktop.screensaver lock-enabled false 2>/dev/null
gsettings set org.gnome.desktop.screensaver ubuntu-lock-on-suspend false 2>/dev/null
gsettings set org.gnome.desktop.lockdown disable-lock-screen true 2>/dev/null
gsettings set org.gnome.desktop.peripherals.keyboard remember-numlock-state true 2>/dev/null
gsettings set org.gnome.desktop.peripherals.keyboard numlock-state true 2>/dev/null

# Let ActOS read and operate app windows (the accessibility layer screen readers use)
gsettings set org.gnome.desktop.interface toolkit-accessibility true 2>/dev/null

# Windows key + Enter: ActOS listens right away
KB=/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/actos-talk/
LIST="$(gsettings get org.gnome.settings-daemon.plugins.media-keys custom-keybindings 2>/dev/null)"
if [ -n "$LIST" ] && ! echo "$LIST" | grep -q actos-talk; then
  NEW="$(python3 -c "import ast,sys; l=ast.literal_eval(sys.argv[1].replace('@as ','')); l.append('$KB'); print(l)" "$LIST")"
  gsettings set org.gnome.settings-daemon.plugins.media-keys custom-keybindings "$NEW"
fi
gsettings set org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:$KB name 'ActOS Talk' 2>/dev/null
gsettings set org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:$KB command '/opt/actos/actos-listen' 2>/dev/null
gsettings set org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:$KB binding '<Super>Return' 2>/dev/null

. /opt/actos/no-remote-audio.sh 2>/dev/null || true   # 4.9: ActOS and its window use this laptop's sound card

DATA="$HOME/.actos"
mkdir -p "$DATA"

# ActOS itself runs in the background (it restarts by itself if it ever crashes).
# Everything it does is written to ~/.actos/actos.log; the Log button on the home screen shows it.
# 4.8: only the real ActOS process counts (anchored); before, any program whose command line mentioned the path
# (an editor, a terminal) made this skip starting ActOS.
if ! pgrep -f "^/opt/actos/venv/bin/python /opt/actos/actos_main.py" >/dev/null; then
  nohup /opt/actos/run.sh >> "$DATA/actos.log" 2>&1 < /dev/null &
fi

# The ActOS window (the classic panel is the fallback). Only one at a time: 4.7: started every time, because
# an open window just comes to the front (the window is a single-instance app). Before, a stuck window process
# made the dock icon do nothing.
/usr/bin/python3 /opt/actos/window.py &
