"""What makes ActOS an agent that can use the whole computer:

internet    search the web, read pages, open websites, weather
screen      take a screenshot and understand it (vision model, or text recognition as a fallback)
apps        read the open window's buttons and fields, click them, fill them, type and press keys
system      Wi-Fi, Bluetooth, brightness, battery, installing and removing apps, updates, restart and shutdown

6.1: only removing, unsafe downloads, paying and shutting down ask first; installing and updating just happen.
"""
import base64
import html
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

import requests

from engine import brain as engine_brain
from engine.config import CFG, DATA, OS_DIR, env
from engine.tools import CTX, B, I, S, tool
from engine.ui import log

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"}
SHOTS = DATA / "screens"


def admin_prefix():
    """Admin rights: without a password if you allowed that in the installer, otherwise Ubuntu's own password
    dialog (pkexec), which works from the background too."""
    if subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode == 0:
        return ["sudo", "-n"]
    if shutil.which("pkexec"):
        return ["pkexec", "env", "DEBIAN_FRONTEND=noninteractive"]
    return ["sudo", "-n"]


def run(cmd, timeout=30, sudo=False, check=False):
    if sudo:
        cmd = admin_prefix() + cmd
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if check and r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[-300:] or f"{cmd[0]} failed")
    return r


def confirm(question):
    return bool(CTX.confirm and CTX.confirm(question))


# ------------------------------------------------------------------ payments: the one thing ActOS never does (3.7)
def _luhn(digits):
    total, alt = 0, False
    for d in reversed(digits):
        n = int(d) * (2 if alt else 1)
        total += n - 9 if n > 9 else n
        alt = not alt
    return total % 10 == 0


def payment_details_in(text):
    """True when the text holds a real card number (13 to 19 digits with a valid check digit) or an IBAN with a
    valid check number. ActOS never types these, whoever asks."""
    for m in re.finditer(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)", text or ""):
        digits = re.sub(r"\D", "", m.group(0))
        if 13 <= len(digits) <= 19 and _luhn(digits) and len(set(digits)) > 1:
            return True
    for m in re.finditer(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]){11,30}\b", (text or "").upper()):
        iban = m.group(0).replace(" ", "")
        moved = iban[4:] + iban[:4]
        num = "".join(str(int(c, 36)) for c in moved)
        if 15 <= len(iban) <= 34 and int(num) % 97 == 1:
            return True
    return False


NO_PAYMENT = "Not done: ActOS never enters card or bank details. Please type them yourself."


# ------------------------------------------------------------------ internet
def html_text(raw, limit=6000):
    raw = re.sub(r"(?is)<(script|style|nav|header|footer|aside|form|noscript|svg)\b.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</h\d>|</tr>", "\n", raw)
    raw = html.unescape(re.sub(r"<[^>]+>", " ", raw))
    lines = [re.sub(r"\s+", " ", line).strip() for line in raw.splitlines()]
    text = "\n".join(line for line in lines if len(line) > 25 or (line and line[-1:] in ".:?!"))
    return text[:limit]


def search_web(query, count=5):
    """Web search without an account (DuckDuckGo). Returns [(title, url, snippet)]."""
    key = env("BRAVE_KEY", "")
    if key:  # optional: Brave Search API, more reliable
        r = requests.get("https://api.search.brave.com/res/v1/web/search", params={"q": query, "count": count},
                         headers={"X-Subscription-Token": key, "Accept": "application/json"}, timeout=20)
        r.raise_for_status()
        return [(x["title"], x["url"], re.sub("<[^>]+>", "", x.get("description", "")))
                for x in r.json().get("web", {}).get("results", [])[:count]]
    r = requests.post("https://html.duckduckgo.com/html/", data={"q": query}, headers=UA, timeout=20)
    r.raise_for_status()
    results = []
    for m in re.finditer(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>(.*?)(?=<a[^>]+class="result__a"|$)',
                         r.text, re.S):
        href, title, rest = m.group(1), m.group(2), m.group(3)
        if "uddg=" in href:
            href = unquote(parse_qs(urlparse(href).query).get("uddg", [href])[0])
        if href.startswith("//"):
            href = "https:" + href
        if "duckduckgo.com/y.js" in href:  # adverts
            continue
        snip = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', rest, re.S)
        clean = lambda x: html.unescape(re.sub(r"<[^>]+>", "", x)).strip()  # noqa: E731
        results.append((clean(title), href, clean(snip.group(1)) if snip else ""))
        if len(results) >= count:
            break
    return results


NET_WAIT = 60        # 6.5: seconds a search waits for the connection to come back
NET_POLL = 5
NO_INTERNET = "The internet isn't working right now, so I couldn't search. Ask me again when it's back."


def _search_after_outage(query, count, error):
    """6.5 (17 Dec report: "self-signed certificate" during an outage, a router page answered). When the
    connection check says offline, or the certificate fails (a login page or the router answering), say so in
    plain words and try once more when the connection is back, instead of showing the raw error."""
    from engine import network
    from engine.ui import log
    cert = isinstance(error, requests.exceptions.SSLError)
    state = network.check()
    if state == "online" and not cert:
        raise error
    log("SYSTEM", f"Web search: {'certificate refused' if cert else 'no connection'} ({state}); "
                  f"waiting up to {NET_WAIT} s for the internet")
    deadline = time.time() + NET_WAIT
    while time.time() < deadline:
        time.sleep(NET_POLL)
        if network.check() == "online":
            try:
                return search_web(query, count)          # the one retry
            except (requests.exceptions.SSLError, requests.exceptions.ConnectionError):
                pass
            break
    return None


@tool("web_search", "Search the internet. Returns titles, links and short summaries.",
      {"query": S("what to search for"), "count": I("how many results, default 5")}, ["query"])
def t_web_search(query, count=5):
    try:
        results = search_web(query, int(count or 5))
    except (requests.exceptions.SSLError, requests.exceptions.ConnectionError) as e:
        results = _search_after_outage(query, int(count or 5), e)
        if results is None:
            return NO_INTERNET
    if not results:
        return "No results."
    return "\n".join(f"{i}. {t} ({urlparse(u).netloc}): {s[:220]}\n   {u}" for i, (t, u, s) in enumerate(results, 1))


@tool("read_webpage", "Read the text of a web page (an address from web_search or one the user gives).",
      {"url": S("the page address")}, ["url"])
