"""App side of the fit process: spawn, poll, signals, cancel.

The process (``sound.fit.worker.run``) keeps numpy out of the app. It handles one
request and writes nothing, so cancelling is terminating it.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

from PySide6.QtCore import QObject, QTimer, Signal

from sound.fit.protocol import FitFailed, FitProgress, FitRequest, FitResult

POLL_MS = 50


class FitHandle(Protocol):
    def poll(self) -> bool: ...
    def recv(self) -> Any: ...
    def is_alive(self) -> bool: ...
    def terminate(self) -> None: ...
    def join(self, timeout: float | None = None) -> None: ...
    def close(self) -> None: ...


class _SpawnedFit:
    """``sound.fit.worker.run`` in a ``spawn`` child with a one-way pipe back."""

    def __init__(self, request: FitRequest) -> None:
        import multiprocessing

        from sound.fit.worker import run

        ctx = multiprocessing.get_context("spawn")
        self._from_worker, outbox = ctx.Pipe(duplex=False)
        self._process = ctx.Process(target=run, args=(outbox, request),
                                    name="organizer-fit", daemon=True)
        try:
            self._process.start()
        finally:
            outbox.close()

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
        self._from_worker.close()


class FitSession(QObject):
    progress = Signal(int, int)
    done = Signal(object)  # FitResult
    failed = Signal(str)

    def __init__(self, process_factory: Callable[[FitRequest], FitHandle] | None = None,
                 parent=None) -> None:
        super().__init__(parent)
        self._factory = process_factory or _SpawnedFit
        self._handle: FitHandle | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self.poll)

    @property
    def busy(self) -> bool:
        return self._handle is not None

    def start(self, request: FitRequest) -> None:
        self.cancel()
        try:
            self._handle = self._factory(request)
        except (OSError, RuntimeError) as error:
            self.failed.emit(f"The fit process could not start: {error}")
            return
        self._timer.start()

    def cancel(self) -> None:
        """Stop a running fit; no signal follows."""
        self._end()

    def poll(self) -> None:
        handle = self._handle
        if handle is None:
            return
        alive = handle.is_alive()  # first: a reply sent before the end is still read
        try:
            while handle is self._handle and handle.poll():
                self._dispatch(handle.recv())
        except (EOFError, OSError):
            pass
        if handle is self._handle and not alive:
            self._end()
            self.failed.emit("The fit process stopped unexpectedly.")

    def _dispatch(self, message: Any) -> None:
        if isinstance(message, FitProgress):
            self.progress.emit(message.done, message.total)
        elif isinstance(message, FitResult):
            self._end()
            self.done.emit(message)
        elif isinstance(message, FitFailed):
            self._end()
            self.failed.emit(message.message)

    def _end(self) -> None:
        handle, self._handle = self._handle, None
        self._timer.stop()
        if handle is None:
            return
        try:
            if handle.is_alive():
                handle.terminate()
            handle.join(2.0)
        except (OSError, ValueError):
            pass
        handle.close()
