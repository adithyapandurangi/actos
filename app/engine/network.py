"""Network watchdog (version 3.5): ActOS notices when the connection breaks, tells you what kind of break it is,
repairs what it can, and restarts interrupted downloads as soon as the connection is back.

States:
  online       names are found and the internet answers
  no_wifi      not connected to any network
  no_dns       connected, the internet answers, but names aren't found (the router's name lookup failing)
  no_internet  connected, but nothing answers (router or provider down)
"""
import shutil
import socket
import subprocess
import time

from .ui import log

CHECK_EVERY = 30          # seconds between checks while online
CHECK_OFFLINE = 10        # and while offline, to notice the return quickly
REPAIR_AFTER = 45         # seconds a problem lasts before ActOS tries to repair it
TELL_AFTER = 120          # seconds before you're told about a break (short blips stay quiet)

MESSAGES = {
    "no_wifi": "The Wi-Fi connection dropped. I'm reconnecting.",
    "no_dns": "The internet works, but the router's name lookup is failing. I've reset it; if this keeps happening, "
              "run the Wi-Fi fix once: sudo bash /opt/actos/wifi-fix.sh",
    "no_internet": "Connected to the Wi-Fi, but the internet isn't answering (router or provider). I keep checking.",
}


def _run(cmd, timeout=15):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None


def wifi_connected():
    if not shutil.which("nmcli"):
        return True  # can't tell; let the other checks decide
    r = _run(["nmcli", "-t", "-f", "TYPE,STATE", "device"], 10)
    if r is None or r.returncode != 0:
        return True
    return any(line.split(":")[1].startswith("connected") for line in r.stdout.splitlines()
               if line.split(":")[0] in ("wifi", "ethernet") and ":" in line)


def internet_answers(timeout=4):
    for host in ("1.1.1.1", "8.8.8.8"):
        try:
            socket.create_connection((host, 443), timeout=timeout).close()
            return True
        except OSError:
            continue
    return False


def names_found(timeout=5):
    old = socket.getdefaulttimeout()
    socket.setdefaulttimeout(timeout)
    try:
        for name in ("registry.ollama.ai", "www.google.com"):
            try:
                socket.getaddrinfo(name, 443)
                return True
            except OSError:
                continue
        return False
    finally:
        socket.setdefaulttimeout(old)


def check():
    if not wifi_connected():
        return "no_wifi"
    if names_found():
        return "online"
    return "no_dns" if internet_answers() else "no_internet"


def repair(state):
    """What ActOS can do without asking: reconnect the Wi-Fi, reset the name lookup.
    Restarting the name service needs admin rights and only runs if you allowed password-free admin commands."""
    done = []
    if state == "no_wifi" and shutil.which("nmcli"):
        _run(["nmcli", "radio", "wifi", "on"])
        r = _run(["nmcli", "-t", "-f", "NAME,TYPE,AUTOCONNECT", "connection", "show"])
        if r is not None:
            for line in r.stdout.splitlines():
                parts = line.split(":")
                if len(parts) >= 3 and parts[1] == "802-11-wireless" and parts[2] == "yes":
                    if (_run(["nmcli", "connection", "up", parts[0]], 40) or subprocess.CompletedProcess([], 1)).returncode == 0:
                        done.append(f"reconnected to {parts[0]}")
                        break
    if state == "no_dns":
        if shutil.which("resolvectl"):
            _run(["resolvectl", "flush-caches"])
            done.append("cleared the name cache")
        if (_run(["sudo", "-n", "systemctl", "restart", "systemd-resolved"]) or subprocess.CompletedProcess([], 1)).returncode == 0:
            done.append("restarted the name lookup")
    if done:
        log("SYSTEM", "Network repair: " + ", ".join(done))
    return done


class Watchdog:
    def __init__(self, notify=None, on_back=None, checker=check, fixer=repair, clock=time.time):
        self.notify, self.on_back = notify, on_back
        self.checker, self.fixer, self.clock = checker, fixer, clock
        self.state, self.since, self.next_check = "online", clock(), 0.0
        self.repaired, self.told, self.history = False, False, []

    def tick(self):
        now = self.clock()
        if now < self.next_check:
            return self.state
        state = self.checker()
        self.next_check = now + (CHECK_EVERY if state == "online" else CHECK_OFFLINE)
        if state != self.state:
            was, lasted = self.state, now - self.since
            log("SYSTEM", f"Network: {was} → {state}" + (f" after {lasted:.0f} s" if was != "online" else ""))
            self.history = (self.history + [(now, state)])[-50:]
            self.state, self.since, self.repaired = state, now, False
            if state == "online":
                if self.told and self.notify:
                    self.notify(f"The connection is back after {lasted / 60:.0f} minute(s). Continuing where I stopped.")
                self.told = False
                if self.on_back:
                    self.on_back(lasted)
            return state
        if state != "online":
            if not self.repaired and now - self.since >= REPAIR_AFTER:
                self.repaired = True
                self.fixer(state)
                self.next_check = now + 5
            if not self.told and now - self.since >= TELL_AFTER:
                self.told = True
                if self.notify:
                    self.notify(MESSAGES.get(state, "The connection is down."))
        return state

    def drops_today(self, now=None):
        now = now or self.clock()
        return sum(1 for t, s in self.history if s != "online" and now - t < 86400)

    def status(self):
        return {"state": self.state, "since": self.since, "drops_today": self.drops_today()}
