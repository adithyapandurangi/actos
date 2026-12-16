#!/usr/bin/env bash
# ActOS Wi-Fi fix for Ubuntu (dual-boot laptops, Ubuntu on an external USB disk).
#
#   sudo bash wifi-fix.sh          check and fix (asks before each change)
#   sudo bash wifi-fix.sh --yes    fix without asking
#   sudo bash wifi-fix.sh --check  only check, change nothing
#   sudo bash wifi-fix.sh --undo   remove every change this script made
#
# Every change is a separate file named *actos* in a settings folder, so --undo removes exactly these and nothing else.
set -u
COUNTRY="${ACTOS_WIFI_COUNTRY:-DE}"
MODE="fix"; ASK=1
for a in "$@"; do
  case "$a" in --yes) ASK=0 ;; --check) MODE=check ;; --undo) MODE=undo ;; esac
done
FILES="/etc/NetworkManager/conf.d/90-actos-wifi.conf /etc/modprobe.d/actos-wifi.conf /etc/systemd/resolved.conf.d/90-actos-dns.conf"

say()  { printf '\n==> %s\n' "$*"; }
info() { printf '    %s\n' "$*"; }
ok()   { printf '    ✓ %s\n' "$*"; }
warn() { printf '    ! %s\n' "$*"; }
ask()  { [ "$MODE" = check ] && return 1; [ "$ASK" = 0 ] && return 0; read -r -p "    $1 [Y/n] " r; case "$r" in [nN]*) return 1 ;; *) return 0 ;; esac; }

if [ "$(id -u)" != 0 ]; then echo "Please run with sudo: sudo bash $0 $*"; exit 1; fi

if [ "$MODE" = undo ]; then
  say "Removing the ActOS Wi-Fi changes"
  for f in $FILES; do [ -f "$f" ] && rm -f "$f" && ok "removed $f"; done
  CON="$(nmcli -t -f NAME,TYPE connection show --active | awk -F: '$2=="802-11-wireless"{print $1; exit}')"
  [ -n "$CON" ] && nmcli con mod "$CON" ipv4.ignore-auto-dns no ipv4.dns "" 802-11-wireless.band "" 2>/dev/null && ok "Wi-Fi '$CON' back to the router's settings"
  systemctl restart systemd-resolved NetworkManager
  ok "Done. Restart the laptop to undo the driver settings completely."
  exit 0
fi

# ------------------------------------------------------------------ 1. what is there
say "Checking your Wi-Fi"
IF="$(nmcli -t -f DEVICE,TYPE device | awk -F: '$2=="wifi"{print $1; exit}')"
if [ -z "$IF" ]; then warn "No Wi-Fi adapter found (is Wi-Fi switched off with a key or in the BIOS?)"; exit 1; fi
DRIVER="$(basename "$(readlink -f /sys/class/net/$IF/device/driver)" 2>/dev/null)"
CHIP="$(lspci -s "$(basename "$(readlink -f /sys/class/net/$IF/device)")" 2>/dev/null | cut -d: -f3- | sed 's/^ //')"
CON="$(nmcli -t -f NAME,TYPE connection show --active | awk -F: '$2=="802-11-wireless"{print $1; exit}')"
SSID="$(nmcli -t -f ACTIVE,SSID device wifi | awk -F: '$1=="yes"{print $2; exit}')"
info "Adapter: $IF, driver: ${DRIVER:-unknown}${CHIP:+, chip: $CHIP}"
info "Connected to: ${SSID:-nothing} (connection: ${CON:-none})"
info "Kernel: $(uname -r)"

PS="$(iw dev "$IF" get power_save 2>/dev/null | awk '{print $3}')"
info "Power saving on the card: ${PS:-unknown}"
FREQ="$(iw dev "$IF" link 2>/dev/null | awk '/freq:/{print int($2)}')"
SIGNAL="$(iw dev "$IF" link 2>/dev/null | awk '/signal:/{print $2}')"
[ -n "$FREQ" ] && info "Band: $([ "$FREQ" -ge 4900 ] && echo 5 GHz || echo 2.4 GHz) ($FREQ MHz), signal ${SIGNAL:-?} dBm"
info "Country setting: $(iw reg get 2>/dev/null | awk '/^country/{print $2; exit}' | tr -d :)"
if timeout 5 getent hosts registry.ollama.ai >/dev/null; then ok "Names are found (DNS works right now)"; else warn "Names are NOT found right now (DNS is failing)"; fi
if timeout 5 bash -c '</dev/tcp/1.1.1.1/443' 2>/dev/null; then ok "The internet answers"; else warn "The internet doesn't answer right now"; fi
DROPS="$(journalctl -b -u NetworkManager --no-pager 2>/dev/null | grep -ciE 'disconnected|deauth|link becomes not ready|CTRL-EVENT-DISCONNECTED')"
info "Wi-Fi drops since this start: ${DROPS:-0}"
if lsusb -t 2>/dev/null | grep -q "Class=Mass Storage.*5000M\|Class=Mass Storage.*10000M"; then
  USB3_DISK=1; info "A USB 3 disk is connected (USB 3 can disturb 2.4 GHz Wi-Fi nearby)"
else USB3_DISK=0; fi

# ------------------------------------------------------------------ 2. fixes
CHANGED=0
say "1/5 Wi-Fi power saving (the most common cause of drops)"
if [ "$PS" = "on" ] || ! grep -qs "wifi.powersave = 2" /etc/NetworkManager/conf.d/90-actos-wifi.conf; then
  if ask "Turn off Wi-Fi power saving and keep the card's address stable?"; then
    printf '[connection]\nwifi.powersave = 2\n\n[device]\nwifi.scan-rand-mac-address = no\n' > /etc/NetworkManager/conf.d/90-actos-wifi.conf
    ok "Power saving off, stable address while scanning"; CHANGED=1
  fi
