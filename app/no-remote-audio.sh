# 4.9: sourced by run.sh and start-desktop.sh. Chrome Remote Desktop puts its own audio settings into the whole
# desktop session; programs that inherit them use its virtual audio, which has no microphone (on 15 Dec 2026
# ActOS had no microphone for a day and crashed). ActOS always uses this laptop's own sound card.
case "${PIPEWIRE_REMOTE:-}|${PULSE_RUNTIME_PATH:-}|${PULSE_SINK:-}" in
  *crd_audio*|*chrome_remote_desktop*)
    unset PIPEWIRE_REMOTE PULSE_RUNTIME_PATH PULSE_SINK CHROME_REMOTE_DESKTOP_AUDIO_PIPE ;;
esac
