"""Test-run settings shared by every test module."""
import os

# MainWindow builds a real SoundService; never spawn the audio engine process
# in tests (an injected process_factory still works).
os.environ.setdefault("ORGANIZER_DISABLE_SOUND", "1")


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "slow: starts a real child process (deselect with -m 'not slow')")
