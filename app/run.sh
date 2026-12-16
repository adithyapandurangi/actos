#!/usr/bin/env bash
# Starts ActOS and restarts it if it ever crashes.
# 3.9: only one at a time. A second start (an update's restart racing this loop's own restart) just exits,
# so ActOS never runs twice and never hears or answers twice.
exec 9>"${XDG_RUNTIME_DIR:-/tmp}/actos-run.lock"
flock -n 9 || { echo "ActOS is already running."; exit 0; }
set -a
[ -f /etc/actos/actos.env ] && . /etc/actos/actos.env
set +a
. /opt/actos/no-remote-audio.sh 2>/dev/null || true   # 4.9: this laptop's sound card, never a remote desktop's
export OS_ENV_PREFIX=ACT
export ACT_DIR=/opt/actos
LOG="${ACT_DATA:-$HOME/.actos}/actos.log"
mkdir -p "$(dirname "$LOG")"
while true; do
  # 5.7: the settings are read again before every start, so a changed /etc/actos/actos.env counts after a restart
  # (before, only after logging in again)
  set -a
  [ -f /etc/actos/actos.env ] && . /etc/actos/actos.env
  set +a
  # Keep the log small
  # 4.6: trimmed in place. Replacing the file (mv) left ActOS writing into the old, deleted one, so the log
  # you see stopped growing.
  [ -f "$LOG" ] && [ "$(stat -c %s "$LOG")" -gt 5000000 ] && tail -c 1000000 "$LOG" > "$LOG.tmp" && cat "$LOG.tmp" > "$LOG" && rm -f "$LOG.tmp"
  /opt/actos/venv/bin/python /opt/actos/actos_main.py
  echo "ActOS stopped. Restarting in 3 seconds…"
  sleep 3
done
