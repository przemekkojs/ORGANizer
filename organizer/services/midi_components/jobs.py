import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, Signal, Slot

logger = logging.getLogger("organizer.services.midi_service")


class TaskSignals(QObject):
    completed = Signal(str, object, object)
    progress = Signal(str)


class Task(QRunnable):
    def __init__(
        self,
        kind: str,
        operation: Callable[[], Any],
        signals: TaskSignals,
    ) -> None:
        super().__init__()
        self.kind = kind
        self.operation = operation
        self.signals = signals

    @Slot()
    def run(self) -> None:
        result = None
        error = None
        try:
            result = self.operation()
        except Exception as exc:
            # LOG: logger.exception("MIDI background operation failed")
            error = str(exc)
        self.signals.completed.emit(self.kind, result, error)
