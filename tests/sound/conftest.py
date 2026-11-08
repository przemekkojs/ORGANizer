"""Sound test setup: keep numba's cache out of the real home directory."""
import os
import tempfile

# Before any sound module imports numba; spawned children inherit it.
os.environ.setdefault(
    "NUMBA_CACHE_DIR",
    os.path.join(tempfile.gettempdir(), "organizer-test-numba-cache"))


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "slow: starts a real child process (deselect with -m 'not slow')")
