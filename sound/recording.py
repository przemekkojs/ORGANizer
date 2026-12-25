"""Streams the engine's output to a 24-bit WAV file.

The audio callback only copies blocks into a bounded queue; a writer thread
converts and writes them, so a take of any length stays out of memory.
"""
from __future__ import annotations

import queue
import threading
import wave
from collections.abc import Callable
from pathlib import Path

import numpy as np

SAMPLE_BYTES = 3
MAX_DATA_BYTES = 0xFFFFFFFF - 4096  # a WAV file cannot be larger
MAX_BLOCKS = 1024  # a few seconds of audio waiting for a slow disk
SLOW_DISK = "The disk is too slow: parts of the recording were lost"


class WavRecorder:
    def __init__(self, path: str | Path, sample_rate: int,
                 report: Callable[[str], None], max_blocks: int = MAX_BLOCKS):
        """OSError when the file cannot be created. ``report`` gets at most one
        message for lost blocks and one for a failed write (the recording is
        then over: ``failed`` is True)."""
        self.sample_rate = sample_rate
        self.failed = False
        self._report = report
        self._dropped = False
        self._closing = threading.Event()
        self._written = 0
        self._file = open(path, "wb")  # noqa: SIM115 - closed by the writer
        self._wave = wave.open(self._file, "wb")
        self._channels: int | None = None
        self._blocks: queue.Queue = queue.Queue(max_blocks)
        self._thread = threading.Thread(target=self._run, name="sound-record",
                                        daemon=True)
        self._thread.start()

    def push(self, block: np.ndarray) -> None:
        """Audio thread: copy and enqueue, or drop. ``block`` is (frames, channels)."""
        if self.failed or self._closing.is_set():
            return
        try:
            self._blocks.put_nowait(block.copy())
        except queue.Full:
            if not self._dropped:
                self._dropped = True
                self._report(SLOW_DISK)

    def stop(self) -> None:
        """Write what is queued and close the file."""
        self._closing.set()
        self._thread.join()

    def _run(self) -> None:
        try:
            while True:
                try:
                    block = self._blocks.get(timeout=0.05)
                except queue.Empty:
                    if self._closing.is_set():
                        break
                    continue
                self._write(block)
        except Exception as exc:  # noqa: BLE001 - disk full, device gone
            self.failed = True
            self._report(f"Recording stopped: {exc}")
        finally:
            self._close()

    def _write(self, block: np.ndarray) -> None:
        if self._channels is None:
            self._set_format(block.shape[1])
        values = (np.clip(block, -1.0, 1.0) * 8388607.0).astype("<i4")
        data = values.reshape(-1, 1).view(np.uint8)[:, :SAMPLE_BYTES].tobytes()
        if self._written + len(data) > MAX_DATA_BYTES:
            raise OSError("the WAV file reached its 4 GB limit")
        self._wave.writeframes(data)  # keeps the header valid as it grows
        self._file.flush()
        self._written += len(data)

    def _set_format(self, channels: int) -> None:
        self._channels = channels
        self._wave.setnchannels(channels)
        self._wave.setsampwidth(SAMPLE_BYTES)
        self._wave.setframerate(self.sample_rate)

    def _close(self) -> None:
        try:
            if self._channels is None:
                self._set_format(2)
            self._wave.close()
        except Exception:  # noqa: BLE001 - already failing
            pass
        try:
            self._file.close()
        except OSError:
            pass
