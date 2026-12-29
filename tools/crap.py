#!/usr/bin/env python3
"""CRAP scores for the Python and Swift functions a change touches.

    CRAP = complexity^2 * (1 - coverage)^3 + complexity

    .venv/bin/python tools/crap.py                 # functions changed since HEAD, or not committed
    .venv/bin/python tools/crap.py --base main~3   # since another revision
    .venv/bin/python tools/crap.py --all           # every function, worst first
    .venv/bin/python tools/crap.py --no-run        # reuse the last coverage run
    .venv/bin/python tools/crap.py --always-run    # run both suites even with nothing to score (Klod's check)

One run covers both languages. The Python suite runs under coverage.py and calls a
Swift engine built to record which of its code ran, so logic that moved to Swift is
credited to the Python tests that check it. `swift test` runs beside it, and code
either one reached counts as covered. Results are kept in reports/coverage/.

Python coverage is lines and branches, as coverage.py counts them. Swift coverage is
regions: the stretches of code between branch points, as llvm-cov counts them.
Complexity is lizard's. Swift code outside a function (a closure in a constant, a
default value) has no complexity to score; what no test reached is listed.

Exits 1 if a touched function scores over the threshold, 2 if coverage couldn't run.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import lizard

from swift_mutate import changed_lines

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "reports" / "coverage"
THRESHOLD = 12.0
SOURCES = ("todoist_cli/*.py", "tools/*.py", "todone/Sources/*.swift")
_REAL_CODE = 0  # llvm-cov's region kind for code, as opposed to gaps, skipped code and expansions


@dataclass
class Coverage:
    """Units of one file's code, each at a line, that tests did and didn't reach."""

    hit: set = field(default_factory=set)
    missed: set = field(default_factory=set)


@dataclass(frozen=True)
class Score:
    file: str
    line: int
    name: str
    complexity: int
    coverage: float

    @property
    def crap(self) -> float:
        return self.complexity**2 * (1 - self.coverage) ** 3 + self.complexity


# ---------------------------------------------------------------------------
# Reading coverage reports. A unit is a tuple starting with its first and last line.
# ---------------------------------------------------------------------------


def python_coverage(report: dict) -> dict[str, Coverage]:
    """From `coverage json`: each statement is a unit, and so is each way out of a branch."""
    def units(data: dict, state: str) -> set:
        lines = {(n, n) for n in data[f"{state}_lines"]}
        return lines | {(start, start, end) for start, end in data.get(f"{state}_branches", [])}
    return {name: Coverage(units(data, "executed"), units(data, "missing"))
            for name, data in report["files"].items()}


def swift_coverage(reports: list[dict], repo: Path) -> dict[str, Coverage]:
    """From `llvm-cov export`, one per test run: each region is a unit, hit if any run reached it."""
    files: dict[str, Coverage] = {}
    for function in (f for report in reports for data in report["data"] for f in data["functions"]):
        for start, start_column, end, end_column, count, file, _, kind in function["regions"]:
            path = Path(function["filenames"][file])
            if kind == _REAL_CODE and path.is_relative_to(repo):
                found = files.setdefault(str(path.relative_to(repo)), Coverage())
                (found.hit if count else found.missed).add((start, end, start_column, end_column))
    for found in files.values():
        found.missed -= found.hit
    return files


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


def own_lines(function, functions) -> set[int]:
    """The function's lines, without those of functions inside it, which score separately."""
    lines = set(range(function.start_line, function.end_line + 1))
    for other in functions:
        if other is not function and function.start_line <= other.start_line and other.end_line <= function.end_line:
            lines -= set(range(other.start_line, other.end_line + 1))
    return lines


def share_hit(coverage: Coverage, lines: set[int]) -> float:
    """How much of the code starting on `lines` was reached; 0 when none of it was measured."""
    hit, missed = (sum(unit[0] in lines for unit in units) for units in (coverage.hit, coverage.missed))
    return hit / (hit + missed) if hit + missed else 0.0


def score_file(name: str, functions, coverage: Coverage, touched: set[int] | None) -> list[Score]:
    """A score for each function with a touched line (`None`: every function)."""
    return [
        Score(name, f.start_line, f.name, f.cyclomatic_complexity, share_hit(coverage, own_lines(f, functions)))
        for f in functions
        if touched is None or touched & set(range(f.start_line, f.end_line + 1))
    ]


def outside_functions(name: str, functions, coverage: Coverage, touched: set[int] | None) -> list[str]:
    """Where touched code that no function holds, and so no score covers, went unreached."""
    inside = {n for f in functions for n in range(f.start_line, f.end_line + 1)}
    lines = {unit[0] for unit in coverage.missed} - inside
    return [f"{name}:{n}" for n in sorted(lines if touched is None else lines & touched)]


# ---------------------------------------------------------------------------
# What changed
# ---------------------------------------------------------------------------


def git(*args: str, repo: Path = REPO) -> str:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout


