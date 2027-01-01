"""``--self-test REPORT SAMPLE_ROOT LIBRARY_ROOT``: check the two child
processes (sound engine, sample-set import), the app's window and the edition, and write a JSON
report. What the edition does not have is reported as skipped.

The packaged app has no console, so nothing is printed; the exit code is 0
only when every check passed. On a machine without an audio device (a CI
runner) `ORGANIZER_SELF_TEST_NO_AUDIO=1` accepts a stream that did not open."""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Callable

import edition

TIMEOUT_S = 60.0
NO_AUDIO_ENV = "ORGANIZER_SELF_TEST_NO_AUDIO"
_ABSENT = {"ok": True, "detail": "not in this edition"}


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
                if message.open:
                    stream = f"audio stream open ({message.driver})"
                elif os.environ.get(NO_AUDIO_ENV) == "1":
                    stream = f"no audio stream ({message.error})"
                else:
                    raise RuntimeError(f"audio stream: {message.error}")
        return f"engine ready, {stream}"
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


def _check_app() -> str:
    """The MIDI library loads and the main window builds, without a screen and
    in a temporary home folder: the user's settings are not touched."""
    import rtmidi  # noqa: F401

    saved = dict(os.environ)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as home:
        os.environ.update(HOME=home, USERPROFILE=home, LOCALAPPDATA=home,
                          ORGANIZER_DISABLE_SOUND="1")
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PySide6.QtWidgets import QApplication

            from organizer.ui.main_window import MainWindow
            from organizer.ui.theming.bootstrap import install_theme
            from organizer.ui.theming.settings import UiSettings

            application = QApplication.instance() or QApplication([])
            settings = UiSettings()
            install_theme(application, settings)
            window = MainWindow(ui_settings=settings)
            window.close()
            return "MIDI library loaded, main window built"
        finally:
            os.environ.clear()
            os.environ.update(saved)


def _importable(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except ModuleNotFoundError:  # its package is missing too
        return False


def _check_excluded(names: Iterable[str] | None = None) -> str:
    names = list(edition.EXCLUDED if names is None else names)
    found = [name for name in names if _importable(name)]
    if found:
        raise RuntimeError(f"can be imported: {', '.join(found)}")
    return f"{len(names)} excluded modules are absent"


def _check_limits() -> str:
    """The engine was compiled for this edition's limits and enforces them."""
    from sound import native

    module = native.load_native()
    built = (module.MAX_VOICES, module.MAX_POLYPHONY)
    wanted = (edition.MAX_VOICES, edition.MAX_POLYPHONY)
    if built != wanted:
        raise RuntimeError(f"engine built for voices, polyphony {built}, not {wanted}")
    if not edition.SYNTH:
        return f"compiled limits: {built[0]} voices, {built[1]} pipes"
    import numpy as np

    from sound.synth import layout

    tables = np.zeros((len(layout.BANDS), layout.TABLE_LEN), np.float32)
    statics = np.zeros(layout.STATIC_LEN, np.float32)
    engine = module.Engine(48000, 1)
    try:
        for voice in range(edition.MAX_VOICES):
            engine.add_synth(tables, statics, 0, 48000, voice)
        # One voice more, numbered past the fixed voices (they hold no place).
        try:
            engine.add_synth(tables, statics, 0, 48000, 1000)
        except ValueError:
            return f"{built[0]} voices enforced, polyphony up to {built[1]}"
        raise RuntimeError(f"the engine took more than {built[0]} voices")
    finally:
        engine.close()


def _edition_report() -> dict:
    return {"ok": True, "detail": f"{edition.NAME} edition", "name": edition.NAME,
            "capabilities": {"synth": edition.SYNTH, "sampler": edition.SAMPLER,
                             "voice_params": edition.VOICE_PARAMS, "fit": edition.FIT},
            "limits": {"max_voices": edition.MAX_VOICES,
                       "max_polyphony": edition.MAX_POLYPHONY}}


def _outcome(check: Callable[[], str]) -> dict:
    try:
        return {"ok": True, "detail": check()}
    except Exception as exc:  # the report is the only way out of a windowed app
        return {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}


def run(report: Path, sample_root: Path, library_root: Path) -> int:
    results = {
        "edition": _edition_report(),
        "excluded": _outcome(_check_excluded),
        "limits": _outcome(_check_limits) if edition.sound() else dict(_ABSENT),
        "sound": _outcome(_check_sound) if edition.sound() else dict(_ABSENT),
        "import": (_outcome(lambda: _check_import(sample_root, library_root))
                   if edition.library() else dict(_ABSENT)),
        "app": _outcome(_check_app),
    }
    passed = all(result["ok"] for result in results.values())
    # PyInstaller sets sys.frozen; Nuitka defines __compiled__ in each module.
    results["frozen"] = bool(getattr(sys, "frozen", False)) or "__compiled__" in globals()
    report.write_text(json.dumps(results, indent=2), encoding="utf-8")
    return 0 if passed else 1


def main() -> int:
    """``sys.argv`` is ``[program, "--self-test", report, sample_root, library_root]``."""
    if len(sys.argv) != 5:
        return 2
    return run(*(Path(arg).resolve() for arg in sys.argv[2:]))
