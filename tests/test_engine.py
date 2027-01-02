"""The bridge to logic that has moved to Swift: building it, starting it, and calling it."""

import json
import os
import select
import signal
import stat
import subprocess
import sys
import threading
import time
from datetime import date

import pytest
from hypothesis import given, settings, strategies as st

from todoist_cli import cli, due_edit, engine, planner, todone_server
from todoist_cli.engine import Engine, EngineError, EngineRefusal

MARK = "\ufeff"  # a byte-order mark

json_values = st.recursive(
    st.none() | st.booleans() | st.integers(-(2**53), 2**53) | st.text(),
    lambda inner: st.lists(inner, max_size=4) | st.dictionaries(st.text(), inner, max_size=4),
    max_leaves=12,
)


@pytest.fixture
def package(tmp_path):
    """A stand-in for todone/, with one source file under each root the digest covers."""
    root = tmp_path / "todone"
    for name in ("Package.swift", "Sources/TodoistEngine/A.swift", "Sources/todoist-engine/main.swift"):
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(f"// {name}")
    return root


@pytest.fixture
def fake_program(tmp_path):
    """Writes a program that runs `body` for each request it reads, with `request` set."""
    def write(body: str):
        path = tmp_path / "fake-engine"
        path.write_text(f"#!{sys.executable}\nimport json, sys\nfor line in sys.stdin:\n"
                        f"    request = json.loads(line)\n    {body}\n    sys.stdout.flush()\n")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return path
    return write


@pytest.fixture
def own_engine(monkeypatch):
    """A module-level engine of the test's own, stopped afterwards."""
    monkeypatch.setattr(engine, "_engine", None)
    yield
    engine._close()


def builder(tmp_path, content="program", then=lambda: None):
    calls = []

    def build(package):
        calls.append(package)
        built = tmp_path / "built"
        built.write_text(content)
        then()
        return built
    return build, calls


@pytest.fixture
def pipes():
    """(read, write) ends of two pipes, all held open by the test."""
    ends_of_both = (*os.pipe(), *os.pipe())
    yield ends_of_both
    for fd in ends_of_both:
        os.close(fd)


def ends(pid: int, within: float = 5) -> bool:
    """Whether this process, which is not our child, goes away in time."""
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


