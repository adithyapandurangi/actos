"""6.2: several helper agents at once, each its own task, with the 6.1 asking rules."""
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import actos_main  # noqa: E402
from actos import helpers as H  # noqa: E402
from engine import tools as T  # noqa: E402
from engine.tools import CTX, REGISTRY, run_tool, task_scope  # noqa: E402


@pytest.fixture
def told(monkeypatch):
    out = []
    monkeypatch.setattr(CTX, "notify", lambda text: out.append(text))
    monkeypatch.setattr(H, "HELPERS", [])
    yield out
    for h in H.HELPERS:
        h.stop.set()
    for h in H.HELPERS:
        if h.thread:
            h.thread.join(5)
    H.BRAIN[0] = None


def wait_for(cond, seconds=5):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


class FakeBrain:
    def __init__(self, fn):
        self.fn = fn

    def ask(self, text, stop=None):
        return self.fn(text, stop)


def test_jobs_are_split_one_per_line_or_numbered():
    assert H.split_jobs("download VS Code\ncheck my email; find train times") == \
        ["download VS Code", "check my email", "find train times"]
    assert H.split_jobs("1. install vlc 2. read the news") == ["install vlc", "read the news"]
    assert H.split_jobs(["a job", "a job", "x"]) == ["a job"]
    assert len(H.split_jobs("\n".join(f"job {i}" for i in range(20)))) == H.MAX_JOBS


def test_helpers_really_work_at_the_same_time(monkeypatch, told):
    together = threading.Barrier(3, timeout=5)

    def work(text, stop):
        together.wait()   # only passes when all three are running at once
        return "done: " + text.split("\n")[0]
    H.BRAIN[0] = lambda: FakeBrain(work)
    reply = H.start("download VS Code\ncheck my email\nfind train times")
    assert "Started 3 helper(s)" in reply and "keep talking" in reply
    assert wait_for(lambda: any("All 3 helpers have finished: 3 done." in t for t in told))
    assert sum(1 for t in told if t.startswith("Helper “") and "done:" in t) == 3


def test_at_most_four_at_once(monkeypatch, told):
    now, most, lock, go = [0], [0], threading.Lock(), threading.Event()

    def work(text, stop):
        with lock:
            now[0] += 1
            most[0] = max(most[0], now[0])
        go.wait(5)
        with lock:
            now[0] -= 1
        return "ok"
    H.BRAIN[0] = lambda: FakeBrain(work)
    reply = H.start("\n".join(f"job number {i}" for i in range(6)))
    assert "2 wait for a free place" in reply
    assert wait_for(lambda: most[0] == 4)
    time.sleep(0.1)
    assert most[0] == 4
    go.set()
    assert wait_for(lambda: any("All 6 helpers" in t for t in told))


def test_each_helper_is_its_own_task(monkeypatch, told):
    seen = {}

    def work(text, stop):
        job = text.split("\n")[0]
        CTX.task_approved = job == "first job"
        CTX.untrusted = "a web page" if job == "first job" else CTX.untrusted
        time.sleep(0.2)
        seen[job] = (CTX.task_approved, CTX.untrusted, CTX.helper, CTX.stop is not None)
        return "ok"
    H.BRAIN[0] = lambda: FakeBrain(work)
    monkeypatch.setattr(CTX, "untrusted", "")
    monkeypatch.setattr(CTX, "task_approved", False)
    H.start("first job\nsecond job")
    assert wait_for(lambda: len(seen) == 2)
    assert seen["first job"] == (True, "a web page", "first job", True)
    assert seen["second job"] == (False, "", "second job", True)
    assert CTX.task_approved is False and CTX.untrusted == "" and CTX.helper == ""   # your own task untouched


def test_scope_values_do_not_leak():
    CTX.run_records = ["mine"]
    with task_scope(helper="x"):
        assert CTX.run_records == [] and CTX.helper == "x"
        CTX.run_records.append("theirs")
    assert CTX.run_records == ["mine"] and CTX.helper == ""
    CTX.run_records = []


def test_helpers_started_from_an_email_stay_careful(monkeypatch, told):
    seen = []
    H.BRAIN[0] = lambda: FakeBrain(lambda t, s: seen.append(CTX.untrusted) or "ok")
    monkeypatch.setattr(CTX, "untrusted", "an email")
    H.start("summarize it")
    assert wait_for(lambda: seen == ["an email"])


def test_helpers_never_pay_or_start_more_helpers(monkeypatch, told):
    results = {}
    monkeypatch.setitem(REGISTRY, "pay_invoice", {"name": "pay_invoice", "description": "x", "fn": lambda: "paid",
                                                  "schema": {"type": "object", "properties": {}, "required": []}})

    def work(text, stop):
        results["pay"] = run_tool("pay_invoice", {}, [])
        results["more"] = run_tool("start_helpers", {"jobs": "a\nb"}, [])
        results["direct"] = H.start("one more job")
        return "ok"
    H.BRAIN[0] = lambda: FakeBrain(work)
    H.start("try everything")
    assert wait_for(lambda: len(results) == 3)
    assert results["pay"][1] and "isn't for helpers" in results["pay"][0]
    assert results["more"][1] and "isn't for helpers" in results["more"][0]
    assert "can't start more helpers" in results["direct"]


