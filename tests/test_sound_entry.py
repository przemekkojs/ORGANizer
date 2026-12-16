"""The app process never imports numpy, numba or the native engine: the spawn
target is ``sound.entry.run``."""
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

_SCRIPT = textwrap.dedent("""
    import multiprocessing, sys
    sys.path.insert(0, {root!r})

    real = multiprocessing.get_context("spawn")
    started = []

    class FakeProcess:
        def __init__(self, target, args, name, daemon):
            self.target = target

        def start(self):
            started.append(self.target)

    class Ctx:
        Pipe = staticmethod(real.Pipe)
        Process = FakeProcess

    multiprocessing.get_context = lambda method=None: Ctx()

    import organizer.services.sound_service as service
    from sound.settings import SoundSettings

    HEAVY = ("numba", "numpy", "organ_engine")
    assert not [m for m in HEAVY if m in sys.modules], "import"
    service._SpawnedProcess(SoundSettings()).close()
    target = started[0]
    assert (target.__module__, target.__name__) == ("sound.entry", "run"), target
    assert not [m for m in HEAVY if m in sys.modules], "spawn"
    assert "sound.process" not in sys.modules
    print("ok")
""")


def test_parent_process_never_imports_numba():
    result = subprocess.run(
        [sys.executable, "-E", "-c", _SCRIPT.format(root=str(ROOT))], cwd=ROOT,
        capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


def test_entry_run_delegates_to_run_sound_process(monkeypatch):
    import sound.entry
    import sound.process

    calls = []
    monkeypatch.setattr(sound.process, "run_sound_process",
                        lambda *args: calls.append(args))
    sound.entry.run("in", "out", "settings", "factory", "engines")
    assert calls == [("in", "out", "settings", "factory", "engines")]
    sound.entry.run("in", "out", "settings")
    assert calls[-1] == ("in", "out", "settings", None, None)