class TestRealEngine:
    @settings(deadline=None)
    @given(st.dictionaries(st.text(), json_values, max_size=5))
    def test_values_survive_the_trip(self, params):
        assert engine.call("echo", params) == params

    def test_true_and_one_stay_different(self):
        got = engine.call("echo", {"flag": True, "count": 1, "off": False, "zero": 0})
        assert [type(v) for v in got.values()].count(bool) == 2
        assert got["flag"] is True and got["off"] is False

    def test_unknown_method(self):
        with pytest.raises(EngineError, match="unknown method 'nope'"):
            engine.call("nope", {})

    def test_one_program_serves_every_call(self):
        engine.call("echo", {})
        first = engine._engine
        engine.call("echo", {})
        assert engine._engine is first

    def test_threads_get_their_own_answers(self):
        wrong = []

        def ask(n):
            for i in range(50):
                if engine.call("echo", {"n": [n, i]}) != {"n": [n, i]}:
                    wrong.append((n, i))
        threads = [threading.Thread(target=ask, args=(n,)) for n in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert wrong == []

    def test_a_stopped_program_is_replaced(self, own_engine):
        engine.call("echo", {})
        old = engine._engine
        old._process.kill()
        old._process.wait()
        assert engine.call("echo", {"a": 1}) == {"a": 1}
        assert engine._engine is not old

    def test_ctrl_c_does_not_reach_it(self):
        engine.call("echo", {})
        pid = engine._engine._process.pid
        assert os.getpgid(pid) != os.getpgid(0)

    def test_a_forked_child_starts_its_own(self):
        code = (
            "import os\n"
            "from todoist_cli import engine\n"
            "engine.call('echo', {})\n"
            "pid = os.fork()\n"
            "if pid == 0:\n"
            "    ok = engine.call('echo', {'who': 'child'}) == {'who': 'child'}\n"
            "    engine._close()\n"
            "    os._exit(0 if ok else 3)\n"
            "assert os.waitpid(pid, 0)[1] == 0\n"
            "assert engine.call('echo', {'who': 'parent'}) == {'who': 'parent'}\n"
        )
        done = subprocess.run([sys.executable, "-W", "ignore", "-c", code], capture_output=True, text=True, timeout=120)
        assert done.returncode == 0, done.stderr

    def test_it_ends_with_the_process_that_started_it(self):
        code = ("import os, signal\nfrom todoist_cli import engine\nengine.call('echo', {})\n"
                "print(engine._engine._process.pid, flush=True)\nos.kill(os.getpid(), signal.SIGKILL)\n")
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
        assert done.returncode == -signal.SIGKILL
        assert ends(int(done.stdout)), "the engine outlived its caller"

    def test_it_ends_with_its_caller_in_the_middle_of_a_request(self, pipes):
        # Stuck writing a reply nobody reads, with stdin still open: only watching the caller can end it.
        stdin, requests, replies, stdout = pipes
        code = ("import subprocess, sys, time\n"
                f"p = subprocess.Popen([sys.argv[1]], stdin={stdin}, stdout={stdout}, start_new_session=True)\n"
                "print(p.pid, flush=True)\ntime.sleep(600)\n")
        with subprocess.Popen([sys.executable, "-c", code, str(engine.find_program())], stdout=subprocess.PIPE,
                              text=True, pass_fds=(stdin, stdout)) as caller:
            pid = int(caller.stdout.readline())
            with open(requests, "wb", closefd=False) as f:
                f.write(json.dumps({"id": 1, "method": "echo", "params": {"text": "x" * 1_000_000}}).encode() + b"\n")
            assert select.select([replies], [], [], 60)[0], "the engine never started its reply"
            assert not ends(pid, within=0.5), "the engine ended while its caller was alive"
            caller.kill()
        assert ends(pid), "the engine outlived its caller"

    def test_it_ends_when_its_caller_went_before_it_began(self, pipes):
        stdin, _, _, stdout = pipes
        done = subprocess.run(["/bin/sh", "-c", f'"$0" <&{stdin} >&{stdout} & echo $!', str(engine.find_program())],
                              capture_output=True, text=True, pass_fds=(stdin, stdout), timeout=20)
        assert ends(int(done.stdout)), "the engine ran on without a caller"


class TestByteOrderMark:
    """Foundation drops one U+FEFF from the start of every string it reads, so the bridge sends one extra."""

    @settings(deadline=None)
    @given(st.lists(st.just(MARK) | st.text(max_size=5), max_size=6).map("".join))
    def test_any_text_survives_wherever_the_mark_is(self, text):
        middle = len(text) // 2
        for marked in (text, MARK + text, text[:middle] + MARK + text[middle:], text + MARK):
            params = {"text": marked, marked: [marked, {marked: marked}]}
            assert engine.call("echo", params) == params

    @pytest.mark.parametrize("text", [MARK, MARK * 2, MARK * 3, MARK + "a", MARK * 2 + "a", MARK + "a" + MARK])
    @pytest.mark.parametrize("wrap", [
        lambda text: {"text": text},
        lambda text: {"list": [text, "plain", [text]]},
        lambda text: {"object": {"inner": {"text": text}, "list": [{"text": text}]}},
        lambda text: {text: 1},
        lambda text: {"object": {text: {text: [text]}}},
    ], ids=["value", "list", "object", "key", "nested key"])
    def test_leading_marks_survive_everywhere(self, text, wrap):
        assert engine.call("echo", wrap(text)) == wrap(text)

    def test_tuples_are_covered_too(self):
        assert engine.call("echo", {"pair": (MARK + "a", (MARK,))}) == {"pair": [MARK + "a", [MARK]]}

    def test_keys_that_differ_only_in_marks_stay_apart(self):
        params = {"a": 0, MARK + "a": 1, MARK * 2 + "a": 2}
        assert engine.call("echo", params) == params

    def test_other_values_beside_a_mark_are_unchanged(self):
        params = {"text": MARK, "values": [True, 1, 1.5, None, "", "plain"]}
        got = engine.call("echo", params)
        assert got == params
        assert got["values"][0] is True

    @pytest.mark.parametrize("text", ["\\ufeff", "\\ufeffa", "a\\ufeff", "\\\\ufeff", '"\\ufeff', MARK + "\\ufeff", '"' + MARK])
    def test_a_written_out_escape_stays_text(self, text):
        assert engine.call("echo", {"text": text, text: 1}) == {"text": text, text: 1}

    def test_the_callers_params_are_not_changed(self):
        params = {"list": [MARK], "object": {MARK: MARK}}
        engine.call("echo", params)
        assert params == {"list": [MARK], "object": {MARK: MARK}}

    @pytest.mark.parametrize("text", ["\ud83d", "a\udc00b", MARK + "\ud83d"])
    def test_half_an_emoji_is_still_a_fault(self, own_engine, text):
        with pytest.raises(EngineError):
            engine.call("echo", {"text": text})
        assert engine.call("echo", {"text": "next"}) == {"text": "next"}

    @pytest.mark.parametrize("text", [MARK + "30m", MARK + "1h30m", MARK + "0", MARK * 2 + "2h", MARK])
    def test_a_length_after_a_mark_is_refused(self, text):
        with pytest.raises(ValueError, match="can't parse duration"):
            planner.parse_minutes(text)

    @pytest.mark.parametrize("title, hinted", [
        (MARK + "Call Sam", MARK + "Call Sam [45m]"),
        (MARK + "Call Sam 2h", MARK + "Call Sam 45m"),
        (MARK * 2 + "1h30m call", MARK * 2 + "45m call"),
        (MARK, MARK + " [45m]"),
    ])
    def test_a_size_hint_keeps_the_mark(self, title, hinted):
        assert planner.with_size_hint(title, 45) == hinted

    # The answers below are those of the Python these functions had before they moved to Swift.

    @pytest.mark.parametrize("rule, writable", [
        ("every!", True), (MARK + "every!", False), (MARK + "every! 3 days", False),
        ("every day", True), (MARK + "every day", False), (MARK + "daily", False),
        (MARK + "every fri", True), (MARK + "mon", True), (MARK + "every 3 days", False), (MARK, False),
    ])
    def test_moving_a_rule_that_starts_with_a_mark(self, rule, writable):
        assert planner.recurrence_writable(rule) is writable

    @pytest.mark.parametrize("text, no_date", [
        ("no date", True), (MARK + "no date", False), (MARK + " no due date", False), (MARK, False),
    ])
    def test_no_date_after_a_mark_is_not_no_date(self, text, no_date):
        assert due_edit.is_no_date(text) is no_date

    def test_a_date_after_a_mark_is_not_read(self):
        today = date(2026, 12, 1)
        assert due_edit.occurrence_date("dec 5", today) == date(2026, 12, 5)
        assert due_edit.occurrence_date(MARK + "dec 5", today) is None

    def test_planning_a_due_edit_keeps_the_mark_in_the_text_and_the_rule(self):
        today = date(2026, 12, 1)
        once = {"due": None}
        assert due_edit.plan(once, MARK + "fri", today) == due_edit.DueEdit(due_string=MARK + "fri")
        weekly = {"due": {"is_recurring": True, "string": MARK + "every fri"}}
        assert due_edit.plan(weekly, "dec 5", today) == due_edit.DueEdit(
            move_to=date(2026, 12, 5), rule=MARK + "every fri")
        with pytest.raises(due_edit.DueEditError, match="can't tell which day"):
            due_edit.plan(weekly, MARK + "dec 5", today)
        after_completion = {"due": {"is_recurring": True, "string": MARK + "every! 3 days"}}
        with pytest.raises(due_edit.DueEditError, match="would shift the whole series"):
            due_edit.plan(after_completion, "dec 5", today)

    def test_answers_a_mark_does_not_change(self):
        assert due_edit.is_rule(MARK + "every fri") is True
        assert due_edit.is_rule(MARK + "fri") is False
        assert planner.title_size_minutes(MARK + "1h30m call") == 90
        assert planner.title_size_minutes(MARK + "call") is None


class TestCalling:
    def test_a_refusal_carries_its_kind_and_message(self, fake_program):
        reply = '{"id": request["id"], "error": "too late", "kind": "due_edit"}'
        running = Engine(fake_program(f"print(json.dumps({reply}))"))
        with pytest.raises(EngineRefusal, match="^too late$") as caught:
            running.call("plan", {})
        assert caught.value.kind == "due_edit"
        assert running.usable()  # a refusal is an answer
        running.close()

    def test_a_crash_names_the_method(self, fake_program):
        running = Engine(fake_program("sys.exit(1)"))
        with pytest.raises(EngineError, match="stopped while running 'plan'"):
            running.call("plan", {})
        assert not running.usable()

    def test_writing_to_a_stopped_program(self, fake_program):
        running = Engine(fake_program("pass"))
        running._process.kill()
        running._process.wait()
        with pytest.raises(EngineError, match="stopped"):
            running.call("plan", {"text": "x" * 200_000})

    def test_a_reply_to_another_request_is_refused(self, fake_program):
        running = Engine(fake_program('print(json.dumps({"id": 99, "result": 1}))'))
        with pytest.raises(EngineError, match="different request"):
            running.call("plan", {})
        assert not running.usable()

    def test_an_interrupted_call_never_answers_the_next_one(self, fake_program, monkeypatch):
        running = Engine(fake_program('print(json.dumps({"id": request["id"], "result": 1}))'))

        class Interrupted:
            def readline(self):
                raise KeyboardInterrupt

            def close(self):
                pass
        monkeypatch.setattr(running._process, "stdout", Interrupted())
        with pytest.raises(KeyboardInterrupt):
            running.call("plan", {})
        assert not running.usable()

    def test_a_program_that_wont_start(self, tmp_path):
        with pytest.raises(EngineError, match="couldn't start"):
            Engine(tmp_path / "missing")

    def test_a_fault_is_one_line_from_the_command(self, monkeypatch, capsys):
        def broken(_args):
            raise EngineError("the Swift engine didn't build")
        monkeypatch.setattr(cli, "cmd_list", broken)
        monkeypatch.setattr(sys, "argv", ["todoist", "list"])
        with pytest.raises(SystemExit) as exit_:
            cli.main()
        assert exit_.value.code == 1
        assert capsys.readouterr().err == "Error: the Swift engine didn't build\n"

    def test_a_fault_reaches_todone_as_written(self):
        class App:
            def refresh(self):
                raise EngineError("the Swift engine didn't build")
        assert todone_server.handle(App(), {"id": 1, "method": "refresh"}) == {
            "id": 1, "error": "the Swift engine didn't build"}


class TestBuilding:
    def test_builds_once_while_the_source_stays_the_same(self, package, tmp_path):
        build, calls = builder(tmp_path)
        first = engine.built_program(package, build)
        assert first.read_text() == "program"
        assert engine.built_program(package, build) == first
        assert calls == [package]

    @pytest.mark.parametrize("name", [
        "Package.swift", "Sources/TodoistEngine/A.swift", "Sources/todoist-engine/main.swift",
        "Sources/TodoistEngine/Deeper/New.swift",
    ])
    def test_a_source_change_rebuilds_and_drops_the_old_build(self, package, tmp_path, name):
        old = engine.built_program(package, builder(tmp_path, "old")[0])
        (package / name).parent.mkdir(exist_ok=True)
        (package / name).write_text("// changed")
        new = engine.built_program(package, builder(tmp_path, "new")[0])
        assert new.read_text() == "new"
        assert not old.exists()

    def test_the_apps_own_sources_dont_matter(self, package):
        before = engine.source_digest(package)
        app = package / "Sources/Todone/App.swift"
        app.parent.mkdir()
        app.write_text("// app")
        assert engine.source_digest(package) == before

    def test_renaming_or_moving_text_between_files_changes_the_digest(self, package):
        a = package / "Sources/TodoistEngine/A.swift"
        seen = {engine.source_digest(package)}
        b = a.rename(a.with_name("B.swift"))
        seen.add(engine.source_digest(package))
        b.write_text("//")
        (a.with_name("C.swift")).write_text(" Sources/TodoistEngine/A.swift")
        seen.add(engine.source_digest(package))
        assert len(seen) == 3

    def test_source_that_changes_during_the_build_is_not_kept(self, package, tmp_path):
        build, _ = builder(tmp_path, then=lambda: (package / "Package.swift").write_text("// edited"))
        with pytest.raises(EngineError, match="changed while it was building"):
            engine.built_program(package, build)
        assert [p.name for p in (package / ".engine").iterdir()] == ["lock"]

    def test_processes_that_need_it_at_once_build_it_once(self, package, tmp_path):
        build, calls = builder(tmp_path, then=lambda: threading.Event().wait(0.2))
        got = []
        threads = [threading.Thread(target=lambda: got.append(engine.built_program(package, build))) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(calls) == 1 and len(got) == 4 and len(set(got)) == 1

    def test_without_the_source(self, tmp_path):
        with pytest.raises(EngineError, match="from a checkout"):
            engine.built_program(tmp_path / "todone")

    def test_a_build_that_fails_shows_why(self, package):
        (package / "Package.swift").write_text("this is not Swift")
        with pytest.raises(EngineError, match="(?s)didn't build:\n.*error"):
            engine.swift_build(package)

    def test_without_swift(self, package, monkeypatch, tmp_path):
        monkeypatch.setenv("PATH", str(tmp_path))
        with pytest.raises(EngineError, match="xcode-select --install"):
            engine.swift_build(package)

    def test_an_override_is_used_as_is(self, tmp_path):
        assert engine.find_program({"TODOIST_ENGINE": "/some/engine"}, tmp_path) == engine.Path("/some/engine")
