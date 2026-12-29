#!/usr/bin/env python3
"""Duplicated code in the Python and Swift, tests included, that a change adds to.

    .venv/bin/python tools/dupes.py                 # clones touching what changed since HEAD
    .venv/bin/python tools/dupes.py --base main~3   # since another revision
    .venv/bin/python tools/dupes.py --all           # every clone

Runs jscpd (pinned, through npx, so it needs Node) with the settings in .jscpd.json.
Clones already there are counted, not failed.

Exits 1 if the change introduces or extends a clone, 2 if jscpd couldn't run.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from crap import REPO, touched_since

JSCPD = "jscpd@4.0.5"

Span = tuple[str, int, int]  # file, first line, last line


def run_jscpd(repo: Path = REPO) -> dict:
    with tempfile.TemporaryDirectory() as out:
        done = subprocess.run(["npx", "--yes", JSCPD, "--config", ".jscpd.json", "--output", out, "."],
                              cwd=repo, capture_output=True, text=True)
        found = Path(out) / "jscpd-report.json"
        if done.returncode or not found.is_file():
            raise RuntimeError((done.stdout + done.stderr).strip()[-2000:] or "it wrote no report")
        return json.loads(found.read_text())


def clones(report: dict) -> list[tuple[Span, Span]]:
    def span(side: dict) -> Span:
        return side["name"], side["start"], side["end"]
    return [(span(d["firstFile"]), span(d["secondFile"])) for d in report["duplicates"]]


def is_touched(span: Span, touched: dict[str, set[int] | None]) -> bool:
    name, start, end = span
    if name not in touched:
        return False
    lines = touched[name]
    return lines is None or any(start <= n <= end for n in lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--base", default="HEAD", help="clones touching lines changed since this (default HEAD)")
    scope.add_argument("--all", action="store_true", help="every clone")
    args = parser.parse_args(argv)
    try:
        found = clones(run_jscpd())
    except (RuntimeError, OSError) as exc:
        print(f"jscpd couldn't run: {exc}", file=sys.stderr)
        return 2
    touched = {} if args.all else touched_since(args.base)
    mine = found if args.all else [pair for pair in found if any(is_touched(span, touched) for span in pair)]
    for (a, a1, a2), (b, b1, b2) in mine:
        print(f"{a}:{a1}-{a2}  ==  {b}:{b1}-{b2}")
    print(f"{len(mine)} clone(s) to look at, {len(found) - len(mine)} others already here")
    return 1 if mine else 0


if __name__ == "__main__":
    sys.exit(main())
