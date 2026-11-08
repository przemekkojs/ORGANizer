"""Sound engine process: owns the audio stream and the engine core.

``run_sound_process`` is the ``multiprocessing.Process`` target (spawn-safe).
Threads: a reader thread only moves inbox messages into a ``SimpleQueue``; the
audio callback thread is the only one that touches the core and mixer (it
drains the queue, then renders); the calling thread opens/reopens/closes the
backend and sends ``Stage``/``Ready``/``Failed``/``Stats`` to the outbox.
"""
from __future__ import annotations

import os
from pathlib import Path


def default_numba_cache_dir() -> Path:
    return Path.home() / ".organizer" / "numba-cache"


def configure_numba_cache(default: str | os.PathLike | None = None) -> str:
    """Use ``NUMBA_CACHE_DIR`` if already set, else ``default`` (created)."""
    path = os.environ.setdefault(
        "NUMBA_CACHE_DIR", str(default if default is not None else default_numba_cache_dir()))
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        pass  # numba falls back to not caching
    return path


# Must run before anything imports sound.kernel (core and mixer do).
configure_numba_cache()

import queue  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from collections.abc import Callable  # noqa: E402
from multiprocessing.connection import Connection  # noqa: E402
from typing import Protocol  # noqa: E402

import numpy as np  # noqa: E402

from sound.core import SoundEngineCore  # noqa: E402
from sound.devices import (  # noqa: E402
    list_output_devices, resolve_output_device, wasapi_default_output,
)
from sound.kernel import render  # noqa: E402
from sound.mixer import Mixer  # noqa: E402
from sound.pipes import TABLE_SIZE  # noqa: E402
from sound.protocol import (  # noqa: E402
    Failed, Ready, SettingsChanged, Shutdown, Stage, Stats,
)
from sound.settings import DRIVER_WASAPI_EXCLUSIVE, SoundSettings  # noqa: E402

STATS_INTERVAL = 0.25
_POLL_INTERVAL = 0.1


class AudioBackend(Protocol):
    def open(self, device: str | None, sample_rate: int, buffer_size: int,
             callback: Callable[[int], np.ndarray],
             exclusive: bool = False) -> None: ...

    def close(self) -> None: ...

    def list_devices(self) -> list[str]: ...


