"""The app side of the fit process."""
import os
import subprocess
import sys
import textwrap
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from organizer.services.fit_session import FitSession  # noqa: E402
from sound.fit.protocol import FitFailed, FitProgress, FitRequest, FitResult  # noqa: E402
from tests.fit_fakes import FakeFitProcess  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
REQUEST = FitRequest("root", "imp/v.voice", "flute", "8", 0)
RESULT = FitResult(tuple((0.0,) * 32 for _ in range(6)), 0.0, 0.5, 1.0, (36,), (), 0, ())


@pytest.fixture
def env():
    QApplication.instance() or QApplication([])
    processes = []

    def factory(request):
        processes.append(FakeFitProcess(request))
        return processes[-1]

    session = FitSession(factory)
    seen = []
    session.progress.connect(lambda d, t: seen.append(("progress", d, t)))
    session.done.connect(lambda r: seen.append(("done", r)))
    session.failed.connect(lambda m: seen.append(("failed", m)))
    yield session, processes, seen
    session.cancel()


def test_progress_then_done(env):
    session, processes, seen = env
    session.start(REQUEST)
    assert session.busy and processes[0].request == REQUEST
    processes[0].messages += [FitProgress(1, 2), RESULT]
    session.poll()
    assert seen == [("progress", 1, 2), ("done", RESULT)]
    assert not session.busy and processes[0].closed
    session.poll()
    assert len(seen) == 2


def test_failed_message(env):
    session, processes, seen = env
    session.start(REQUEST)
    processes[0].messages.append(FitFailed("No tone."))
    session.poll()
    assert seen == [("failed", "No tone.")] and not session.busy


def test_a_dead_process_fails_once(env):
    session, processes, seen = env
    session.start(REQUEST)
    processes[0].alive = False
    session.poll()
    session.poll()
    assert seen == [("failed", "The fit process stopped unexpectedly.")]
    assert not session.busy


def test_a_reply_sent_just_before_the_end_is_read(env):
    session, processes, seen = env
    session.start(REQUEST)
    processes[0].messages.append(RESULT)
    processes[0].alive = False
    session.poll()
    assert seen == [("done", RESULT)]


def test_cancel_terminates_and_stays_silent(env):
    session, processes, seen = env
    session.start(REQUEST)
    processes[0].messages.append(RESULT)
    session.cancel()
    session.poll()
    assert processes[0].terminated and processes[0].closed
    assert seen == [] and not session.busy


def test_start_replaces_a_running_fit(env):
    session, processes, _seen = env
    session.start(REQUEST)
    session.start(REQUEST)
    assert processes[0].terminated and len(processes) == 2


def test_a_process_that_cannot_start_fails(env):
    _session, _processes, _seen = env

    def factory(request):
        raise OSError("no more processes")

    session = FitSession(factory)
    seen = []
    session.failed.connect(seen.append)
    session.start(REQUEST)
    assert seen == ["The fit process could not start: no more processes"]
    assert not session.busy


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

    import organizer.services.fit_session as fit_session
    from sound.fit.protocol import FitRequest

    HEAVY = ("numpy", "organ_engine", "sound.fit.fitter")
    assert not [m for m in HEAVY if m in sys.modules], "import"
    fit_session._SpawnedFit(FitRequest("r", "a/b.voice", "flute", None, 0)).close()
    target = started[0]
    assert (target.__module__, target.__name__) == ("sound.fit.worker", "run"), target
    assert not [m for m in HEAVY if m in sys.modules], "spawn"
    print("ok")
""")


def test_the_app_process_never_imports_the_heavy_modules():
    result = subprocess.run(
        [sys.executable, "-E", "-c", _SCRIPT.format(root=str(ROOT))], cwd=ROOT,
        capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"
