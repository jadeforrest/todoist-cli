"""Calls logic that has moved to Swift (todone/Sources/TodoistEngine).

A Python function whose logic has moved keeps its name and arguments and passes
them to `call`, so its callers and its tests don't change:

    result = engine.call("echo", {"text": text})

The Swift side runs as one long-lived program, started on the first call and
sent one JSON line per request. It ends when this process does.

In a checkout the program is built from source on first use, and again after its
source changes: a merge or a `git pull` must not leave the Python calling an old
build. Set TODOIST_ENGINE to run a particular build instead.
"""

from __future__ import annotations

import atexit
import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

PACKAGE = Path(__file__).resolve().parent.parent / "todone"
PROGRAM = "todoist-engine"
_SOURCES = ("Package.swift", "Sources/TodoistEngine", "Sources/todoist-engine")


class EngineError(Exception):
    """The Swift engine couldn't be built, started, or made to answer: a fault, not an answer."""


class EngineRefusal(Exception):
    """The engine ran the request and said no. `kind` says what sort of no; the message is for the user."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


# ---------------------------------------------------------------------------
# Building
# ---------------------------------------------------------------------------


def source_digest(package: Path) -> str:
    """Identifies the engine's source: changes when a file's name or content does."""
    digest = hashlib.sha256()
    for root in _SOURCES:
        path = package / root
        for file in [path] if path.is_file() else sorted(path.rglob("*.swift")):
            content = file.read_bytes()
            digest.update(f"{file.relative_to(package)}\0{len(content)}\0".encode())
            digest.update(content)
    return digest.hexdigest()[:16]


def swift_build(package: Path) -> Path:
    """Build the program and return where SwiftPM left it."""
    # --disable-sandbox: SwiftPM's own sandbox can't start inside another one (Klod's workers), and
    # there are no dependencies or plugins here for it to contain.
    command = ["swift", "build", "-c", "release", "--disable-sandbox",
               "--package-path", str(package), "--product", PROGRAM]
    try:
        built = subprocess.run(command, capture_output=True, text=True)
        if built.returncode:
            raise EngineError(f"the Swift engine didn't build:\n{(built.stdout + built.stderr).strip()}")
        where = subprocess.run([*command, "--show-bin-path"], capture_output=True, text=True, check=True)
    except FileNotFoundError:
        raise EngineError("the Swift engine needs the Swift toolchain: run xcode-select --install") from None
    return Path(where.stdout.strip()) / PROGRAM


def built_program(package: Path, build: Callable[[Path], Path] = swift_build) -> Path:
    """The program for the source as it is now, building it first if there isn't one.

    Builds are kept as .engine/<source digest>/todoist-engine, so one that exists is up to date, and
    replacing one never touches a program that is running.
    """
    if not (package / "Package.swift").is_file():
        raise EngineError(f"the Swift engine's source isn't at {package}: run todoist-cli from a checkout")
    store = package / ".engine"
    program = store / source_digest(package) / PROGRAM
    if program.is_file():
        return program
    store.mkdir(exist_ok=True)
    with open(store / "lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not program.is_file():  # another process may have built it while this one waited
            print("Building the Swift engine (its source changed)...", file=sys.stderr)
            _store(build(package), program)
            if source_digest(package) != program.parent.name:
                shutil.rmtree(program.parent)
                raise EngineError("the Swift engine's source changed while it was building; try again")
            _drop_other_builds(store, keep=program.parent)
    return program


def _store(built: Path, program: Path) -> None:
    program.parent.mkdir(exist_ok=True)
    partial = program.with_suffix(".partial")
    shutil.copy2(built, partial)
    partial.rename(program)


def _drop_other_builds(store: Path, keep: Path) -> None:
    for old in store.iterdir():
        if old.is_dir() and old != keep:
            shutil.rmtree(old, ignore_errors=True)


def find_program(env=os.environ, package: Path = PACKAGE) -> Path:
    override = env.get("TODOIST_ENGINE")
    return Path(override) if override else built_program(package)


# ---------------------------------------------------------------------------
# Calling
# ---------------------------------------------------------------------------


_MARK = "\ufeff"  # a byte-order mark
_ESCAPED_MARK = json.dumps(_MARK).strip('"')


def _encoded(request: dict) -> str:
    """The request as JSON that Foundation reads back unchanged."""
    text = json.dumps(request)
    # Also true of a written-out \ufeff, which the walk then leaves as it is.
    if _ESCAPED_MARK in text:
        text = json.dumps(_with_spare_marks(request))
    return text


def _with_spare_marks(value: Any) -> Any:
    """`value` with one more mark on every string and key that starts with one: Foundation's JSON reader
    drops exactly one from the start of each, even when it is escaped."""
    if isinstance(value, str):
        return _MARK + value if value.startswith(_MARK) else value
    if isinstance(value, dict):
        return {_with_spare_marks(key): _with_spare_marks(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_with_spare_marks(item) for item in value]
    return value


class Engine:
    """One running engine program."""

    def __init__(self, program: Path):
        self.pid = os.getpid()
        self._next_id = 0
        try:
            # Its own session: Ctrl-C ends a `todoist start` timer, and must not end this too.
            self._process = subprocess.Popen([str(program)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                             start_new_session=True)
        except OSError as exc:
            raise EngineError(f"couldn't start the Swift engine: {exc}") from exc

    def usable(self) -> bool:
        """Whether this process can call it: still running, and not inherited across a fork."""
        return self.pid == os.getpid() and self._process.poll() is None

    def call(self, method: str, params: dict) -> Any:
        self._next_id += 1
        request = _encoded({"id": self._next_id, "method": method, "params": params})
        try:
            self._process.stdin.write(request.encode() + b"\n")
            self._process.stdin.flush()
            line = self._process.stdout.readline()
        except OSError:
            line = b""
        except BaseException:
            # Interrupted mid-call: a late reply would be read as the answer to the next one.
            self.close()
            raise
        if not line:
            self.close()
            raise EngineError(f"the Swift engine stopped while running {method!r}")
        return self._result(method, line)

    def _result(self, method: str, line: bytes) -> Any:
        reply = json.loads(line)
        if reply.get("id") != self._next_id:
            self.close()
            raise EngineError(f"the Swift engine answered a different request than {method!r}: {reply}")
        if "kind" in reply:
            raise EngineRefusal(reply["kind"], reply["error"])
        if "error" in reply:
            raise EngineError(reply["error"])
        return reply["result"]

    def close(self) -> None:
        if self.pid != os.getpid():
            return  # a forked child must not stop its parent's engine
        self._process.kill()
        self._process.wait()
        for pipe in (self._process.stdin, self._process.stdout):
            try:
                pipe.close()
            except OSError:  # unsent input to a program that has already gone
                pass


_lock = threading.Lock()
_engine: Engine | None = None


def call(method: str, params: dict) -> Any:
    """Run `method` in the Swift engine and return its result.

    Raises EngineRefusal when the engine says no, and EngineError when it can't answer.
    """
    global _engine
    with _lock:
        if _engine is None or not _engine.usable():
            _engine = Engine(find_program())
        return _engine.call(method, params)


@atexit.register
def _close() -> None:
    if _engine is not None:
        _engine.close()


if hasattr(os, "register_at_fork"):
    # A fork taken while another thread was mid-call would leave the child's copy locked for good.
    os.register_at_fork(after_in_child=lambda: globals().update(_lock=threading.Lock()))
