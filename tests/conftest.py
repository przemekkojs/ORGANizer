"""Test-run settings shared by every test module."""
import os

# MainWindow builds a real SoundService; never spawn the audio engine process
# in tests (an injected process_factory still works).
os.environ.setdefault("ORGANIZER_DISABLE_SOUND", "1")