def t_read_webpage(url):
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    r = requests.get(url, headers=UA, timeout=25)
    r.raise_for_status()
    if "pdf" in r.headers.get("Content-Type", ""):
        tmp = DATA / "page.pdf"
        tmp.write_bytes(r.content)
        return run(["pdftotext", "-l", "8", str(tmp), "-"]).stdout[:6000] or "The PDF has no readable text."
    title = re.search(r"(?is)<title>(.*?)</title>", r.text)
    return ((html.unescape(title.group(1).strip()) + "\n\n") if title else "") + html_text(r.text)


@tool("open_website", "Open a website (or a web search) in the browser for the user to see.",
      {"address_or_search": S("web address, or words to search for")}, ["address_or_search"])
def t_open_website(address_or_search):
    target = address_or_search.strip()
    _engine_tools.check_url(target)
    if not re.match(r"^(https?://)?[\w-]+(\.[\w-]+)+(/\S*)?$", target):
        target = "https://duckduckgo.com/?q=" + quote_plus(target)
    elif not target.startswith("http"):
        target = "https://" + target
    from engine.tools import launch
    from engine.host import opener
    launch(opener(target), target)
    return f"Opened {target}"


WEATHER_CODES = {0: "clear sky", 1: "mainly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "fog",
                 51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain", 65: "heavy rain",
                 66: "freezing rain", 67: "freezing rain", 71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains",
                 80: "rain showers", 81: "rain showers", 82: "heavy rain showers", 85: "snow showers", 86: "snow showers",
                 95: "thunderstorm", 96: "thunderstorm with hail", 99: "thunderstorm with hail"}


@tool("weather", "Current weather and the forecast for a place.", {"place": S("city or place")}, ["place"])
def t_weather(place):
    try:  # Open-Meteo: free, no account
        g = requests.get("https://geocoding-api.open-meteo.com/v1/search", params={"name": place, "count": 1}, timeout=15)
        g.raise_for_status()
        loc = (g.json().get("results") or [None])[0]
        if not loc:
            raise RuntimeError(f"I don't know a place called {place}")
        f = requests.get("https://api.open-meteo.com/v1/forecast", timeout=15, params={
            "latitude": loc["latitude"], "longitude": loc["longitude"], "timezone": "auto", "forecast_days": 2,
            "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m",
            "daily": "temperature_2m_min,temperature_2m_max,precipitation_probability_max"})
        f.raise_for_status()
        d = f.json()
        c, day = d["current"], d["daily"]
        parts = [f"Now in {loc['name']}: {WEATHER_CODES.get(c['weather_code'], 'mixed')}, {round(c['temperature_2m'])}°C "
                 f"(feels {round(c['apparent_temperature'])}°C), wind {round(c['wind_speed_10m'])} km/h."]
        for i, label in enumerate(("Today", "Tomorrow")):
            parts.append(f"{label}: {round(day['temperature_2m_min'][i])} to {round(day['temperature_2m_max'][i])}°C, "
                         f"up to {day['precipitation_probability_max'][i]}% chance of rain.")
        return " ".join(parts)
    except RuntimeError:
        raise
    except Exception:  # backup service
        r = requests.get(f"https://wttr.in/{quote_plus(place)}", params={"format": "j1"}, headers=UA, timeout=20)
        r.raise_for_status()
        now = r.json()["current_condition"][0]
        return f"Now in {place}: {now['weatherDesc'][0]['value']}, {now['temp_C']}°C (feels {now['FeelsLikeC']}°C)."


@tool("search_in_browser", "Search the web in Firefox so the user sees it, read the top results, and return what they say "
      "(to answer a question from the web).", {"query": S("what to search for")}, ["query"])
def t_search_in_browser(query):
    from engine.host import opener
    subprocess.Popen(opener("https://duckduckgo.com/?q=" + quote_plus(query)), stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)  # the user watches the search
    results = search_web(query, 5)
    if not results:
        return "Opened the search in the browser, but no results could be read."
    parts = [f"Top results for '{query}':"]
    for i, (title, url, snippet) in enumerate(results, 1):
        parts.append(f"{i}. {title} ({urlparse(url).netloc}): {snippet[:200]}")
    for title, url, _ in results[:2]:  # read the two best pages for details
        try:
            r = requests.get(url, headers=UA, timeout=15)
            r.raise_for_status()
            parts.append(f"\nFrom {urlparse(url).netloc}:\n{html_text(r.text, 1800)}")
        except Exception:
            continue
    return "\n".join(parts)[:7000]


SAFE_FUNCS = {"sqrt": __import__("math").sqrt, "sin": __import__("math").sin, "cos": __import__("math").cos,
              "tan": __import__("math").tan, "log": __import__("math").log10, "ln": __import__("math").log,
              "abs": abs, "round": round, "pi": __import__("math").pi, "e": __import__("math").e}


