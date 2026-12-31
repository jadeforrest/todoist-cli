import os
import socket
import tempfile

import pytest
from hypothesis import HealthCheck, settings

# Point config and state at an empty scratch dir before todoist_cli.cli is
# imported (it reads .env and resolves plan.toml/plan_logs paths at import), so
# the suite never sees, or writes into, the developer's real configuration.
_SANDBOX = tempfile.mkdtemp(prefix="todoist-cli-tests-")
os.environ["TODOIST_CLI_CONFIG_DIR"] = os.path.join(_SANDBOX, "config")
os.environ["XDG_STATE_HOME"] = os.path.join(_SANDBOX, "state")
os.environ.pop("TODOIST_API_TOKEN", None)
os.environ.pop("GOG_ACCOUNT", None)

TEST_ACCOUNT = "someone@example.com"

# scripts/mutation.sh selects this. mutmut runs each test more than once in one
# process, which trips differing_executors; derandomize so a mutant's verdict
# doesn't depend on which examples a given run happened to draw.
settings.register_profile(
    "mutation",
    suppress_health_check=[HealthCheck.differing_executors, HealthCheck.too_slow],
    derandomize=True,
    database=None,
    deadline=None,
)
# No time limit per example (hypothesis allows 200 ms): on a busy machine one call to the Swift engine can
# take longer, which fails a good run, or counts a mutant as caught when nothing caught it.
settings.register_profile("todoist-cli", deadline=None)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "todoist-cli"))

_LOOPBACK = {"127.0.0.1", "::1", "localhost"}
_real_connect = socket.socket.connect


def _guarded_connect(self, address):
    # Every Todoist and calendar call is mocked; one that isn't (or a mutant
    # that bypasses a mock) must fail loudly here, never reach the real API.
    host = address[0] if isinstance(address, tuple) else None
    if host is not None and host not in _LOOPBACK:
        raise RuntimeError(f"tests may not open network connections (tried {address!r})")
    return _real_connect(self, address)


socket.socket.connect = _guarded_connect


@pytest.fixture(scope="session", autouse=True)
def _swift_engine_is_built():
    # The first call after a source change builds the engine, which takes far longer than the time
    # hypothesis allows one example. Do it here, so whichever test runs first doesn't fail for it.
    from todoist_cli import engine

    engine.call("echo", {})


@pytest.fixture(autouse=True)
def _no_crm_label_override(monkeypatch):
    # The CRM label is read from the environment; never let the developer's own
    # CRM_TODO_LABEL change what a test means.
    monkeypatch.delenv("CRM_TODO_LABEL", raising=False)


@pytest.fixture(autouse=True)
def _gog_account(monkeypatch):
    monkeypatch.setenv("GOG_ACCOUNT", TEST_ACCOUNT)
