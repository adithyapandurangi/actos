"""Test setup: ActOS reads its settings when modules are imported, so they are set here first.
Run from the actos-os folder with:  python -m pytest tests"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("OS_ENV_PREFIX", "ACT")
os.environ["ACT_DATA"] = tempfile.mkdtemp(prefix="actos-test-")
os.environ["ACT_LANGUAGE"] = "en"
os.environ["ACT_MEM_GUARD"] = "0"   # 4.2: older tests use fake brains; test_v42.py switches the guard on itself
os.environ["ACT_DAY_START"] = "08:00"
os.environ["ACT_DAY_END"] = "20:00"
# 5.6: the confidential project, work names and speech words are settings; the tests use one example project
os.environ["ACT_CONFIDENTIAL_WORDS"] = "Falcon, Globex"
os.environ["ACT_CONFIDENTIAL_DIRS"] = "~/.falcon-studio, ~/Downloads/falcon-studio"
os.environ["ACT_WORK_WORDS"] = "Falcon, Globex"
os.environ["ACT_STT_WORDS"] = "Falcon Studio, Falcon, Inkling, CFD, OpenFOAM, greenhouse, LEDs, micromoles, Stadtwerke"
os.environ["ACT_STT_SENTENCE"] = ("Okay Nova, open ActOS and Falcon Studio, ask Claude Code or Antigravity, run the CFD in "
                                  "OpenFOAM, use Inkling or Qwen in Ollama, and check the greenhouse LEDs in micromoles.")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

# 3.8: tests never write the real shared brains file in ~/.config
from actos import settings as _settings  # noqa: E402
_settings.SHARED_FILE = Path(os.environ["ACT_DATA"]) / "local-brains.json"


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _unsigned_updates_ok(request, monkeypatch):
    """4.2: updates need a release signature. Older tests build plain zips, so the check says yes for them;
    tests/test_v42_security.py tests the real check."""
    if "security" in request.node.module.__name__:
        return
    from actos import releasesig
    monkeypatch.setattr(releasesig, "verify", lambda *a, **k: (True, ""))


@pytest.fixture(autouse=True)
def _door_open(request, monkeypatch):
    """4.3: every email first passes the door (one brain question). Older tests use fake brains without it, so the
    door lets their emails through; tests/test_v43.py tests the real door."""
    if request.node.module.__name__.endswith("test_v43"):
        return
    from actos import core
    gate = {"sender": "person", "about_event": False, "must_act": True, "reason": "person_waiting", "evidence": ""}
    monkeypatch.setattr(core, "gate_mail", lambda llm, context, cloud=None: (gate, "local"))


@pytest.fixture(autouse=True)
def _no_real_tailscale(monkeypatch):
    """4.5: tests never run the real tailscale command; test_v45.py fakes its answers itself."""
    from actos import phone
    monkeypatch.setattr(phone, "_tailscale_json", lambda *a, **k: None)
    phone._ts.update(at=0.0, info={})


# 4.9: tests that check the night itself (22:00 to 07:00, the defaults). All others run as if it were day, so the
# suite passes at any hour; before, 7 tests failed when run after 22:00.
NIGHT_TESTS = ("test_the_night_is_quiet_from_ten_to_seven", "test_no_reminder_or_question_at_night",
               "test_no_notice_at_night_but_still_acts", "test_offer_waits_for_a_quiet_moment")


@pytest.fixture(autouse=True)
def _daytime(request, monkeypatch):
    if request.node.name.split("[")[0] in NIGHT_TESTS:
        return
    monkeypatch.setenv("ACT_QUIET_FROM", "03:00")
    monkeypatch.setenv("ACT_QUIET_UNTIL", "03:00")


# 5.9: no test may download or delete a real brain. Until 5.9 about six requests per run reached the real Ollama and
# downloaded gpt-oss:20b (13.8 GB) over the laptop's Wi-Fi, from download threads that kept running after their test.
# So this guard holds for the whole test run, not per test. Tests that want a download stub requests themselves.
BLOCKED_LOG = Path(os.environ["ACT_DATA"]) / "blocked-ollama-calls.txt"
_CURRENT = {"test": "(between tests)"}


def _guard_real_brains():
    import requests.sessions
    real = requests.sessions.Session.request

    def guarded(self, method, url, *a, **k):
        if any(p in str(url) for p in ("/api/pull", "/api/delete", "/api/create", "/api/push", "/api/copy")):
            with open(BLOCKED_LOG, "a") as f:
                f.write(f"{_CURRENT['test']} {method} {url}\n")
            raise requests.exceptions.ConnectionError("tests never download or delete real brains")
        return real(self, method, url, *a, **k)
    requests.sessions.Session.request = guarded


_guard_real_brains()


# 7.1: no test may show a real desktop notice. Until 7.1 the email tests ran the real notify-send, so every run put
# "New task from email: Pay invoice 42 (from Anna Weber)" and similar made-up tasks on the owner's desktop.
# Like the brain guard this holds for the whole run; a test that checks the notice replaces it itself.
DESKTOP_NOTICES = []


def _guard_desktop_notices():
    from actos import core
    core.notify_desktop = lambda title, body: DESKTOP_NOTICES.append((title, body))


_guard_desktop_notices()


# 7.2: no test may bring a real window to the front (t_open_app asks the app through D-Bus).
def _guard_real_windows():
    from engine import tools
    tools._real_bring_forward = tools.bring_forward   # test_v71 checks the real one with a fake gdbus
    tools.bring_forward = lambda cmd: False


_guard_real_windows()


@pytest.fixture(autouse=True)
def _name_the_running_test(request):
    _CURRENT["test"] = request.node.nodeid
    yield
    _CURRENT["test"] = f"(after {request.node.nodeid})"
