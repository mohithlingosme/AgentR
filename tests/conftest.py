"""Shared pytest wiring: the `network` marker is opt-in, never incidental.

Nothing in this suite contacts a provider — every adapter test replays a captured payload
through a fake gateway, which is what makes the run deterministic and keeps a test from
spending against the INR 200 envelope. The marker exists so that a genuine live probe can be
added later without silently becoming part of the default run: `pytest tests` skips those
tests, `pytest tests --run-network` (or `LRP_RUN_NETWORK=1`) lets them out.

The session-scoped database below is the other half of that promise. Each area fixture points the
engine at its own temporary file, but a test that reaches for a session before asking for one of
those fixtures would otherwise land on the developer's real ``data/legalresearch.sqlite3`` and
write a demo project into it. Redirecting the engine once for the whole run makes that impossible
to do by accident.

The third half is ``pytest_configure`` below, which makes the suite independent of configuration the
developer did not write into the test. A test states its own settings; nothing is inherited from a
``.env`` file or from the shell.
"""
from __future__ import annotations

import os

import pytest

_SAVED_DOTENV: tuple = ()


def pytest_configure(config: pytest.Config) -> None:
    """Stop the project's `.env` and the shell's LRP_* variables from deciding what a test asserts.

    Two paths reach that file: pydantic-settings reads ``env_file`` for any field a test did not
    pass, and ``config._env`` calls ``load_dotenv`` whenever a legacy lookup misses — which pushes
    ``LRP_*`` values into ``os.environ`` during *collection*, before any fixture has run. Patching
    those from a fixture is therefore too late; the hook below runs first.

    ``tests/test_local_ai.py`` covers the dotenv path deliberately, by asking for the file with
    ``Settings(_env_file=...)`` rather than by leaving the whole suite at its mercy.
    """
    global _SAVED_DOTENV
    from legalresearch import config as config_module
    from legalresearch.config import Settings

    _SAVED_DOTENV = (Settings.model_config.get("env_file"), config_module.load_dotenv)
    Settings.model_config["env_file"] = None
    config_module.load_dotenv = lambda *args, **kwargs: False
    # Two variables outlive the strip because neither of them is a setting. `LRP_RUN_NETWORK` is the
    # opt-in the network-marked cases read. `LRP_TEST_ENV_FILE` is a *pointer to a file*, the one CI
    # uses so `tests/test_local_ai.py` can hold a committed configuration to the assertions it
    # otherwise runs against a developer's `.env`; stripping the pointer would quietly revert that
    # module to a file a runner does not have, which is what turned the first hosted Linux run red.
    # The file it names is loaded only by the tests that ask for it with `_env_file=`, never by
    # `Settings()` defaults, so preserving it cannot leak configuration into the rest of the suite.
    keep = {"LRP_RUN_NETWORK", "LRP_TEST_ENV_FILE"}
    for name in [k for k in os.environ if k.startswith("LRP_") and k not in keep]:
        del os.environ[name]
    # Tests execute queued work explicitly (flow_runner.drain_queue or a worker enabled in the
    # fixture), so an app startup thread never races an assertion. This is the one value the
    # suite sets itself rather than inheriting from the shell.
    os.environ["LRP_RUN_WORKER_IN_PROCESS"] = "0"


def pytest_unconfigure(config: pytest.Config) -> None:
    from legalresearch import config as config_module
    from legalresearch.config import Settings

    if _SAVED_DOTENV:
        Settings.model_config["env_file"], config_module.load_dotenv = _SAVED_DOTENV


@pytest.fixture(scope="session", autouse=True)
def _isolated_database(tmp_path_factory):
    """The engine never resolves to the working database during a test run."""
    from legalresearch.db import base as db_base

    path = tmp_path_factory.mktemp("lrp-session") / "session-wide.db"
    engine = db_base.set_engine_for_url(f"sqlite:///{path.as_posix()}")
    db_base.init_schema(engine, with_fts=False)
    yield path
    db_base.dispose_engine()


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--run-network", action="store_true", default=False,
        help="include tests marked `network`, which make real outbound requests",
    )


def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    if config.getoption("--run-network") or os.environ.get("LRP_RUN_NETWORK") == "1":
        return
    skip = pytest.mark.skip(reason="live probe; pass --run-network or set LRP_RUN_NETWORK=1")
    for item in items:
        if item.get_closest_marker("network") is not None:
            item.add_marker(skip)