def touched_since(base: str, repo: Path = REPO) -> dict[str, set[int] | None]:
    """Touched lines per file since `base`; None for a file git doesn't track yet, meaning all of it.

    Counted from where this branch left `base`, so what `base` gained since isn't taken for this change."""
    left = git("merge-base", base, "HEAD", repo=repo).strip()
    diff = git("diff", "-U0", "--no-color", "--no-ext-diff", "--dst-prefix=b/", left, repo=repo)
    new = git("ls-files", "-z", "--others", "--exclude-standard", repo=repo)
    return {**changed_lines(diff, deletions=True), **dict.fromkeys(filter(None, new.split("\0")))}


def source_files(repo: Path = REPO) -> list[str]:
    listed = git("ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *SOURCES, repo=repo)
    return sorted(f for f in set(listed.split("\0")) if f and (repo / f).is_file())


# ---------------------------------------------------------------------------
# Running the tests
# ---------------------------------------------------------------------------


def run(command: list, **env: str) -> str:
    done = subprocess.run([str(c) for c in command], cwd=REPO, env={**os.environ, **env}, capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(f"{' '.join(map(str, command[:6]))} ... failed:\n{(done.stdout + done.stderr)[-3000:]}")
    return done.stdout


def swift(command: str, scratch: str, *args: str) -> list[str]:
    return ["swift", command, "--disable-sandbox", "--package-path", "todone",
            "--scratch-path", f"todone/.build/{scratch}", "--enable-code-coverage", *args]


def run_python_tests() -> None:
    """Python coverage, and the engine's from the same run."""
    run(swift("build", "engine-coverage", "--product", "todoist-engine"))
    built = run(swift("build", "engine-coverage", "--show-bin-path")).strip()
    # %c writes counts as the program runs, since the engine is stopped with a kill.
    tests = run([sys.executable, "-m", "coverage", "run", "--branch", "--source=todoist_cli,tools", "-m", "pytest", "-q"],
        COVERAGE_FILE=str(OUT / "python"), TODOIST_ENGINE=f"{built}/todoist-engine",
        LLVM_PROFILE_FILE=str(OUT / "engine-%p%c.profraw"))
    print("pytest:", tests.strip().splitlines()[-1])
    run([sys.executable, "-m", "coverage", "json", "-q", "-o", OUT / "python.json"], COVERAGE_FILE=str(OUT / "python"))
    run(["xcrun", "llvm-profdata", "merge", "-sparse", *OUT.glob("engine-*.profraw"), "-o", OUT / "engine.profdata"])
    (OUT / "engine.json").write_text(run(
        ["xcrun", "llvm-cov", "export", f"{built}/todoist-engine", "-instr-profile", OUT / "engine.profdata"]))


def run_swift_tests() -> None:
    run(swift("test", "test-coverage"))
    print("swift test: passed")
    shutil.copy(run(swift("test", "test-coverage", "--show-codecov-path")).strip(), OUT / "swift-tests.json")


def run_tests() -> None:
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    with ThreadPoolExecutor() as pool:
        for job in [pool.submit(run_python_tests), pool.submit(run_swift_tests)]:
            job.result()


def measure(rerun: bool) -> dict[str, Coverage]:
    if rerun:
        run_tests()

    def read(name: str) -> dict:
        return json.loads((OUT / name).read_text())
    return {**python_coverage(read("python.json")),
            **swift_coverage([read("engine.json"), read("swift-tests.json")], REPO)}


# ---------------------------------------------------------------------------


def report(scores: list[Score], unscored: list[str], threshold: float) -> int:
    """Print the scores, worst first; the exit code."""
    for s in sorted(scores, key=lambda s: -s.crap):
        over = "  OVER" if s.crap > threshold else ""
        print(f"crap={s.crap:6.1f}  cc={s.complexity:3}  cov={s.coverage:4.0%}  {s.file}:{s.line} {s.name}{over}")
    if unscored:
        print("Not reached, and outside any function: " + ", ".join(unscored))
    failed = sum(s.crap > threshold for s in scores)
    print(f"{len(scores)} function(s), {failed} over {threshold:g}")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--base", default="HEAD", help="score functions touched since this revision (default HEAD)")
    scope.add_argument("--all", action="store_true", help="score every function")
    how = parser.add_mutually_exclusive_group()
    how.add_argument("--no-run", action="store_true", help="reuse the last run's coverage")
    how.add_argument("--always-run", action="store_true", help="run the tests even when there is nothing to score")
    parser.add_argument("--threshold", type=float, default=THRESHOLD)
    args = parser.parse_args(argv)

    touched = None if args.all else touched_since(args.base)
    files = {f: touched and touched[f] for f in source_files() if touched is None or f in touched}
    try:
        coverage = measure(rerun=not args.no_run) if files or args.always_run else {}
    except (RuntimeError, OSError) as exc:
        print(f"Couldn't measure coverage: {exc}", file=sys.stderr)
        return 2
    scores, unscored = [], []
    for name, lines in files.items():
        functions = lizard.analyze_file(str(REPO / name)).function_list
        about = (name, functions, coverage.get(name, Coverage()), lines)
        scores += score_file(*about)
        unscored += outside_functions(*about) if name.endswith(".swift") else []
    return report(scores, unscored, args.threshold)


if __name__ == "__main__":
    sys.exit(main())