else ok "Already off"; fi

say "2/5 Driver settings for your card (${DRIVER:-unknown})"
case "$DRIVER" in
  iwlwifi) OPTS="options iwlwifi power_save=0\noptions iwlmvm power_scheme=1"
    # 5.6: Intel cards whose firmware keeps crashing ("Microcode SW error", seen on the Wireless-AC 9560 with
    # firmware 46): 802.11n instead of 802.11ac, and Wi-Fi without sharing airtime with Bluetooth. Measured on
    # 16 Dec 2026: 23 crashes and 11 drops per 30 minutes before, 0 after (speed 300 Mbit/s instead of 650).
    CRASHES="$(journalctl -k -b --no-pager 2>/dev/null | grep -c 'Microcode SW error')"
    if [ "${CRASHES:-0}" -ge 3 ]; then
      OPTS="options iwlwifi power_save=0 disable_11ac=1 bt_coex_active=0\noptions iwlmvm power_scheme=1"
      say "  The Wi-Fi chip's firmware crashed $CRASHES times since start: using 802.11n (stable, up to 300 Mbit/s)"
    fi ;;
  rtw88_*|rtw_*) OPTS="options rtw88_core disable_lps_deep=y\noptions rtw88_pci disable_aspm=y" ;;
  rtw89_*) OPTS="options rtw89_core disable_ps_mode=y\noptions rtw89_pci disable_aspm_l1=y disable_aspm_l1ss=y" ;;
  ath10k_pci) OPTS="options ath10k_core skip_otp=y" ;;
  *) OPTS="" ;;
esac
OPTS="${OPTS:+$OPTS\n}options cfg80211 ieee80211_regdom=$COUNTRY"
if ! grep -qs "ieee80211_regdom=$COUNTRY" /etc/modprobe.d/actos-wifi.conf; then
  if ask "Set the driver to stay awake and the Wi-Fi country to $COUNTRY (takes effect after a restart)?"; then
    printf "# ActOS Wi-Fi fix\n$OPTS\n" > /etc/modprobe.d/actos-wifi.conf
    iw reg set "$COUNTRY" 2>/dev/null
    ok "Driver settings saved"; CHANGED=1
  fi
else ok "Already set"; fi

say "3/5 Reliable name lookup (your errors: 'server misbehaving', 'i/o timeout')"
if ! [ -f /etc/systemd/resolved.conf.d/90-actos-dns.conf ]; then
  if ask "Use Cloudflare and Google for name lookups, with backups, instead of the router?"; then
    mkdir -p /etc/systemd/resolved.conf.d
    printf '[Resolve]\nDNS=1.1.1.1 8.8.8.8 2606:4700:4700::1111\nFallbackDNS=9.9.9.9 8.8.4.4\nDNSSEC=no\nCache=yes\n' \
      > /etc/systemd/resolved.conf.d/90-actos-dns.conf
    [ -n "$CON" ] && nmcli con mod "$CON" ipv4.dns "1.1.1.1 8.8.8.8" ipv4.ignore-auto-dns yes
    ok "Name lookups no longer depend on the router"; CHANGED=1
  fi
else ok "Already set"; fi

say "4/5 2.4 GHz or 5 GHz"
if [ -n "$SSID" ] && [ -n "$CON" ]; then
  BEST5="$(nmcli -t -f SSID,FREQ,SIGNAL device wifi list --rescan yes 2>/dev/null | awk -F: -v s="$SSID" \
           '$1==s { split($2,f," "); if (f[1]+0 >= 4900 && $3+0 > best) best=$3+0 } END { print best+0 }')"
  if [ "${FREQ:-0}" -lt 4900 ] && [ "${BEST5:-0}" -ge 40 ]; then
    info "'$SSID' also has 5 GHz here with signal $BEST5/100."
    [ "$USB3_DISK" = 1 ] && info "5 GHz isn't disturbed by the USB 3 disk the way 2.4 GHz is."
    if ask "Prefer 5 GHz for '$SSID'?"; then
      nmcli con mod "$CON" 802-11-wireless.band a && ok "5 GHz preferred"; CHANGED=1
    fi
  elif [ "${FREQ:-0}" -ge 4900 ]; then ok "Already on 5 GHz"
  else info "No strong 5 GHz signal for '$SSID'; staying on 2.4 GHz"
    [ "$USB3_DISK" = 1 ] && warn "Tip: plug the USB disk into a port on the side away from the Wi-Fi antenna (usually near the screen hinge), or use a short USB extension cable."
  fi
else info "Not connected right now; skipped"; fi

say "5/5 Windows on the same laptop"
info "Windows' 'Fast Startup' leaves the Wi-Fi card half-asleep, so Ubuntu often loses Wi-Fi after Windows was used."
info "In Windows: Control Panel > Power Options > 'Choose what the power buttons do' > untick 'Turn on fast startup'."
info "(This script can't change Windows; it only reminds you once.)"

# ------------------------------------------------------------------ 3. apply
if [ "$CHANGED" = 1 ]; then
  say "Applying"
  systemctl restart systemd-resolved
  systemctl restart NetworkManager
  sleep 6
  timeout 8 getent hosts registry.ollama.ai >/dev/null && ok "Names are found" || warn "Names still not found: wait a few seconds or restart"
  ok "Done. Restart the laptop once so the driver settings take effect."
  info "Undo everything: sudo bash $0 --undo"
elif [ "$MODE" = check ]; then
  say "Check only: nothing was changed. Run without --check to fix."
else
  say "Nothing needed changing."
fi
