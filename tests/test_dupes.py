"""Tests for tools/dupes.py: which clones a change answers for."""

import json
import subprocess
from pathlib import Path

import pytest

from tests import tool_modules  # noqa: F401  (puts tools/ on the path)

import dupes


def clone(a, b):
    def side(span):
        return dict(zip(("name", "start", "end"), span))
    return {"firstFile": side(a), "secondFile": side(b)}


REPORT = {"duplicates": [clone(("a.py", 1, 5), ("b.swift", 10, 14)), clone(("c.py", 1, 5), ("c.py", 20, 24))]}


@pytest.mark.parametrize("touched, expected", [
    ({"a.py": {5}}, 1), ({"a.py": {6}}, 0), ({"b.swift": {10}}, 1), ({"b.swift": None}, 1), ({"d.py": None}, 0),
    ({"a.py": {1}, "c.py": {22}}, 2),
])
def test_a_clone_counts_when_either_copy_was_touched(monkeypatch, capsys, touched, expected):
    monkeypatch.setattr(dupes, "run_jscpd", lambda: REPORT)
    monkeypatch.setattr(dupes, "touched_since", lambda base: touched)
    assert dupes.main([]) == (1 if expected else 0)
    assert f"{expected} clone(s) to look at, {2 - expected} others already here" in capsys.readouterr().out


def test_all_lists_every_clone(monkeypatch, capsys):
    monkeypatch.setattr(dupes, "run_jscpd", lambda: REPORT)
    assert dupes.main(["--all"]) == 1
    assert "a.py:1-5  ==  b.swift:10-14" in capsys.readouterr().out


def test_a_run_that_fails_is_not_a_pass(monkeypatch, capsys):
    monkeypatch.setattr(dupes.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "no network"))
    assert dupes.main([]) == 2
    assert "no network" in capsys.readouterr().err


def test_reads_the_report_jscpd_writes(monkeypatch):
    def fake(command, **kwargs):
        Path(command[command.index("--output") + 1], "jscpd-report.json").write_text(json.dumps(REPORT))
        return subprocess.CompletedProcess(command, 0, "", "")
    monkeypatch.setattr(dupes.subprocess, "run", fake)
    assert dupes.run_jscpd() == REPORT