def safe_eval(expression):
    """Exact arithmetic without running arbitrary code: numbers, + - * / ** %, brackets and a few functions."""
    import ast
    import operator as op
    text = expression.lower().replace("^", "**").replace("×", "*").replace("÷", "/").replace(",", ".")
    text = re.sub(r"(\d+(?:\.\d+)?)\s*% of\s*", r"(\1/100)*", text)  # "15% of 240"
    text = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"(\1/100)", text)
    ops = {ast.Add: op.add, ast.Sub: op.sub, ast.Mult: op.mul, ast.Div: op.truediv, ast.Pow: op.pow,
           ast.Mod: op.mod, ast.USub: op.neg, ast.UAdd: op.pos, ast.FloorDiv: op.floordiv}

    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in ops:
            if isinstance(node.op, ast.Pow) and abs(ev(node.right)) > 1000:
                raise ValueError("exponent too large")
            return ops[type(node.op)](ev(node.left), ev(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in ops:
            return ops[type(node.op)](ev(node.operand))
        if isinstance(node, ast.Name) and node.id in SAFE_FUNCS and not callable(SAFE_FUNCS[node.id]):
            return SAFE_FUNCS[node.id]
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and callable(SAFE_FUNCS.get(node.func.id)):
            return SAFE_FUNCS[node.func.id](*[ev(a) for a in node.args])
        raise ValueError("not a calculation")
    value = ev(ast.parse(text, mode="eval"))
    return round(value, 10) if isinstance(value, float) else value


@tool("calculate", "Calculate exactly (arithmetic, percentages like 15% of 240, sqrt, powers) and show it in the calculator app.",
      {"expression": S("for example (1250 * 1.19) - 15% of 300"), "show": B("also show it in the calculator app")}, ["expression"])
def t_calculate(expression, show=True):
    value = safe_eval(expression)
    if show:
        try:
            calc = next((c for c in ("gnome-calculator", "kcalc", "galculator", "calc") if shutil.which(c)), None)
            if calc:
                subprocess.Popen([calc, "--equation", str(expression)] if calc == "gnome-calculator" else [calc],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        except Exception:
            pass
    return f"{expression} = {value}"


# ------------------------------------------------------------------ the screen
PORTAL = str(OS_DIR / "screen_portal.py") if (OS_DIR / "screen_portal.py").exists() else str(Path(__file__).resolve().parents[1] / "screen_portal.py")
PORTAL_WAIT = 60          # seconds the first screenshot waits for Allow
SCREEN_WAY = DATA / "screen-way.json"
XORG_HINT = ("If screenshots never work, log out, click the gear at the bottom right of the login screen, and pick "
             "“Ubuntu on Xorg”.")


def _note_way(way, detail=""):
    """6.6: which way of seeing the screen works, for Settings and the report."""
    try:
        SCREEN_WAY.write_text(json.dumps({"way": way, "detail": detail, "at": time.strftime("%Y-%m-%d %H:%M")}))
    except OSError:
        pass


def screen_way():
    try:
        return json.loads(SCREEN_WAY.read_text())
    except (OSError, ValueError):
        return {"way": "", "detail": "not tried yet", "at": ""}


def way_words(way=None):
    """6.6: the way of seeing the screen, in words for Settings and the report."""
    w = way if way is not None else screen_way()
    names = {"portal": "through Ubuntu's screenshot permission (asked once)", "gnome-screenshot": "with gnome-screenshot",
             "grim": "with grim", "import": "with ImageMagick", "spectacle": "with Spectacle"}
    if w.get("way") in names:
        return "Works " + names[w["way"]] + (f", last used {w['at']}." if w.get("at") else ".")
    return "Not working yet: " + (w.get("detail") or "not tried yet") + "."


def _portal(path):
    """The desktop portal (6.6): the only way on Ubuntu with Wayland. Asks once, then works."""
    if not Path(PORTAL).exists() or not Path("/usr/bin/python3").exists():
        return None, "no portal helper"
    try:
        r = run(["/usr/bin/python3", PORTAL, str(path), str(PORTAL_WAIT)], timeout=PORTAL_WAIT + 20)
        data = json.loads((r.stdout or "").strip().splitlines()[-1])
    except (subprocess.TimeoutExpired, ValueError, IndexError) as e:
        return None, f"portal helper: {e}"
    if data.get("ok") and path.exists() and path.stat().st_size > 1000:
        return path, ""
    return None, data.get("why", "error") + ": " + str(data.get("error", ""))


def screenshot():
    """Saves a screenshot and returns its path. 6.6: the desktop portal first on Wayland (asked once), then the
    tools that work on X11 and other desktops. Which way worked is kept for Settings and the report."""
    SHOTS.mkdir(parents=True, exist_ok=True)
    path = SHOTS / f"screen-{int(time.time())}.png"
    for old in sorted(SHOTS.glob("screen-*.png"))[:-5]:
        old.unlink(missing_ok=True)
    portal_why = ""
    if os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland" or os.environ.get("WAYLAND_DISPLAY"):
        got, portal_why = _portal(path)
        if got:
            _note_way("portal")
            return got
        if portal_why.startswith("timeout"):
            _note_way("", "waiting for Allow")
            raise RuntimeError("I asked Ubuntu for a screenshot. Please click Allow in the window that came up "
                               "(it's asked only once), then ask me again.")
        if portal_why.startswith("denied"):
            _note_way("", "screenshots not allowed")
            raise RuntimeError("Ubuntu said no to the screenshot. Ask me again and click Allow. " + XORG_HINT)
    attempts = [["gnome-screenshot", "-f", str(path)], ["grim", str(path)], ["import", "-window", "root", str(path)],
                ["spectacle", "-b", "-n", "-o", str(path)]]
    for cmd in attempts:
        if shutil.which(cmd[0]):
            try:
                run(cmd, timeout=20)
            except subprocess.TimeoutExpired:
                continue
            if path.exists() and path.stat().st_size > 1000:
                _note_way(cmd[0])
                return path
    _note_way("", portal_why or "no screenshot tool worked")
    raise RuntimeError("I can't take screenshots here. " + XORG_HINT)


def _sees(model):
    try:
        r = requests.post(CFG["ollama_url"] + "/api/show", json={"model": model}, timeout=10)
        return r.ok and "vision" in r.json().get("capabilities", [])
    except Exception:
        return False


def vision_model():
    """The local brain that can look at images: the main one if it can (Qwen3.5), otherwise the small
    Vision brain if it's installed (version 28, so a big brain like gpt-oss can still answer about the screen)."""
    for model in (CFG["local_model"], CFG.get("large_model") or "", env("VISION_MODEL", "qwen3.5:4b")):
        if not model:
            continue
        if _sees(model):
            return model
    return None


def local_vision():
    return vision_model() is not None


def ocr(path):
    return run(["tesseract", str(path), "-", "-l", env("OCR_LANG", "deu+eng")], timeout=60).stdout.strip()


@tool("look_at_screen", "Look at the screen and answer a question about it (what's open, an error message, what a page says).",
      {"question": S("what to find out, default: what's on the screen")})
def t_look_at_screen(question="What is on the screen?"):
    question = question or "What is on the screen?"
    path = screenshot()
    seer = vision_model()
    if seer:
        data = base64.b64encode(path.read_bytes()).decode()
        r = requests.post(CFG["ollama_url"] + "/api/chat", timeout=180, json={
            "model": seer, "stream": False, "think": False,
            "messages": [{"role": "user", "content": f"This is a screenshot of the user's screen. {question} "
                                                      "Answer in one or two short sentences.", "images": [data]}]})
        r.raise_for_status()
        return engine_brain.strip_thinking(r.json()["message"]["content"])
    from engine import cloud
    if cloud.configured() and (cloud.mode() == "auto" or confirm("Send a screenshot to the cloud brain to answer this?")):
        try:
            answer = cloud.CloudBrain().look(str(path), question)
            if answer:
                return answer
        except Exception as e:  # the free model may not see images: read the text instead
            log("CLOUD", f"screen question: {e}")
    text = ocr(path)
    return ("Text on the screen:\n" + text[:3000]) if text else "I couldn't read anything on the screen."


@tool("read_screen_text", "Read all the text currently visible on the screen (text recognition, stays on this laptop).")
def t_read_screen_text():
    text = ocr(screenshot())
    return text[:4000] or "No readable text on the screen."


# ------------------------------------------------------------------ apps: buttons, fields, keys
HELPER = str(OS_DIR / "atspi_helper.py") if (OS_DIR / "atspi_helper.py").exists() else str(Path(__file__).resolve().parents[1] / "atspi_helper.py")


def atspi(*args):
    """Ask the accessibility helper (runs with the system Python, which has the accessibility library)."""
    r = run(["/usr/bin/python3", HELPER, *args], timeout=30)
    try:
        data = json.loads(r.stdout or "{}")
    except ValueError:
        raise RuntimeError((r.stderr or r.stdout or "accessibility helper failed").strip()[-200:])
    if data.get("error"):
        raise RuntimeError(data["error"])
    return data


@tool("see_window", "List the buttons, fields, links and menus of the window in front, so they can be clicked or filled.")
def t_see_window():
    data = atspi("list")
    items = data.get("items", [])
    if not items:
        return f"{data.get('window', 'The window')} has no readable controls."
    return f"Window: {data.get('window', '?')}\n" + "\n".join(f"- {i['role']}: {i['name']}" for i in items[:60])


def elements():
    """6.7: the controls of the window in front with their places, numbered from 1 (the same numbers the brain
    sees, so "click 3" means the third one)."""
    data = atspi("elements")
    items = data.get("items", [])
    for n, item in enumerate(items, 1):
        item["n"] = n
    return data


def _place(item):
    box = item.get("screen") or item.get("box")
    if not box:
        return "place unknown"
    where = "on the screen" if item.get("screen") else "in the window"
    return f"at {box[0] + box[2] // 2},{box[1] + box[3] // 2} {where}"


@tool("screen_elements", "List the buttons, fields, links and tabs of the window in front, numbered, with where they "
      "are. Use it before clicking or typing in an app, instead of a screenshot.")
def t_screen_elements():
    data = elements()
    items = data.get("items", [])
    title = data.get("window", "The window")
    if not items:
        return f"{title} has no readable controls. Try look_at_screen."
    lines = [f"{i['n']}. {i['role']} “{i['name']}” {_place(i)}" for i in items[:80]]
    more = f"\n… and {len(items) - 80} more" if len(items) > 80 else ""
    return f"Window: {title}" + (f" ({data['app']})" if data.get("app") else "") + "\n" + "\n".join(lines) + more


@tool("click", "Click a button, link, menu item or checkbox in the window in front, by its name.",
      {"name": S("the visible name of what to click")}, ["name"])
def t_click(name):
    if NEVER_CLICK.search(name or ""):   # rule 1, also on the desktop (6.8)
        return f"Not done: ActOS never pays or orders. Please click “{name}” yourself."
    return atspi("click", name)["result"]


# ------------------------------------------------------------------ 6.8 (task 5.3): acting on the screen
LEFT_CLICK = "0xC0"         # ydotool 1.0: left button down and up
VISION_TIMEOUT = 120


def _find(items, wanted):
    """The control called wanted, or number wanted from screen_elements."""
    w = str(wanted or "").strip()
    if w.isdigit():
        n = int(w)
        return next((i for i in items if i.get("n") == n), None)
    lw = w.lower()
    for test in (lambda n: n == lw, lambda n: n.startswith(lw), lambda n: lw in n):
        found = [i for i in items if test(i.get("name", "").lower())]
        if found:
            return found[0]
    return None


def click_at(x, y):
    """Move the pointer to a place on the screen and click there (ydotool)."""
    ydotool("mousemove", "-a", "-x", str(int(x)), "-y", str(int(y)))
    ydotool("click", LEFT_CLICK)


def vision_spot(what):
    """When the window has no readable controls: a screenshot and the local vision brain find the spot. The
    picture never leaves this computer. Returns (x, y) on the screen, or None."""
    seer = vision_model()
    if not seer:
        return None
    path = screenshot()
    data = base64.b64encode(path.read_bytes()).decode()
    size = ""
    try:
        from struct import unpack
        head = path.read_bytes()[:24]
        if head[:4] == b"\x89PNG":
            w, h = unpack(">II", head[16:24])
            size = f" The picture is {w} x {h} pixels."
    except Exception:
        pass
    r = requests.post(CFG["ollama_url"] + "/api/chat", timeout=VISION_TIMEOUT, json={
        "model": seer, "stream": False, "think": False, "format": "json",
        "messages": [{"role": "user", "images": [data], "content":
                      f"This is a screenshot.{size} Where is “{what}”? Answer only with JSON: "
                      '{"found": true, "x": <pixels from the left>, "y": <pixels from the top>} '
                      'or {"found": false}.'}]})
    r.raise_for_status()
    try:
        answer = json.loads(engine_brain.strip_thinking(r.json()["message"]["content"]))
    except ValueError:
        return None
    if answer.get("found") and isinstance(answer.get("x"), (int, float)) and isinstance(answer.get("y"), (int, float)):
        return int(answer["x"]), int(answer["y"])
    return None


@tool("click_element", "Click a button, link, tab or field in the window in front, by its name or by its number "
      "from screen_elements. Uses the app's own click first, then the mouse.",
      {"name": S("the visible name, or the number from screen_elements")}, ["name"])
def t_click_element(name):
    name = str(name or "").strip()
    if NEVER_CLICK.search(name):
        return f"Not done: ActOS never pays or orders. Please click “{name}” yourself."
    try:
        items = elements().get("items", [])
    except RuntimeError:
        items = []
    item = _find(items, name)
    if item is not None and NEVER_CLICK.search(item.get("name", "")):
        return f"Not done: ActOS never pays or orders. Please click “{item['name']}” yourself."
    if item is not None:
        try:   # the app's own click: needs no place on the screen (works on Wayland)
            return atspi("click", item["name"])["result"]
        except RuntimeError as e:
            log("TOOL", f"click_element: the app's own click didn't work ({e}), using the mouse")
        if item.get("screen"):
            box = item["screen"]
            click_at(box[0] + box[2] // 2, box[1] + box[3] // 2)
            return f"Clicked {item['name']} (with the mouse)"
    spot = vision_spot(item["name"] if item else name)
    if spot:
        click_at(*spot)
        return f"Clicked “{name}” at {spot[0]},{spot[1]} (found on a screenshot)"
    if not items:
        return f"I can't read this window and couldn't find “{name}” on the screen."
    return f"There's no “{name}” in this window. Use screen_elements to see what's there."


@tool("type_into", "Type text into a field of the window in front, by its name or number from screen_elements "
      "(empty for the field that has focus).",
      {"field": S("the field's name or number, empty for the focused field"), "text": S("what to type")}, ["text"])
def t_type_into(text, field=""):
    if payment_details_in(text):
        return NO_PAYMENT
    field = str(field or "").strip()
    target = field
    if field.isdigit():
        item = _find(elements().get("items", []), field)
        if item is None:
            return f"There's no field number {field}. Use screen_elements to see what's there."
        target = item["name"]
    try:
        return atspi("fill", target, text)["result"]
    except RuntimeError as e:
        log("TOOL", f"type_into: the field can't be filled directly ({e}), clicking it and typing")
    if target:
        clicked = t_click_element(target)
        if not clicked.startswith("Clicked"):
            return clicked
    return t_type_text(text)


# ------------------------------------------------------------------ 6.9 (task 5.4): the loop
SCREEN_STEPS = 20
SCREEN_STEP_SCHEMA = {"type": "object", "properties": {
    "action": {"type": "string", "enum": ["click", "type", "press", "scroll", "open_app", "done", "stuck"]},
    "target": {"type": "string"}, "text": {"type": "string"}, "why": {"type": "string"}},
    "required": ["action", "why"]}
SCREEN_PROMPT = """You control the user's screen one step at a time to reach a goal.
You see the window in front as a numbered list of its controls (or a description of a screenshot).
Choose exactly ONE next step and reply with JSON only:
- {"action": "click", "target": "<name or number from the list>", "why": "..."}
- {"action": "type", "target": "<field name or number, empty for the focused field>", "text": "<what to type>", "why": "..."}
- {"action": "press", "text": "<keys, like enter or ctrl+s>", "why": "..."}
- {"action": "scroll", "target": "up" or "down", "why": "..."}
- {"action": "open_app", "target": "<app name>", "why": "..."}
- {"action": "done", "why": "<what was achieved, one short sentence>"} when the goal is reached
- {"action": "stuck", "why": "<what is in the way>"} when you can't go on.
Never pay, order, buy, check out or enter card or bank details: if the goal needs that, answer "stuck".
Check what the last step changed before choosing the next one."""


def _look():
    """What is on the screen now, as text: the window's controls, or a description of a screenshot."""
    try:
        text = t_screen_elements()
        if "has no readable controls" not in text:
            return text
    except RuntimeError as e:
        text = f"(the window can't be read: {e})"
    try:
        return text + "\nScreenshot: " + t_look_at_screen("Describe the window in front: its title, buttons, fields "
                                                         "and anything selected, briefly.")
    except Exception as e:
        return text + f"\n(no screenshot either: {e})"


def _screen_brain():
    """The local brain only (rule 5: a confidential window is never sent to a cloud brain; the loop never is)."""
    return engine_brain.Ollama(CFG.get("large_model") or CFG["local_model"])


def _stopped():
    return CTX.stop is not None and CTX.stop.is_set()


STEP_TOOLS = {"click": ("click_element", lambda s: {"name": s.get("target", "")}),
              "type": ("type_into", lambda s: {"field": s.get("target", ""), "text": s.get("text", "")}),
              "press": ("press_keys", lambda s: {"keys": s.get("text") or s.get("target", "")}),
              "scroll": ("scroll", lambda s: {"direction": s.get("target") or s.get("text") or "down"}),
              "open_app": ("open_app", lambda s: {"name": s.get("target", "")})}


@tool("do_on_screen", "Do a job in the apps on the screen step by step, like a person with mouse and keyboard: "
      "look, do one step, look again, up to 20 steps (for example 'open the text editor and write hello'). Uses "
      "the local brain only.",
      {"goal": S("what to achieve on the screen, in the user's words")}, ["goal"])
def t_do_on_screen(goal):
    from engine.tools import run_tool
    brain, history, records = _screen_brain(), [], []
    before = _look()
    for n in range(1, SCREEN_STEPS + 1):
        if _stopped():
            return f"Stopped after {n - 1} step(s), as you asked."
        user = (f"Goal: {goal}\n\nSteps so far:\n" + ("\n".join(history) or "(none)") +
                f"\n\nThe screen now:\n{before[:6000]}")
        try:
            step = brain.json(SCREEN_PROMPT, user, SCREEN_STEP_SCHEMA, num_predict=300)
        except Exception as e:
            return f"I couldn't decide the next step on the screen ({e}). Done so far: {n - 1} step(s)."
        if _stopped():   # Stop pressed while the brain was choosing: the step is not done
            return f"Stopped after {n - 1} step(s), as you asked."
        action, why = step.get("action", "stuck"), str(step.get("why", "")).strip()
        log("SCREEN", f"Step {n}: {action} {step.get('target', '') or step.get('text', '')} ({why})")
        if action == "done":
            return why or f"Done in {n - 1} step(s)."
        if action not in STEP_TOOLS:
            return f"I stopped on the screen: {why or 'I could not go on'}."
        name, make = STEP_TOOLS[action]
        out, failed = run_tool(name, make(step), records)
        if _stopped():
            return f"Stopped after {n} step(s), as you asked."
        after = _look()
        changed = "the screen changed" if after != before else "nothing on the screen changed"
        history.append(f"{n}. {action} {step.get('target', '')} {step.get('text', '')}".rstrip()
                       + f" -> {'failed: ' if failed else ''}{str(out)[:160]}; {changed}")
        if str(out).startswith("Not done: ActOS never pays"):
            return str(out)
        before = after
    return f"I did {SCREEN_STEPS} steps and the goal isn't reached yet. Steps: " + "; ".join(h.split(' -> ')[0] for h in history[-5:])


@tool("scroll", "Scroll the window under the mouse up or down.",
      {"direction": S("up or down"), "amount": I("how far, 1 to 20 steps, default 5")}, ["direction"])
def t_scroll(direction, amount=5):
    steps = max(1, min(20, int(amount or 5)))
    d = str(direction or "").lower().strip()
    if d not in ("up", "down"):
        return "Say up or down."
    ydotool("mousemove", "-w", "--", "0", str(steps if d == "up" else -steps))
    return f"Scrolled {d} {steps} steps"


@tool("fill_field", "Type text into a field of the window in front (a search box, a form field).",
      {"field": S("the field's name or label, empty for the field that has focus"), "text": S("what to enter")}, ["text"])
def t_fill_field(text, field=""):
    return atspi("fill", field or "", text)["result"]


KEYCODES = {"ctrl": 29, "control": 29, "shift": 42, "alt": 56, "super": 125, "win": 125, "meta": 125, "enter": 28,
            "return": 28, "tab": 15, "esc": 1, "escape": 1, "space": 57, "backspace": 14, "delete": 111, "del": 111,
            "insert": 110, "capslock": 58, "up": 103, "down": 108, "left": 105, "right": 106, "home": 102, "end": 107,
            "pageup": 104, "pagedown": 109}
KEYCODES.update({c: code for c, code in zip("1234567890", range(2, 12))})
KEYCODES.update({c: code for c, code in zip("qwertyuiop", range(16, 26))})
KEYCODES.update({c: code for c, code in zip("asdfghjkl", range(30, 39))})
KEYCODES.update({c: code for c, code in zip("zxcvbnm", range(44, 51))})
KEYCODES.update({f"f{n}": code for n, code in zip(range(1, 11), range(59, 69))})
KEYCODES.update({"f11": 87, "f12": 88})
# Ubuntu 24.04's ydotool (0.1.8) takes key names, not codes. Only these names were checked to press the right key:
# others silently press a letter instead ("return" presses R, "escape" E, "space" S), so they're translated or refused.
OLD_NAMES = {"ctrl": "ctrl", "control": "ctrl", "shift": "shift", "alt": "alt", "super": "super", "win": "super",
             "meta": "super", "enter": "enter", "return": "enter", "tab": "tab", "esc": "esc", "escape": "esc",
             "backspace": "backspace", "delete": "delete", "del": "delete", "insert": "insert", "capslock": "capslock",
             "up": "up", "down": "down", "left": "left", "right": "right", "home": "home", "end": "end",
             "pageup": "pageup", "pagedown": "pagedown"}
OLD_NAMES.update({c: c for c in "abcdefghijklmnopqrstuvwxyz0123456789"})
OLD_NAMES.update({f"f{n}": f"f{n}" for n in range(1, 13)})
_KEYBOARD = {}


def ydotool_socket():
    try:
        return Path("/etc/actos/ydotool-socket").read_text().strip() or "/run/ydotool.sock"   # written by the installer
    except OSError:
        return env("YDOTOOL_SOCKET", "/run/ydotool.sock")


def ydotool_old():
    """True for ydotool 0.1.8 (Ubuntu 24.04), which names keys; 1.0 and newer use key codes."""
    if "old" not in _KEYBOARD:
        try:
            r = subprocess.run(["ydotool", "--help"], capture_output=True, text=True, timeout=5)
            _KEYBOARD["old"] = "recorder" in (r.stdout + r.stderr)
        except (OSError, subprocess.TimeoutExpired):
            _KEYBOARD["old"] = False
    return _KEYBOARD["old"]


def ydotool(*args, stdin=None):
    if not shutil.which("ydotool"):
        raise RuntimeError("keyboard control isn't installed yet (ydotool): update ActOS once from Settings")
    env_ = dict(os.environ, YDOTOOL_SOCKET=ydotool_socket())
    r = subprocess.run(["ydotool", *args], input=stdin, capture_output=True, text=True, timeout=60, env=env_)
    if r.returncode != 0:  # without the background service, ydotool can still work as administrator
        r2 = subprocess.run(["sudo", "-n", "ydotool", *args], input=stdin, capture_output=True, text=True, timeout=60)
        if r2.returncode == 0:
            return
        raise RuntimeError("keyboard control isn't working: its background service (ydotoold) isn't running. "
                           "It starts with the computer after the ActOS update; right now: sudo systemctl restart ydotoold")


def us_layout():
    """True when the keyboard layout is US English. ydotool types as if it were; on any other layout (German QWERTZ,
    for example) y and z or symbols come out wrong, so ActOS pastes instead."""
    if time.time() - _KEYBOARD.get("layout_at", 0) > 60:
        _KEYBOARD["layout_at"] = time.time()
        layout = ""
        for key in ("mru-sources", "sources"):
            try:
                out = subprocess.run(["gsettings", "get", "org.gnome.desktop.input-sources", key],
                                     capture_output=True, text=True, timeout=5).stdout
            except (OSError, subprocess.TimeoutExpired):
                out = ""
            m = re.search(r"\('xkb', '([^']+)'\)", out)
            if m:
                layout = m.group(1)
                break
        _KEYBOARD["us"] = layout == "" or layout.split("+")[0] == "us"
    return _KEYBOARD["us"]


def set_clipboard(text):
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy"):
        cmd = ["wl-copy"]
    elif shutil.which("xclip"):
        cmd = ["xclip", "-selection", "clipboard"]
    else:
        raise RuntimeError("the clipboard tool is missing (wl-clipboard): update ActOS once from Settings")
    # wl-copy stays in the background to hand the text over, so nothing may wait for its output
    subprocess.run(cmd, input=text.encode(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, check=True)


def press(names):
    """Press a key combination given as names, like ["ctrl", "v"]."""
    names = [n.strip().lower() for n in names if n.strip()]
    if ydotool_old():
        if names == ["space"]:
            return ydotool("type", "--file", "-", stdin=" ")
        unknown = [n for n in names if n not in OLD_NAMES]
        if unknown:
            raise RuntimeError(f"this keyboard control can't press {', '.join(unknown)}")
        return ydotool("key", "+".join(OLD_NAMES[n] for n in names))
    codes = [KEYCODES.get(n) for n in names]
    if None in codes:
        raise RuntimeError(f"unknown key in '{'+'.join(names)}'")
    ydotool("key", *[f"{c}:1" for c in codes], *[f"{c}:0" for c in reversed(codes)])


def paste(text, terminal=False):
    set_clipboard(text)
    time.sleep(0.3)   # let the clipboard settle before pasting
    press(["ctrl", "shift", "v"] if terminal else ["ctrl", "v"])


@tool("type_text", "Type text with the keyboard into whatever has focus (any language; long text is pasted).",
      {"text": S("text to type"), "terminal": B("true when typing into a terminal window")}, ["text"])
def t_type_text(text, terminal=False):
    if payment_details_in(text):
        return NO_PAYMENT
    if any(ord(c) > 126 for c in text) or len(text) > 300 or not us_layout():
        paste(text, bool(terminal))   # ydotool can only type US-keyboard characters
        return f"Typed {len(text)} characters (pasted)"
    ydotool("type", "--file", "-", stdin=text)
    return f"Typed {len(text)} characters"


@tool("press_keys", "Press a key or a shortcut, like enter, ctrl+c, alt+tab, ctrl+shift+t.", {"keys": S("for example ctrl+s")}, ["keys"])
def t_press_keys(keys):
    names = [k.strip().lower() for k in keys.replace(" ", "+").split("+") if k.strip()]
    if not names:
        raise RuntimeError("no key given")
    press(names)
    return f"Pressed {keys}"


# ------------------------------------------------------------------ the system
@tool("wifi", "Wi-Fi: show networks, connect, turn on or off.",
      {"action": S("list, connect, on, off or status"), "network": S("network name, to connect"),
       "password": S("network password, to connect")}, ["action"])
def t_wifi(action, network="", password=""):
    action = action.lower()
    if action == "list":
        out = run(["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL", "device", "wifi", "list", "--rescan", "yes"], timeout=40).stdout
        nets = [l.split(":") for l in out.splitlines() if l.strip(":")]
        return "\n".join(f"{'* ' if n[0] == '*' else ''}{n[1]} ({n[2]}%)" for n in nets[:15] if len(n) >= 3 and n[1]) or "No networks found."
    if action in ("on", "off"):
        run(["nmcli", "radio", "wifi", action], check=True)
        return f"Wi-Fi {action}"
    if action == "connect":
        cmd = ["nmcli", "device", "wifi", "connect", network] + (["password", password] if password else [])
        run(cmd, timeout=60, check=True)
        return f"Connected to {network}"
    out = run(["nmcli", "-t", "-f", "NAME,TYPE", "connection", "show", "--active"]).stdout
    return "Connected: " + ", ".join(l.split(":")[0] for l in out.splitlines() if l) if out.strip() else "Not connected."


@tool("bluetooth", "Bluetooth: on, off, list devices, or connect a paired device.",
      {"action": S("on, off, list or connect"), "device": S("device name, to connect")}, ["action"])
def t_bluetooth(action, device=""):
    action = action.lower()
    if action in ("on", "off"):
        run(["bluetoothctl", "power", action], check=True)
        return f"Bluetooth {action}"
    out = run(["bluetoothctl", "devices"]).stdout
    devices = [l.split(" ", 2) for l in out.splitlines() if l.startswith("Device")]
    if action == "connect":
        match = next((d for d in devices if len(d) == 3 and device.lower() in d[2].lower()), None)
        if not match:
            raise RuntimeError(f"no paired device called {device}")
        run(["bluetoothctl", "connect", match[1]], timeout=30, check=True)
        return f"Connected {match[2]}"
    return "\n".join(d[2] for d in devices if len(d) == 3) or "No paired devices."


@tool("brightness", "Set the screen brightness in percent.", {"percent": I("0 to 100")}, ["percent"])
def t_brightness(percent):
    percent = max(5, min(100, int(percent)))
    if shutil.which("brightnessctl"):
        run(["brightnessctl", "set", f"{percent}%"], check=True)
    else:
        run(["gdbus", "call", "--session", "--dest", "org.gnome.SettingsDaemon.Power", "--object-path",
             "/org/gnome/SettingsDaemon/Power", "--method", "org.freedesktop.DBus.Properties.Set",
             "org.gnome.SettingsDaemon.Power.Screen", "Brightness", f"<int32 {percent}>"], check=True)
    return f"Brightness {percent}%"


@tool("battery", "Battery level and whether it's charging.")
def t_battery():
    for bat in Path("/sys/class/power_supply").glob("BAT*"):
        cap = (bat / "capacity").read_text().strip()
        status = (bat / "status").read_text().strip().lower()
        return f"Battery {cap}%, {status}"
    return "No battery found (plugged in)."


@tool("install_app", "Install an application (asks first).", {"name": S("app name, like vlc or gimp")}, ["name"])
def t_install_app(name):
    clean = re.sub(r"[^\w.+-]", "", name.lower())
    if not confirm(f"Install {clean}?"):
        return "Cancelled."
    return install_by_name(name)


def install_by_name(name):
    """Ubuntu's app sources: apt, then snap, then Flathub. Raises if none has it."""
    name = re.sub(r"[^\w.+-]", "", name.lower().replace(" ", "-"))
    r = run(["apt-get", "install", "-y", name], timeout=900, sudo=True)
    if r.returncode == 0:
        return f"Installed {name}"
    r = run(["snap", "install", name], timeout=900, sudo=True)
    if r.returncode == 0:
        return f"Installed {name}"
    if shutil.which("flatpak"):  # many desktop apps live on Flathub
        found = run(["flatpak", "search", "--columns=application", name], timeout=60).stdout.split()
        if found:
            r = run(["flatpak", "install", "-y", "--noninteractive", "flathub", found[0]], timeout=1800, sudo=True)
            if r.returncode == 0:
                return f"Installed {name} ({found[0]})"
    if r.returncode == 126 or "dismissed" in (r.stderr or "").lower():
        raise RuntimeError("the password dialog was closed, so nothing was installed")
    raise RuntimeError(f"couldn't find or install {name}")


@tool("remove_app", "Uninstall an application (asks first).", {"name": S("app name")}, ["name"])
def t_remove_app(name):
    name = re.sub(r"[^\w.+-]", "", name.lower())
    if re.search(r"actos|ollama|gnome|ubuntu|systemd|python|linux|grub|sudo", name):
        raise RuntimeError("that is part of the system and stays installed")
    if not confirm(f"Uninstall {name}?"):
        return "Cancelled."
    r = run(["apt-get", "remove", "-y", name], timeout=600, sudo=True)
    if r.returncode != 0:
        r = run(["snap", "remove", name], timeout=600, sudo=True)
    if r.returncode != 0:
        raise RuntimeError(f"{name} isn't installed")
    return f"Removed {name}"


@tool("update_system", "Install Ubuntu's security and software updates (asks first).")
def t_update_system():
    if not confirm("Install all system updates now? It can take a while."):
        return "Cancelled."
    run(["apt-get", "update"], timeout=600, sudo=True, check=True)
    r = run(["apt-get", "-y", "upgrade"], timeout=3600, sudo=True, check=True)
    count = len(re.findall(r"^Setting up ", r.stdout, re.M))
    restart = Path("/var/run/reboot-required").exists()
    return f"Updated {count} packages." + (" A restart is needed." if restart else "")


@tool("power", "Restart, shut down or put the laptop to sleep (asks first).", {"action": S("restart, shutdown or sleep")}, ["action"])
def t_power(action):
    action = action.lower()
    commands = {"restart": "reboot", "reboot": "reboot", "shutdown": "poweroff", "shut down": "poweroff",
                "sleep": "suspend", "suspend": "suspend"}
    if action not in commands:
        raise RuntimeError("say restart, shut down or sleep")
    if not confirm(f"{action.capitalize()} now?"):
        return "Cancelled."
    subprocess.Popen(["bash", "-c", f"sleep 3; systemctl {commands[action]}"], start_new_session=True)
    return f"{action.capitalize()} in a few seconds."


engine_brain.EXTRA_ACT_RULES += [
    "For anything current (news, prices, opening hours, facts you don't know), use web_search, then read_webpage for details.",
    "To use an app: screen_elements (or see_window) lists its buttons and fields, then click or fill_field; type_text and press_keys work everywhere.",
    "When the user asks about the screen or something they see, use look_at_screen.",
    # 7.1: "open the text editor and write hello" saved a file in Documents and said it wrote in the editor
    "To write in an app the user named (\"open the text editor and write hello\"): open_app, then press_keys "
    "ctrl+n for a new empty document (never type into a document that is already open unless the user names "
    "it), then type_text. Use write_file only when the user asks for a file. Say what you really did.",
    "For any arithmetic, use calculate: never compute numbers yourself. To answer from the web while the user "
    "watches, use search_in_browser.",
]
engine_brain.EXTRA_ROUTER_EXAMPLES += [
    '"what\'s the weather in Munich" -> {"mode":"act"}',
    '"search the web for cheap flights to Delhi" -> {"mode":"act"}',
    '"what does this error on my screen mean" -> {"mode":"act"}',
    '"click the send button" -> {"mode":"act"}',
    '"turn on bluetooth" -> {"mode":"act"}',
    '"find the cheapest train to Berlin tomorrow and open it in the browser" -> {"mode":"plan"}',
]

__all__ = ["search_web", "screenshot", "html_text", "B"]


# ------------------------------------------------------------------ ActOS's own browser (version 28)
from engine.browser import BROWSER, available as _browser_ok  # noqa: E402
from engine import tools as _engine_tools  # noqa: E402

NEVER_CLICK = re.compile(r"\b(pay|pay now|buy now|place order|complete purchase|checkout|confirm payment|"
                         r"bezahlen|jetzt kaufen|zahlungspflichtig|kaufen|bestellung abschicken|send money|transfer)\b", re.I)


def _need_browser():
    if not _browser_ok():
        raise RuntimeError("The browser part isn't installed yet. Run the ActOS installer once more to add it.")


@tool("browser_open", "Open a website in ActOS's own browser window, which ActOS can then read, click and type in. "
      "Sign-ins are kept. Use this (not open_website) when you need to work on the site.",
      {"url": S("web address, like gmail.com or https://...")}, ["url"])
def t_browser_open(url):
    _engine_tools.check_url(url)   # 4.2: never file:// or a script
    _need_browser()
    return BROWSER.go(url)


@tool("browser_read", "Read the page open in ActOS's browser: its text and the buttons, links and fields on it.")
def t_browser_read():
    _need_browser()
    return BROWSER.read()


@tool("browser_click", "Click a link or button in ActOS's browser by its visible text.",
      {"text": S("the visible text of the link or button")}, ["text"])
def t_browser_click(text):
    _need_browser()
    if NEVER_CLICK.search(text):
        return f"Not done: ActOS never pays or orders. Please click “{text}” yourself."
    if not confirm(f"Click “{text}” on the website?"):
        return "The user did not approve this click."
    return BROWSER.click(text)


@tool("browser_type", "Type text into a field on the page in ActOS's browser (found by its label or placeholder), "
      "optionally pressing Enter.",
      {"field": S("the field's label or placeholder, like Search or Email"), "text": S("what to type"),
       "submit": B("press Enter afterwards")}, ["field", "text"])
def t_browser_type(field, text, submit=False):
    _need_browser()
    if re.search(r"\b(card|kreditkarte|iban|cvc|cvv|tan|pin)\b", field, re.I) or payment_details_in(text):
        return "Not done: ActOS never enters payment details. Please type them yourself."
    if not confirm(f"Type into “{field}” on the website?"):
        return "The user did not approve typing there."
    return BROWSER.type(field, text, bool(submit))


@tool("browser_press", "Press a key in ActOS's browser, like Enter, Tab, Escape, PageDown or Control+F.",
      {"keys": S("the key or combination")}, ["keys"])
def t_browser_press(keys):
    _need_browser()
    return BROWSER.press(keys)


_engine_tools.READS_OUTSIDE["browser_read"] = "a web page"
_engine_tools.GUARDED.update({"browser_click", "browser_type"})
_engine_tools.TOOL_GROUPS.append((re.compile(r"\b(browser|website|web site|site|page|online|log ?in|sign ?in|form|"
                                             r"gmail|amazon|portal|webseite|seite|formular)\b", re.I),
                                  ["browser_open", "browser_read", "browser_click", "browser_type", "browser_press"]))
