"""Sound test setup: keep numba's cache out of the real home directory."""
import os
import tempfile

import pytest

from sound.native import NativeEngineUnavailable, load_native

# Before any sound module imports numba; spawned children inherit it.
os.environ.setdefault(
    "NUMBA_CACHE_DIR",
    os.path.join(tempfile.gettempdir(), "organizer-test-numba-cache"))


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "slow: starts a real child process (deselect with -m 'not slow')")


def load_native_or_skip():
    """Skip without a build; a build that cannot be used fails loudly."""
    try:
        return load_native()
    except NativeEngineUnavailable as exc:
        if isinstance(exc.__cause__, ModuleNotFoundError):
            pytest.skip(str(exc))
        pytest.fail(str(exc))


@pytest.fixture
def native():
    """The built Rust core (see load_native_or_skip)."""
    return load_native_or_skip()
