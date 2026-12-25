"""App side of the import worker: spawn, poll, signals, cancel, kill and repair.

The worker (``voicelib.worker.run``) is a separate process so the app never imports
numpy. Replies carry the request id; replies to superseded requests are dropped.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from PySide6.QtCore import QObject, QTimer, Signal

from voicelib.importer import ImportChoices
from voicelib.worker_protocol import (
    BuildPreview, Cancel, Cancelled, CompassDone, CompassJob, Failed, ImportDone, ImportSourceSpec, OpenSource,
    PreviewReady, ProgressReport, Recompute, RunImport, Shutdown, SourceOpened,
    TotalsReady)
from voicelib.worker_repair import library_snapshot, repair_after_kill

logger = logging.getLogger(__name__)

CANCEL_GRACE_S = 15.0
POLL_MS = 50


class WorkerHandle(Protocol):
    def send(self, msg: Any) -> None: ...
    def poll(self) -> bool: ...
    def recv(self) -> Any: ...
    def is_alive(self) -> bool: ...
    def terminate(self) -> None: ...
    def join(self, timeout: float | None = None) -> None: ...
    def close(self) -> None: ...


ProcessFactory = Callable[[], WorkerHandle]


class _SpawnedWorker:
    """``voicelib.worker.run`` in a ``spawn`` child with two one-way pipes."""

    def __init__(self) -> None:
        import multiprocessing

        from voicelib.worker import run

        ctx = multiprocessing.get_context("spawn")
        inbox, self._to_worker = ctx.Pipe(duplex=False)
        self._from_worker, outbox = ctx.Pipe(duplex=False)
        self._process = ctx.Process(target=run, args=(inbox, outbox),
                                    name="organizer-import", daemon=True)
        try:
            self._process.start()
        finally:
            inbox.close()
            outbox.close()

    def send(self, msg: Any) -> None:
        self._to_worker.send(msg)

    def poll(self) -> bool:
        return self._from_worker.poll()

    def recv(self) -> Any:
        return self._from_worker.recv()

    def is_alive(self) -> bool:
        return self._process.is_alive()

    def terminate(self) -> None:
        self._process.terminate()

    def join(self, timeout: float | None = None) -> None:
        self._process.join(timeout)

    def close(self) -> None:
        for conn in (self._to_worker, self._from_worker):
            try:
                conn.close()
            except OSError:
                pass


class ImportSession(QObject):
    source_opened = Signal(object)
    progress = Signal(object)
    preview_ready = Signal(object)
    totals_ready = Signal(object)
    import_done = Signal(object)
    compass_done = Signal(object)
    cancelled = Signal(int)
    failed = Signal(str, str)  # kind, message ("crash" when the worker died)

    def __init__(self, process_factory: ProcessFactory | None = None, parent=None) -> None:
        super().__init__(parent)
        self._factory: ProcessFactory = process_factory or _SpawnedWorker
        self._handle: WorkerHandle | None = None
        self._next_id = 0
        self._pending: dict[int, str] = {}  # request id -> kind, until its final reply
        self._latest: dict[str, int] = {}  # kind -> newest request id
        self._cancelling: set[int] = set()
        self._import: tuple[int, Path, frozenset[str], str | None] | None = None
        self._poll = QTimer(self)
        self._poll.setInterval(POLL_MS)
        self._poll.timeout.connect(self._on_poll)
        self._grace = QTimer(self)
        self._grace.setSingleShot(True)
        self._grace.timeout.connect(self._grace_expired)

    # -- requests ------------------------------------------------------

    @property
    def busy(self) -> bool:
        return bool(self._pending)

    def open_source(self, spec: ImportSourceSpec) -> int:
        return self._request("open", lambda rid: OpenSource(rid, spec))

    def build_preview(self, definition: str, perspective: str | None,
                      library_root: Path) -> int:
        previous = self._latest.get("preview")
        if previous in self._pending:
            self._send_quietly(Cancel(previous))  # superseded: stop it early
        return self._request("preview", lambda rid: BuildPreview(
            rid, definition, perspective, str(library_root)))

    def recompute(self, selected: frozenset[int], extend: frozenset[int] = frozenset(),
                  multiple_releases: bool = True, tremmed: bool = True) -> int:
        return self._request("totals", lambda rid: Recompute(
            rid, frozenset(selected), frozenset(extend), multiple_releases, tremmed))

    def compass_job(self, library_root: Path, items: tuple[tuple[str, bool], ...]) -> int:
        """Extend/regenerate (True) or remove (False) the generated pipes of voices."""
        return self._request("compass", lambda rid: CompassJob(
            rid, str(library_root), tuple(items)))

    def run_import(self, choices: ImportChoices, library_root: Path,
                   extend_compass: frozenset[int]) -> int:
        root = Path(library_root)
        before = library_snapshot(root)
        rid = self._request("import", lambda r: RunImport(
            r, choices, str(root), frozenset(extend_compass)))
        replace = choices.replace_folder if choices.mode == "replace" else None
        self._import = (rid, root, before, replace)
        return rid

    def cancel(self) -> None:
        if not self._pending:
            return
        rid = max(self._pending)
        if rid in self._cancelling:
            return
        self._cancelling.add(rid)
        self._send_quietly(Cancel(rid))
        self._grace.start(max(1, int(CANCEL_GRACE_S * 1000)))

    def shutdown(self) -> None:
        self._poll.stop()
        self._grace.stop()
        handle, self._handle = self._handle, None
        running_import = self._import
        self._pending.clear()
        self._cancelling.clear()
        self._import = None
        if handle is not None:
            try:
                handle.send(Shutdown())
            except (OSError, ValueError, EOFError):
                pass
            self._stop_process(handle, graceful=2.0)
        if running_import is not None:
            _rid, root, before, replace = running_import
            try:
                repair_after_kill(root, before, replace)
            except OSError:
                pass

    # -- plumbing ------------------------------------------------------

    def _request(self, kind: str, build: Callable[[int], Any]) -> int:
        if self._handle is not None and not self._pending and not self._handle.is_alive():
            self._stop_process(self._handle, graceful=0.0)  # died while idle
            self._handle = None
        if self._handle is None:
            self._handle = self._factory()
        self._next_id += 1
        rid = self._next_id
        self._pending[rid] = kind
        self._latest[kind] = rid
        try:
            self._handle.send(build(rid))
        except (OSError, ValueError, EOFError):
            pass  # the poll finds the dead worker and reports it
        if not self._poll.isActive():
            self._poll.start()
        return rid

    def _send_quietly(self, msg: Any) -> None:
        if self._handle is None:
            return
        try:
            self._handle.send(msg)
        except (OSError, ValueError, EOFError):
            pass

    def _on_poll(self) -> None:
        handle = self._handle
        if handle is None:
            self._poll.stop()
            return
        try:
            while handle is self._handle and handle.poll():
                self._dispatch(handle.recv())
        except (EOFError, OSError):
            pass
        if handle is self._handle and self._pending and not handle.is_alive():
            try:  # replies sent just before the end
                while handle.poll():
                    self._dispatch(handle.recv())
            except (EOFError, OSError):
                pass
            if self._pending:
                self._kill("The import worker stopped unexpectedly.")
        if not self._pending and self._handle is not None:
            self._grace.stop()

    def _dispatch(self, message: Any) -> None:
        rid = getattr(message, "request_id", None)
        kind = self._pending.get(rid)
        if kind is None:
            return
        if isinstance(message, ProgressReport):
            if rid == max(self._pending):
                self.progress.emit(message)
            return
        del self._pending[rid]
        self._cancelling.discard(rid)
        if not self._cancelling:
            self._grace.stop()
        if self._import is not None and self._import[0] == rid:
            self._import = None
        if self._latest.get(kind) != rid:
            return  # superseded
        if isinstance(message, SourceOpened):
            self.source_opened.emit(message)
        elif isinstance(message, PreviewReady):
            self.preview_ready.emit(message)
        elif isinstance(message, TotalsReady):
            self.totals_ready.emit(message)
        elif isinstance(message, ImportDone):
            self.import_done.emit(message)
        elif isinstance(message, CompassDone):
            self.compass_done.emit(message)
        elif isinstance(message, Cancelled):
            self.cancelled.emit(rid)
        elif isinstance(message, Failed):
            self.failed.emit(message.kind, message.message)

    def _grace_expired(self) -> None:
        self._on_poll()  # a reply that already arrived wins over the kill
        if self._cancelling & set(self._pending):
            self._kill("The import did not stop in time and was ended.")

    def _kill(self, reason: str) -> None:
        handle, self._handle = self._handle, None
        self._poll.stop()
        self._grace.stop()
        user_cancelled = bool(self._cancelling & set(self._pending))
        cancelled_ids = sorted(self._cancelling & set(self._pending))
        running_import = self._import
        self._pending.clear()
        self._cancelling.clear()
        self._import = None
        if handle is not None:
            self._stop_process(handle, graceful=0.0)
        if running_import is not None:
            _rid, root, before, replace = running_import
            try:
                for line in repair_after_kill(root, before, replace):
                    logger.warning("import repair: %s", line)
            except OSError as error:
                logger.warning("import repair failed: %s", error)
        if user_cancelled:
            self.cancelled.emit(cancelled_ids[-1])
        else:
            self.failed.emit("crash", reason)

    @staticmethod
    def _stop_process(handle: WorkerHandle, graceful: float) -> None:
        try:
            if graceful:
                handle.join(graceful)
            if handle.is_alive():
                handle.terminate()
                handle.join(2.0)
        except (OSError, ValueError):
            pass
        handle.close()
