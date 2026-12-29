"""Tests for tools/crap.py: reading coverage from both languages, and what counts as touched."""

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import given, strategies as st

from tests import tool_modules  # noqa: F401  (puts tools/ on the path)

import crap
from crap import Coverage, Score


def function(start, end, name="f", complexity=1):
    return SimpleNamespace(start_line=start, end_line=end, name=name, cyclomatic_complexity=complexity)


def swift_report(*regions, file="/repo/A.swift"):
    return {"data": [{"functions": [{"filenames": [file], "regions": list(regions)}]}]}


class TestScore:
    @pytest.mark.parametrize("complexity, coverage, expected", [(12, 1, 12), (3, 0, 12), (4, 0, 20), (4, 0.5, 6)])
    def test_formula(self, complexity, coverage, expected):
        assert Score("a", 1, "f", complexity, coverage).crap == expected

    @given(st.integers(1, 50), st.floats(0, 1), st.floats(0, 1))
    def test_more_coverage_never_scores_worse(self, complexity, a, b):
        low, high = sorted((a, b))
        assert Score("a", 1, "f", complexity, high).crap <= Score("a", 1, "f", complexity, low).crap


class TestPythonCoverage:
    def test_lines_and_branches_are_units(self):
        found = crap.python_coverage({"files": {"a.py": {
            "executed_lines": [1, 2], "missing_lines": [3], "executed_branches": [[2, 4]], "missing_branches": [[2, 3]]}}})
        assert found == {"a.py": Coverage({(1, 1), (2, 2), (2, 2, 4)}, {(3, 3), (2, 2, 3)})}

    def test_a_report_without_branches(self):
        assert crap.python_coverage({"files": {"a.py": {"executed_lines": [1], "missing_lines": []}}}) == {
            "a.py": Coverage({(1, 1)}, set())}


class TestSwiftCoverage:
    def test_a_region_either_run_reached_is_hit(self):
        first = swift_report([1, 2, 3, 4, 0, 0, 0, 0], [5, 1, 6, 1, 0, 0, 0, 0])
        second = swift_report([1, 2, 3, 4, 9, 0, 0, 0], [5, 1, 6, 1, 0, 0, 0, 0])
        expected = {"A.swift": Coverage({(1, 3, 2, 4)}, {(5, 6, 1, 1)})}
        assert crap.swift_coverage([first, second], Path("/repo")) == expected
        assert crap.swift_coverage([second, first], Path("/repo")) == expected

    def test_gaps_and_other_peoples_files_are_left_out(self):
        gap = swift_report([1, 1, 2, 2, 1, 0, 0, 3])
        elsewhere = swift_report([1, 1, 2, 2, 1, 0, 0, 0], file="/sdk/B.swift")
        assert crap.swift_coverage([gap, elsewhere], Path("/repo")) == {}


class TestScoring:
    def test_an_inner_function_scores_separately(self):
        outer, inner = function(1, 10, "outer"), function(4, 6, "inner")
        coverage = Coverage({(1, 1), (2, 2)}, {(5, 5)})
        scores = crap.score_file("a.py", [outer, inner], coverage, None)
        assert [(s.name, s.coverage) for s in scores] == [("outer", 1.0), ("inner", 0.0)]

    @pytest.mark.parametrize("touched, names", [({3}, ["a"]), ({4}, []), ({5, 1}, ["a", "b"]), (None, ["a", "b"])])
    def test_only_touched_functions(self, touched, names):
        functions = [function(1, 3, "a"), function(5, 7, "b")]
        assert [s.name for s in crap.score_file("a.py", functions, Coverage(), touched)] == names

    def test_a_function_never_measured_counts_as_uncovered(self):
        assert crap.share_hit(Coverage({(9, 9)}, set()), {1, 2}) == 0.0

    @pytest.mark.parametrize("touched, expected", [(None, ["A.swift:1", "A.swift:9"]), ({9, 3}, ["A.swift:9"])])
    def test_unreached_code_outside_functions(self, touched, expected):
        coverage = Coverage({(8, 8)}, {(1, 1), (3, 3), (9, 9)})
        assert crap.outside_functions("A.swift", [function(2, 4)], coverage, touched) == expected


@pytest.fixture
def repo(tmp_path):
    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=tmp_path, check=True,
                       capture_output=True)
    (tmp_path / "todoist_cli").mkdir()
    (tmp_path / "todoist_cli/a.py").write_text("one\ntwo\nthree\nfour\n")
    (tmp_path / "todoist_cli/gone.py").write_text("x\n")
    (tmp_path / "notes.md").write_text("x\n")
    git("init", "-q")
    git("add", "-A")
    git("commit", "-qm", "first")
    return tmp_path


class TestTouched:
    def test_edits_deletions_and_new_files(self, repo):
        (repo / "todoist_cli/a.py").write_text("one\nTWO\nfour\n")
        (repo / "todoist_cli/new file.py").write_text("x\n")
        assert crap.touched_since("HEAD", repo) == {"todoist_cli/a.py": {2}, "todoist_cli/new file.py": None}

    def test_a_deletion_alone_touches_the_line_above_it(self, repo):
        (repo / "todoist_cli/a.py").write_text("one\ntwo\nfour\n")
        assert crap.touched_since("HEAD", repo) == {"todoist_cli/a.py": {2}}

    def test_what_the_base_gained_since_is_not_this_change(self, repo):
        def git(*args):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=repo, check=True,
                           capture_output=True)
        git("branch", "base")
        (repo / "todoist_cli/a.py").write_text("one\ntwo\nthree\nFOUR\n")
        git("commit", "-qam", "mine")
        git("checkout", "-q", "base")
        (repo / "todoist_cli/gone.py").write_text("theirs\n")
        git("commit", "-qam", "theirs")
        git("checkout", "-q", "-")
        assert crap.touched_since("base", repo) == {"todoist_cli/a.py": {4}}

    def test_source_files_are_the_code_that_exists(self, repo):
        (repo / "todoist_cli/gone.py").unlink()
        (repo / "todoist_cli/new.py").write_text("x\n")
        swift = repo / "todone/Sources/TodoistEngine/Deep/A.swift"
        swift.parent.mkdir(parents=True)
        swift.write_text("x\n")
        assert crap.source_files(repo) == [
            "todoist_cli/a.py", "todoist_cli/new.py", "todone/Sources/TodoistEngine/Deep/A.swift"]


