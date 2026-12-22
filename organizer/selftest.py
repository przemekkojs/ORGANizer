"""``--self-test REPORT SAMPLE_ROOT LIBRARY_ROOT``: check the two child
processes (sound engine, sample-set import) and write a JSON report.

The packaged app has no console, so nothing is printed; the exit code is 0
only when both checks passed."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any, Callable

TIMEOUT_S = 60.0


def _receive(child: Any, deadline: float) -> Any:
    while time.monotonic() < deadline:
        if child.poll():
            return child.recv()
        if not child.is_alive():
            raise RuntimeError("the child process ended")
        time.sleep(0.02)
    raise TimeoutError("no answer from the child process")


def _reply(child: Any, request: Any, done: Callable[[Any], bool]) -> Any:
    """Send ``request`` and wait for the message ``done`` accepts. The time
    limit is for silence: a long import keeps reporting its progress."""
    child.send(request)
    while True:
        message = _receive(child, time.monotonic() + TIMEOUT_S)
        if done(message):
            return message


def _finish(child: Any, shutdown: Any) -> None:
    try:
        child.send(shutdown)
    except OSError:
        pass
    child.join(10.0)
    if child.is_alive():
        child.terminate()
    child.close()


def _check_sound() -> str:
    from organizer.services.sound_service import _SpawnedProcess
    from sound import protocol
    from sound.settings import SoundSettings

    engine = _SpawnedProcess(SoundSettings())
    try:
        deadline = time.monotonic() + TIMEOUT_S
        ready, stream = False, None
        while not (ready and stream):
            message = _receive(engine, deadline)
            if isinstance(message, protocol.Failed):
                raise RuntimeError(message.error)
            if isinstance(message, protocol.Ready):
                ready = True
            elif isinstance(message, protocol.StreamStatus):
                if not message.open:
                    raise RuntimeError(f"audio stream: {message.error}")
                stream = message.driver
        return f"engine ready, audio stream open ({stream})"
    finally:
        _finish(engine, protocol.Shutdown())


def _check_import(sample_root: Path, library_root: Path) -> str:
    from organizer.services.import_session import _SpawnedWorker
    from voicelib import worker_protocol as wp
    from voicelib.importer import ImportChoices

    worker = _SpawnedWorker()

    def ask(request: Any, reply: type) -> Any:
        def done(message: Any) -> bool:
            if isinstance(message, wp.Failed):
                raise RuntimeError(message.message)
            return isinstance(message, reply)

        return _reply(worker, request, done)

    try:
        spec = wp.ImportSourceSpec("installed", root=str(sample_root))
        entries = ask(wp.OpenSource(1, spec), wp.SourceOpened).entries
        if not entries:
            raise RuntimeError(f"no organ definition in {sample_root}")
        preview = ask(wp.BuildPreview(2, str(entries[0].path), None, str(library_root)),
                      wp.PreviewReady).summary
        choices = ImportChoices(frozenset(v.stop_id for v in preview.voices if v.selected))
        done = ask(wp.RunImport(3, choices, str(library_root), frozenset()), wp.ImportDone)
        if not done.report.voices:
            raise RuntimeError("no voice was imported")
        return f"imported {len(done.report.voices)} voices from {preview.organ}"
    finally:
        _finish(worker, wp.Shutdown())


def _outcome(check: Callable[[], str]) -> dict:
    try:
        return {"ok": True, "detail": check()}
    except Exception as exc:  # the report is the only way out of a windowed app
        return {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}


def run(report: Path, sample_root: Path, library_root: Path) -> int:
    results = {
        "sound": _outcome(_check_sound),
        "import": _outcome(lambda: _check_import(sample_root, library_root)),
    }
    results["frozen"] = bool(getattr(sys, "frozen", False))
    report.write_text(json.dumps(results, indent=2), encoding="utf-8")
    return 0 if results["sound"]["ok"] and results["import"]["ok"] else 1


def main() -> int:
    """``sys.argv`` is ``[program, "--self-test", report, sample_root, library_root]``."""
    if len(sys.argv) != 5:
        return 2
    return run(*(Path(arg).resolve() for arg in sys.argv[2:]))