class SoundDeviceBackend:
    """``sounddevice`` output stream; mono duplicated to every channel."""

    def __init__(self):
        self._stream = None
        self.underruns = 0

    def open(self, device: str | None, sample_rate: int, buffer_size: int,
             callback: Callable[[int], np.ndarray],
             exclusive: bool = False) -> None:
        import sounddevice as sd  # lazy: the module must import without it

        self.close()
        extra = None
        if exclusive:
            default = wasapi_default_output(sd)
            if default is None:
                raise RuntimeError("WASAPI is not available on this system")
            extra = sd.WasapiSettings(exclusive=True)
            target = (resolve_output_device(device, sd, DRIVER_WASAPI_EXCLUSIVE)
                      if device else default)
        else:
            target = resolve_output_device(device, sd)
        info = sd.query_devices(target, "output")
        channels = max(1, min(2, int(info["max_output_channels"])))

        def _fill(outdata, frames, _time, status):
            if status.output_underflow:
                self.underruns += 1
            try:
                mono = callback(frames)
                outdata[:] = np.asarray(mono[:frames], dtype=np.float32)[:, None]
            except Exception:
                self.underruns += 1
                outdata.fill(0)

        stream = sd.OutputStream(
            samplerate=sample_rate, blocksize=buffer_size, device=target,
            channels=channels, dtype="float32", callback=_fill,
            extra_settings=extra)
        stream.start()
        self._stream = stream

    def close(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
            finally:
                stream.close()

    def list_devices(self) -> list[str]:
        return list_output_devices()


def warm_up_kernel() -> None:
    """Compile (or load from cache) ``render`` with the mixer's dtypes."""
    render(np.zeros(16, dtype=np.float32), np.zeros(TABLE_SIZE, dtype=np.float32),
           np.zeros(1, dtype=np.int8), np.zeros(1, dtype=np.float64),
           np.zeros(1, dtype=np.float64), np.zeros(1, dtype=np.float32),
           np.zeros(1, dtype=np.float32), np.zeros(1, dtype=np.int64),
           0.01, 0.01, 1.0)


class _SoundProcess:
    def __init__(self, inbox: Connection, outbox: Connection,
                 settings: SoundSettings, backend: AudioBackend):
        self._inbox = inbox
        self._outbox = outbox
        self._settings = settings
        self._backend = backend
        self._queue: queue.SimpleQueue = queue.SimpleQueue()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._core: SoundEngineCore | None = None
        self._rate = int(settings.sample_rate)
        self._reopen_rate: int | None = None  # set by the audio thread
        self._errors = 0
        self._active = 0

    # -- calling thread -------------------------------------------------

    def run(self) -> None:
        reader = threading.Thread(target=self._read, name="sound-reader", daemon=True)
        opened = False
        try:
            self._send(Stage("Starting sound process", 0.1))
            self._core = SoundEngineCore(Mixer)
            s = self._settings
            # No audio thread yet: the core defaults differ from the settings.
            self._core.handle(SettingsChanged(int(s.sample_rate), int(s.max_polyphony),
                                              float(s.master_volume)))
            self._send(Stage("Compiling synthesis kernel", 0.3))
            warm_up_kernel()
            self._send(Stage("Opening audio device", 0.8))
            self._open()
            opened = True
            self._send(Ready())
            reader.start()
            self._loop()
        except Exception as exc:  # noqa: BLE001 - reported to the app
            try:
                self._send(Failed(str(exc) or type(exc).__name__))
            except (OSError, EOFError):
                pass
        finally:
            self._stop.set()
            if opened:
                try:
                    self._backend.close()
                except Exception:  # noqa: BLE001
                    pass
            if reader.is_alive():
                reader.join(1.0)

    def _loop(self) -> None:
        next_stats = time.monotonic() + STATS_INTERVAL
        while True:
            self._wake.wait(max(0.0, next_stats - time.monotonic()))
            self._wake.clear()
            if self._stop.is_set():
                return
            rate = self._reopen_rate
            if rate is not None:
                self._backend.close()
                self._rate = rate
                self._reopen_rate = None
                self._open()
            now = time.monotonic()
            if now >= next_stats:
                underruns = self._errors + int(getattr(self._backend, "underruns", 0))
                try:
                    self._send(Stats(self._active, underruns))
                except (OSError, EOFError):
                    return  # the app is gone
                next_stats = max(next_stats + STATS_INTERVAL, now)

    def _open(self) -> None:
        s = self._settings
        self._backend.open(s.device, self._rate, int(s.buffer_size), self._callback,
                           exclusive=(s.driver == DRIVER_WASAPI_EXCLUSIVE))

    def _send(self, msg) -> None:
        self._outbox.send(msg)

    # -- reader thread --------------------------------------------------

    def _read(self) -> None:
        try:
            while not self._stop.is_set():
                if not self._inbox.poll(_POLL_INTERVAL):
                    continue
                msg = self._inbox.recv()
                if isinstance(msg, Shutdown):
                    break
                self._queue.put(msg)
        except (OSError, EOFError):
            pass  # the app closed its end: shut down
        self._stop.set()
        self._wake.set()

    # -- audio thread ---------------------------------------------------

    def _callback(self, frames: int) -> np.ndarray:
        try:
            if self._reopen_rate is not None:
                return np.zeros(frames, dtype=np.float32)
            core = self._core
            while True:
                try:
                    msg = self._queue.get_nowait()
                except queue.Empty:
                    break
                core.handle(msg)
                if (isinstance(msg, SettingsChanged)
                        and int(msg.sample_rate) != self._rate):
                    self._reopen_rate = int(msg.sample_rate)
                    self._wake.set()
                    return np.zeros(frames, dtype=np.float32)
            out = core.process(frames)
            self._active = core.active_pipes
            return out
        except Exception:  # noqa: BLE001 - never kill the stream
            self._errors += 1
            return np.zeros(frames, dtype=np.float32)


def run_sound_process(inbox: Connection, outbox: Connection, settings: SoundSettings,
                      backend_factory: Callable[[], AudioBackend] | None = None) -> None:
    """Process target: run the engine until ``Shutdown`` or the inbox closes."""
    try:
        backend = (backend_factory or SoundDeviceBackend)()
    except Exception as exc:  # noqa: BLE001
        try:
            outbox.send(Failed(str(exc) or type(exc).__name__))
        except (OSError, EOFError):
            pass
        return
    _SoundProcess(inbox, outbox, settings, backend).run()
