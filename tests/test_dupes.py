"""Tests for tools/dupes.py: which clones a change answers for."""

import json
import shutil
import subprocess
from functools import partial
from pathlib import Path
from types import SimpleNamespace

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


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A temporary git repository, which `dupes.main` scans in place of this one."""
    folder = tmp_path / "repo"
    folder.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=folder, check=True)
    monkeypatch.setattr(dupes, "run_jscpd", partial(dupes.run_jscpd, folder))
    return folder


def write(repo, *names):
    for name in names:
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text("x = 1\n")


@pytest.fixture
def npx(monkeypatch):
    """Fakes only the npx call. `commands` is what it was given, `returncode` how it ends."""
    fake = SimpleNamespace(commands=[], returncode=0)
    real = subprocess.run

    def run(command, **kwargs):
        if command[0] != "npx":
            return real(command, **kwargs)
        fake.commands.append(command)
        if fake.returncode == 0:
            Path(command[command.index("--output") + 1], "jscpd-report.json").write_text(json.dumps(REPORT))
        return subprocess.CompletedProcess(command, fake.returncode, "", "no network" if fake.returncode else "")
    monkeypatch.setattr(dupes.subprocess, "run", run)
    return fake


def test_a_run_that_fails_is_not_a_pass(repo, npx, capsys):
    write(repo, "a.py")
    npx.returncode = 1
    assert dupes.main([]) == 2
    assert "no network" in capsys.readouterr().err


def test_reads_the_report_jscpd_writes(repo, npx):
    write(repo, "a.py")
    assert dupes.run_jscpd() == REPORT


def test_names_the_files_to_scan(repo, npx):
    write(repo, "tracked.py", "deep/er/tracked.swift", "gone.py", ".env.py", "notes.md", ".env.example")
    (repo / ".gitignore").write_text("ignored.py\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    (repo / "gone.py").unlink()
    write(repo, "new.py", "deep/new file é.swift", "-dash.py", "line\nbreak.py", "ignored.py", ".env", ".env.local",
          ".env.d/inside.py", "environment.py", "new.js")
    dupes.run_jscpd()
    command, = npx.commands
    assert command[command.index("--") + 1:] == [
        "-dash.py", "deep/er/tracked.swift", "deep/new file é.swift", "environment.py", "line\nbreak.py", "new.py",
        "tracked.py"]


def test_nothing_to_scan_passes_without_jscpd(repo, npx, capsys):
    write(repo, "notes.md", ".env.py")
    assert dupes.main(["--all"]) == 0
    assert npx.commands == []
    assert "0 clone(s) to look at, 0 others already here" in capsys.readouterr().out


@pytest.mark.parametrize("character", "*?[]{}()!\\")
def test_a_name_jscpd_would_skip_is_an_error(repo, npx, capsys, character):
    write(repo, "a.py", f"odd{character}name.py")
    assert dupes.main(["--all"]) == 2
    assert repr(f"odd{character}name.py") in capsys.readouterr().err
    assert npx.commands == []


def test_a_deleted_file_with_an_odd_name_is_no_error(repo, npx):
    write(repo, "a.py", "odd[1].py")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    (repo / "odd[1].py").unlink()
    dupes.run_jscpd()
    assert npx.commands[0][-2:] == ["--", "a.py"]


def test_git_failing_to_list_files_is_an_error(repo, npx, capsys):
    shutil.rmtree(repo / ".git")
    write(repo, "a.py")
    assert dupes.main(["--all"]) == 2
    assert "not a git repository" in capsys.readouterr().err
    assert npx.commands == []


def test_git_failing_to_find_what_changed_is_an_error(monkeypatch, capsys):
    monkeypatch.setattr(dupes, "run_jscpd", lambda: REPORT)
    assert dupes.main(["--base", "no-such-revision"]) == 2
    assert "git couldn't run: fatal:" in capsys.readouterr().err
