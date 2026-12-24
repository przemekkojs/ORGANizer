"""Test-run settings shared by every test module."""
import itertools
import os
import shutil
import tempfile
from pathlib import Path

import pytest

# MainWindow builds a real SoundService; never spawn the audio engine process
# in tests (an injected process_factory still works).
os.environ.setdefault("ORGANIZER_DISABLE_SOUND", "1")

# The app keeps its settings, profiles and sample library under the home folder
# and %LOCALAPPDATA%. The suite gets its own, so the developer's files are never
# read or written. Set at import time (before test modules are imported) and
# inherited by child processes; every test then gets a fresh one.
_HOMES = Path(tempfile.mkdtemp(prefix="organizer-test-home-"))
_NUMBERS = itertools.count()


def _home_environment() -> dict[str, str]:
    home = _HOMES / str(next(_NUMBERS))
    local = home / "AppData" / "Local"
    local.mkdir(parents=True)
    return {"USERPROFILE": str(home), "HOME": str(home),
            "LOCALAPPDATA": str(local), "ORGANIZER_TEST_HOME": str(home)}


os.environ.update(_home_environment())  # for collection and wider-scoped fixtures


@pytest.fixture(autouse=True)
def _private_home(monkeypatch):
    """No test sees what another one saved."""
    for name, value in _home_environment().items():
        monkeypatch.setenv(name, value)


def pytest_unconfigure(config):
    shutil.rmtree(_HOMES, ignore_errors=True)


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "slow: starts a real child process (deselect with -m 'not slow')")