def test_screen_and_browser_one_helper_at_a_time(monkeypatch, told):
    using, most, lock = [0], [0], threading.Lock()

    def browser_demo():
        with lock:
            using[0] += 1
            most[0] = max(most[0], using[0])
        time.sleep(0.15)
        with lock:
            using[0] -= 1
        return "clicked"
    monkeypatch.setitem(REGISTRY, "browser_demo", {"name": "browser_demo", "description": "x", "fn": browser_demo,
                                                   "schema": {"type": "object", "properties": {}, "required": []}})

    def work(text, stop):
        run_tool("browser_demo", {}, [])
        run_tool("browser_demo", {}, [])
        return "ok"
    H.BRAIN[0] = lambda: FakeBrain(work)
    H.start("first page\nsecond page\nthird page")
    assert wait_for(lambda: any("All 3 helpers" in t for t in told))
    assert most[0] == 1 and not T.HANDS.locked()


def test_questions_come_one_at_a_time_and_name_the_helper():
    asking, most, asked, lock = [0], [0], [], threading.Lock()

    def ask(q):
        with lock:
            asking[0] += 1
            most[0] = max(most[0], asking[0])
            asked.append(q)
        time.sleep(0.1)
        with lock:
            asking[0] -= 1
        return True
    confirm = actos_main.recorded(ask)

    def helper(name):
        with task_scope(helper=name):
            confirm("Delete old.zip?")
    threads = [threading.Thread(target=helper, args=(n,)) for n in ("Downloads", "Cleanup")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert most[0] == 1 and sorted(asked) == ["Helper “Cleanup”: Delete old.zip?", "Helper “Downloads”: Delete old.zip?"]


def test_a_yes_in_one_helper_is_not_a_yes_in_another(monkeypatch):
    from actos import tools as actos_tools
    from actos.core import ActOS
    app = ActOS.__new__(ActOS)
    app.store = None
    monkeypatch.setattr(actos_tools, "APP", app)
    asked = []
    confirm = actos_main.once_per_task(lambda q: asked.append(q) or True)
    with task_scope(helper="A"):
        CTX.current_tool = "delete_file"
        confirm("Delete a?")
        confirm("Delete b?")       # same helper: its yes covers it
    with task_scope(helper="B"):
        CTX.current_tool = "delete_file"
        confirm("Delete c?")       # another helper: asked again
    assert asked == ["Delete a?", "Delete c?"]


def test_stop_helpers_and_list(monkeypatch, told):
    started = threading.Event()

    def work(text, stop):
        started.set()
        stop.wait(5)
        raise RuntimeError("Interrupted")
    H.BRAIN[0] = lambda: FakeBrain(work)
    H.start("a long download")
    assert started.wait(5)
    assert "working" in H.t_list_helpers()
    assert H.t_stop_helpers("download") == "Stopping 1 helper(s)."
    assert wait_for(lambda: H.HELPERS[-1].status == "stopped")
    assert "stopped" in H.t_list_helpers()


def test_the_tools_are_registered_and_explained():
    assert {"start_helpers", "list_helpers", "stop_helpers"} <= set(REGISTRY)
    assert "same time" in REGISTRY["start_helpers"]["description"]
    assert "helper" in REGISTRY["stop_all_workers"]["description"]


def test_parallel_requests_are_offered_the_helper_tools(monkeypatch):
    monkeypatch.setattr(T.requests, "post", lambda *a, **k: (_ for _ in ()).throw(OSError("no ollama in tests")))
    for q in ("download VS Code and meanwhile check my email", "at the same time install vlc and read the news",
              "stop the helpers", "ek saath teen kaam karo"):
        assert "start_helpers" in T.select_tools(q, 10), q
    assert "start_helpers" not in T.select_tools("open firefox", 10)


def test_helper_names_skip_filler_words():
    assert H._name("tell me how much disk space is free") == "how much disk space"
    assert H._name("Please could you download VS Code") == "download VS Code"


class SplitLLM:
    def __init__(self, reply):
        self.reply, self.calls = reply, 0

    def chat(self, messages, **kw):
        self.calls += 1
        return {"content": self.reply}


def test_a_request_for_things_at_once_is_split_into_helpers(monkeypatch, told):
    H.BRAIN[0] = lambda: FakeBrain(lambda t, s: "ok")
    llm = SplitLLM('{"jobs": ["check the weather in Munich", "search the news about PFAS"]}')
    records = []
    reply = H.parallel_first("At the same time check the weather in Munich and search PFAS news", llm, records)
    assert reply.startswith("Started 2 helper(s)") and records[0]["tool"] == "start_helpers"
    assert wait_for(lambda: any("All 2 helpers" in t for t in told))


def test_one_job_or_no_parallel_words_goes_on_as_usual():
    one = SplitLLM('{"jobs": []}')
    assert H.parallel_first("At the same time open firefox", one, []) is None
    never = SplitLLM("{}")
    assert H.parallel_first("open firefox and check mail", never, []) is None and never.calls == 0
    assert H.parallel_first("stop the helpers", never, []) is None and never.calls == 0
    assert H.parallel_first("meanwhile do it", SplitLLM("not json"), []) is None


def test_helpers_do_not_split_again(monkeypatch):
    from engine import brain
    called = []
    monkeypatch.setattr(T, "BEFORE_ACT", [lambda *a: called.append(1) or "split"])
    b = brain.LocalBrain.__new__(brain.LocalBrain)
    b.turns, b.llm = [], None
    with task_scope(helper="x"):
        monkeypatch.setattr(brain, "gather", lambda text: (_ for _ in ()).throw(RuntimeError("went on as usual")))
        with pytest.raises(RuntimeError, match="as usual"):
            b.act("at the same time do a and b")
    assert called == []
