"""Progress reports and cancelling for long imports."""
import threading
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class Progress:
    phase: str
    done: int
    total: int
    bytes_done: int = 0
    bytes_total: int = 0
    current: str = ""
    item: int = 0  # "extend": which voice (1-based) of ``items``
    items: int = 0
    name: str = ""  # "extend": the voice being worked on


ProgressFn = Callable[[Progress], None]


class ImportCancelled(Exception):
    pass


class CancelToken:
    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def check(self) -> None:
        if self.cancelled:
            raise ImportCancelled()