class TestRunning:
    """The commands, with nothing run: a real run would run this suite inside itself."""

    @pytest.fixture
    def commands(self, tmp_path, monkeypatch):
        seen = []

        def fake(command, cwd, env, capture_output, text):
            seen.append((list(map(str, command)), env))
            shown = tmp_path / "shown.json"
            shown.write_text('{"data": []}')
            return subprocess.CompletedProcess(command, 0, stdout=str(shown), stderr="")
        monkeypatch.setattr(crap, "OUT", tmp_path / "out")
        monkeypatch.setattr(crap.subprocess, "run", fake)
        return seen

    def test_the_python_tests_call_the_instrumented_engine(self, commands):
        crap.run_tests()
        pytest_env = next(env for command, env in commands if "pytest" in command)
        assert pytest_env["TODOIST_ENGINE"].endswith("/todoist-engine")
        assert "%c" in pytest_env["LLVM_PROFILE_FILE"]
        assert any(command[:2] == ["swift", "test"] for command, _ in commands)
        assert (crap.OUT / "swift-tests.json").is_file()

    def test_builds_that_run_together_use_different_folders(self, commands):
        crap.run_tests()
        folders = {command[1]: command[command.index("--scratch-path") + 1] for command, _ in commands
                   if command[0] == "swift"}
        assert folders["build"] != folders["test"]

    def test_a_failure_shows_the_end_of_the_output(self, monkeypatch):
        monkeypatch.setattr(crap.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, "out ", "1 failed"))
        with pytest.raises(RuntimeError, match="swift test ... failed:\nout 1 failed"):
            crap.run(["swift", "test"])


class TestMain:
    @pytest.fixture
    def project(self, repo, monkeypatch):
        (repo / "todoist_cli/a.py").write_text("def f(x):\n    if x:\n        return 1\n    return 2\n")
        swift = repo / "todone/Sources/B.swift"
        swift.parent.mkdir(parents=True)
        swift.write_text("struct S {\n    var a = 1\n    func g() -> Int {\n        return 1\n    }\n}\n")
        out = repo / "reports"
        out.mkdir()
        monkeypatch.setattr(crap, "REPO", repo)
        monkeypatch.setattr(crap, "OUT", out)
        monkeypatch.setattr(crap, "source_files", lambda: ["todoist_cli/a.py", "todoist_cli/gone.py", "todone/Sources/B.swift"])
        monkeypatch.setattr(crap, "touched_since", lambda base: {"todoist_cli/a.py": {2}, "todone/Sources/B.swift": None})
        (out / "python.json").write_text(json.dumps({"files": {"todoist_cli/a.py": {
            "executed_lines": [1, 2, 3], "missing_lines": [4], "executed_branches": [[2, 3]], "missing_branches": [[2, 4]]}}}))
        file = str(repo / "todone/Sources/B.swift")
        (out / "engine.json").write_text(json.dumps(swift_report([2, 13, 2, 14, 0, 0, 0, 0], file=file)))
        (out / "swift-tests.json").write_text(json.dumps(swift_report([3, 21, 5, 6, 1, 0, 0, 0], file=file)))

    def test_scores_both_languages(self, project, capsys):
        assert crap.main(["--no-run"]) == 0
        out = capsys.readouterr().out
        assert "cc=  2  cov= 67%  todoist_cli/a.py:1 f" in out
        assert "cc=  1  cov=100%  todone/Sources/B.swift:3 g" in out
        assert "Not reached, and outside any function: todone/Sources/B.swift:2" in out
        assert "2 function(s), 0 over 12" in out

    def test_a_low_threshold_fails(self, project, capsys):
        assert crap.main(["--no-run", "--threshold", "2"]) == 1
        assert "OVER" in capsys.readouterr().out

    def test_all_includes_untouched_files(self, project, capsys):
        assert crap.main(["--no-run", "--all"]) == 0
        assert "2 function(s)" in capsys.readouterr().out

    def test_nothing_touched_runs_nothing(self, project, monkeypatch, capsys):
        monkeypatch.setattr(crap, "touched_since", lambda base: {"README.md": {1}})
        monkeypatch.setattr(crap, "run_tests", lambda: pytest.fail("ran the tests"))
        assert crap.main([]) == 0
        assert "0 function(s)" in capsys.readouterr().out

    @pytest.mark.parametrize("touched, args", [({"todoist_cli/a.py": None}, []), ({}, ["--always-run"])])
    def test_failing_tests_are_not_a_score(self, project, monkeypatch, capsys, touched, args):
        def broken():
            raise RuntimeError("1 failed")
        monkeypatch.setattr(crap, "touched_since", lambda base: touched)
        monkeypatch.setattr(crap, "run_tests", broken)
        assert crap.main(args) == 2
        assert "1 failed" in capsys.readouterr().err
