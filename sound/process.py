"""Sound engine process: owns the audio stream, the Rust engine and the core.

``run_sound_process`` is the ``multiprocessing.Process`` target (spawn-safe).

Threads:

- **Main thread** (the caller): stages, engine and core creation, every
  ``backend.open``/``close``, ``StreamStatus``, ``Ready``, ``Stats`` every
  ``STATS_INTERVAL`` and ``engine.flush()`` on every loop turn. It is the only
  writer to the outbox. While no stream is open (a failed open or reopen) it
  also runs the idle command pump: ``engine.render`` into a scratch buffer
  (output discarded), because the engine drains its command ring only inside
  ``render``. The pump never runs while a stream is open, and it stops before
  every ``backend.open``, which runs on this same thread. Each turn it also
  checks that an open stream is still active (a stream that stopped by itself
  is closed and reported once as ``StreamStatus(False, STREAM_STOPPED, ...)``)
  and that the engine is not ``poisoned`` (a render panic: ``Failed`` and the
  process ends).
- **Control thread**: reads the inbox and calls ``core.handle``; it is the only
  thread that touches the core and the ``NativeMixer``. ``SettingsChanged`` with
  a new sample rate and ``AudioConfigChanged`` record a reopen request and wake
  the main thread. ``Shutdown`` or a closed inbox stops the process.
- **Audio callback**: ``engine.render(outdata)``, then a copy of the block for
  the recorder's writer thread while a recording runs (``sound.recording``).

A failed open never ends the process: it stays alive and silent until
``AudioConfigChanged`` or ``Shutdown``. On shutdown the backend closes (the
stream stops calling ``render``) before ``engine.close()``.
"""
from __future__ import annotations

import queue
import sys
import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, replace
from multiprocessing.connection import Connection
from typing import TYPE_CHECKING, Any, Protocol

import numpy as np

import edition
from sound.core import SoundEngineCore
from sound.devices import (
    list_output_devices, resolve_output_device, wasapi_default_output,
)
from sound.native import create_engine
from sound.native_mixer import NativeMixer
from sound.spectrum import Analyzer
from sound.protocol import (
    Analysis, AnalysisWatch,
    STREAM_STOPPED, AudioConfigChanged, Failed, Ready, RecordStart, RecordStatus,
    RecordStop, SettingsChanged, Shutdown, Stage, Stats, StreamStatus,
)
from sound.recording import WavRecorder
from sound.settings import DRIVER_WASAPI_EXCLUSIVE, SoundSettings

if TYPE_CHECKING:
    from sound.sample_loader import SampleLoader

STATS_INTERVAL = 0.25
ANALYSIS_INTERVAL = 0.05
TAP_TIMEOUT = 0.25
IDLE_PUMP_FRAMES = 256
SWITCH_INTERVAL = 0.001  # the control thread must not hold the GIL for 5 ms
_LOOP_INTERVAL = 0.05    # at most one main-loop turn (pump, flush) per 50 ms
_POLL_INTERVAL = 0.1
_CONTROL_POLL = 0.05    # the control thread also drains sampler events
IDLE_BUDGET_S = 0.004  # one prewarm pass; messages always come first
ENGINE_CRASHED = "sound engine crashed (render panic); see the engine log"

Render = Callable[[np.ndarray], None]
EngineFactory = Callable[[int, int], Any]


class AudioBackend(Protocol):
    def open(self, device: str | None, sample_rate: int, buffer_size: int,
             render: Render, exclusive: bool = False) -> None:
        """Start a stream; ``render`` fills ``outdata`` (frames x channels
        float32) in place."""

    def close(self) -> None: ...

    def is_active(self) -> bool:
        """False once an opened stream has stopped on its own."""

    def list_devices(self) -> list[str]: ...


def _refresh_portaudio(sd) -> None:
    """Re-initialise PortAudio so the device list and default output are
    current: ``sounddevice`` enumerates them once per init, and a reopen
    happens in the same process (unplug/replug, a new Windows default).
    Call only with no stream open. A failed terminate is ignored (PortAudio
    may already be down); ``initialize`` is retried once and its error is
    raised only if PortAudio could not be brought back (``open`` reports it)."""
    terminate = getattr(sd, "_terminate", None)
    initialize = getattr(sd, "_initialize", None)
    if terminate is None or initialize is None:
        return
    try:
        terminate()
    except Exception:  # noqa: BLE001 - e.g. not initialised; init below
        pass
    try:
        initialize()
    except Exception:  # noqa: BLE001 - one retry, then the open fails
        initialize()


class SoundDeviceBackend:
    """``sounddevice`` output stream, one or two channels."""

    def __init__(self):
        self._stream = None
        self.underruns = 0

    def open(self, device: str | None, sample_rate: int, buffer_size: int,
             render: Render, exclusive: bool = False) -> None:
        import sounddevice as sd  # lazy: the module must import without it

        self.close()
        _refresh_portaudio(sd)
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

        def _fill(outdata, _frames, _time, status):
            if status.output_underflow:
                self.underruns += 1
            try:
                render(outdata)
            except Exception:  # noqa: BLE001 - never kill the stream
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

    def is_active(self) -> bool:
        """The stream is open and running (``open`` starts it before
        returning; PortAudio stops it when the device goes away)."""
        stream = self._stream
        return stream is not None and bool(stream.active)

    def list_devices(self) -> list[str]:
        return list_output_devices()


@dataclass(frozen=True)
class _StreamConfig:
    device: str | None
    sample_rate: int
    buffer_size: int
    driver: str


class _SoundProcess:
    def __init__(self, inbox: Connection, outbox: Connection,
                 settings: SoundSettings, backend: AudioBackend,
                 engine_factory: EngineFactory):
        self._inbox = inbox
        self._outbox = outbox
        self._settings = settings
        self._backend = backend
        self._engine_factory = engine_factory
        self._engine = None
        self._core: SoundEngineCore | None = None
        self._loader: SampleLoader | None = None
        # Loader/core -> outbox (the main thread is the only outbox writer) and
        # loader -> core (drained by the control thread).
        self._reports: queue.SimpleQueue = queue.SimpleQueue()
        self._events: queue.SimpleQueue = queue.SimpleQueue()
        # The wanted stream: written by the control thread, read by the main.
        self._lock = threading.Lock()
        self._config = _StreamConfig(settings.device, int(settings.sample_rate),
                                     int(settings.buffer_size), settings.driver)
        self._reopen = False
        self._wake = threading.Event()
        self._stop = threading.Event()
        # Main thread only.
        self._stream_open = False
        self._open_driver = settings.driver  # driver of the last open attempt
        self._limiter_hits = 0
        self._idle_buf = np.zeros((IDLE_PUMP_FRAMES, 2), np.float32)
        # Set by the control thread, read by the audio callback.
        self._recorder: WavRecorder | None = None
        # Written by the control thread, read by the main.
        self._watch = (False, False)        # analysis on, reverb line too
        # Main thread only.
        self._analyzer = None
        self._tap = np.zeros((8192, 4), np.float32)
        self._next_analysis = 0.0
        self._heard_at = 0.0
        # Audio thread only (read by the main thread for Stats).
        self._render_errors = 0

    # -- main thread ----------------------------------------------------

    def run(self) -> None:
        control = threading.Thread(target=self._control, name="sound-control",
                                   daemon=True)
        try:
            self._send(Stage("Starting sound process", 0.1))
            s = self._settings
            self._engine = engine = self._engine_factory(int(s.sample_rate),
                                                         int(s.max_polyphony))
            self._send(Stage("Loading sound engine", 0.3))
            if edition.SAMPLER:
                from sound import sampler_part
                self._loader = sampler_part.SampleLoader(engine, self._events.put,
                                                         self._report)
            self._core = SoundEngineCore(
                lambda rate, polyphony: NativeMixer(engine, rate, polyphony),
                sampler=self._loader, report=self._report)
            # The core defaults differ from the settings.
            self._core.handle(SettingsChanged(
                int(s.sample_rate), int(s.max_polyphony), float(s.master_volume),
                float(s.pedal_volume_db), float(s.high_note_db), int(s.treble_hz),
                float(s.treble_cut_db)))
            self._send(Stage("Opening audio device", 0.8))
            self._open(self._config)
            self._send(Ready())
            control.start()
            self._loop()
        except Exception as exc:  # noqa: BLE001 - reported to the app
            try:
                self._send(Failed(str(exc) or type(exc).__name__))
            except (OSError, EOFError):
                pass
        finally:
            self._stop.set()
            if control.is_alive():
                control.join(1.0)
            try:
                self._backend.close()  # the stream stops rendering first
            except Exception:  # noqa: BLE001
                pass
            self._stop_recording()  # nothing renders any more
            if self._loader is not None:
                try:
                    self._loader.stop()  # after the stream, before the engine frees sources
                except Exception:  # noqa: BLE001
                    pass
            if self._engine is not None:
                try:
                    self._engine.close()
                except Exception:  # noqa: BLE001
                    pass

    def _loop(self) -> None:
        engine = self._engine
        next_stats = time.monotonic() + STATS_INTERVAL
        while not self._stop.is_set():
            self._wake.clear()
            if getattr(engine, "poisoned", False):
                self._send(Failed(ENGINE_CRASHED))
                return  # run() closes the backend, then the engine
            if self._reopen:
                self._reopen_stream()
            elif self._stream_open and not self._backend_active():
                self._stream_stopped()
            if not self._stream_open:
                try:
                    engine.render(self._idle_buf)  # idle pump, output discarded
                except Exception:  # noqa: BLE001
                    pass
            try:
                engine.flush()
            except Exception:  # noqa: BLE001
                pass
            try:
                self._forward_reports()
            except (OSError, EOFError):
                return  # the app is gone
            now = time.monotonic()
            try:
                self._analyse(now)
            except (OSError, EOFError):
                return  # the app is gone
            except Exception:  # noqa: BLE001 - a picture is never worth a crash
                traceback.print_exc()
            if now >= next_stats:
                try:
                    self._send(self._stats())
                except (OSError, EOFError):
                    return  # the app is gone
                next_stats = max(next_stats + STATS_INTERVAL, now)
            due = min(next_stats, self._next_analysis) if self._watch[0] else next_stats
            self._wake.wait(min(_LOOP_INTERVAL, max(0.0, due - now)))

    def _analyse(self, now: float) -> None:
        on, wet = self._watch
        if not on:
            self._analyzer = None
            return
        if now < self._next_analysis:
            return
        self._next_analysis = now + ANALYSIS_INTERVAL
        with self._lock:
            rate = self._config.sample_rate
        if self._analyzer is None or self._analyzer.sample_rate != rate:
            self._analyzer = Analyzer(rate)
        heard = 0
        while True:
            count = self._engine.read_tap(self._tap)
            if self._stream_open and count:
                self._analyzer.push(self._tap[:count])
                heard += count
            if count < len(self._tap):
                break
        # A large buffer leaves some ticks empty: only a lasting silence of the
        # tap means the stream stands still.
        if heard:
            self._heard_at = now
        if not self._stream_open or now - self._heard_at > TAP_TIMEOUT:
            self._analyzer.reset()
        left, right = self._analyzer.peaks()
        self._send(Analysis(self._analyzer.bands(0),
                            self._analyzer.bands(1) if wet else (), left, right))

    def _backend_active(self) -> bool:
        is_active = getattr(self._backend, "is_active", None)
        try:
            return True if is_active is None else bool(is_active())
        except Exception:  # noqa: BLE001
            return False

    def _stream_stopped(self) -> None:
        """The open stream stopped by itself (device unplugged): close it,
        tell the app once and let the idle pump take over."""
        try:
            self._backend.close()
        except Exception:  # noqa: BLE001
            pass
        self._stream_open = False
        self._send(StreamStatus(False, STREAM_STOPPED, self._open_driver))

    def _reopen_stream(self) -> None:
        with self._lock:
            config = self._config
            self._reopen = False
        try:
            self._backend.close()
        except Exception:  # noqa: BLE001 - a dead stream may fail to close
            pass
        self._stream_open = False
        self._open(config)

    def _open(self, config: _StreamConfig) -> None:
        self._open_driver = config.driver
        error = None
        try:
            self._backend.open(config.device, config.sample_rate, config.buffer_size,
                               self._render,
                               exclusive=(config.driver == DRIVER_WASAPI_EXCLUSIVE))
            self._stream_open = True
        except Exception as exc:  # noqa: BLE001 - reported, the process stays
            self._stream_open = False
            error = str(exc) or type(exc).__name__
        self._send(StreamStatus(self._stream_open, error, config.driver))

    def _stats(self) -> Stats:
        stats = self._engine.stats()
        hits = int(stats.limiter_hits)
        limiter_active = hits > self._limiter_hits
        self._limiter_hits = hits
        underruns = self._render_errors + int(getattr(self._backend, "underruns", 0))
        peak = float(getattr(stats, "output_peak_milli", 0)) / 1000.0
        return Stats(int(stats.active), underruns, limiter_active, peak)

    def _send(self, msg) -> None:
        self._outbox.send(msg)

    def _report(self, msg) -> None:
        """Any thread: queue ``msg`` for the main thread to send."""
        self._reports.put(msg)
        self._wake.set()

    def _forward_reports(self) -> None:
        while True:
            try:
                msg = self._reports.get_nowait()
            except queue.Empty:
                return
            self._send(msg)

    # -- control thread -------------------------------------------------

    def _control(self) -> None:
        core = self._core
        more = False  # the last idle pass left prewarm work
        try:
            while not self._stop.is_set():
                if not self._inbox.poll(0 if more else _CONTROL_POLL):
                    self._drain_events(core)
                    if not self._inbox.poll(0):
                        self._flush_pending(core)
                    more = self._idle_pass(core)
                    continue
                msg = self._inbox.recv()
                if isinstance(msg, Shutdown):
                    break
                if isinstance(msg, AudioConfigChanged):
                    self._request_reopen(device=msg.device,
                                         buffer_size=int(msg.buffer_size),
                                         driver=msg.driver)
                    continue
                if isinstance(msg, AnalysisWatch):
                    if msg.on != self._watch[0]:
                        self._engine.set_tap(msg.on)
                    self._watch = (bool(msg.on), bool(msg.wet))
                    self._wake.set()
                    continue
                if isinstance(msg, RecordStart):
                    self._start_recording(msg.path)
                    continue
                if isinstance(msg, RecordStop):
                    self._stop_recording()
                    self._report(RecordStatus(False))
                    continue
                try:
                    core.handle(msg)
                except Exception:  # noqa: BLE001 - one bad message, keep going
                    traceback.print_exc()
                if isinstance(msg, SettingsChanged):
                    with self._lock:
                        rate_changed = int(msg.sample_rate) != self._config.sample_rate
                    if rate_changed:
                        if self._recorder is not None:
                            self._stop_recording()
                            self._report(RecordStatus(
                                False, "Recording stopped: the sample rate changed"))
                        self._request_reopen(sample_rate=int(msg.sample_rate))
                self._drain_events(core)
                if not self._inbox.poll(0):
                    self._flush_pending(core)
                more = self._idle_pass(core)
        except (OSError, EOFError):
            pass  # the app closed its end: shut down
        self._stop.set()
        self._wake.set()

    def _idle_pass(self, core) -> bool:
        """Prewarm work on an empty inbox; True when more is left."""
        if self._inbox.poll(0):
            return False
        try:
            return bool(core.idle(IDLE_BUDGET_S))
        except Exception:  # noqa: BLE001 - prewarm is best effort
            traceback.print_exc()
            return False

    def _drain_events(self, core) -> None:
        while True:
            try:
                event = self._events.get_nowait()
            except queue.Empty:
                return
            try:
                core.handle(event)
            except Exception:  # noqa: BLE001 - one bad event, keep going
                traceback.print_exc()

    @staticmethod
    def _flush_pending(core) -> None:
        try:
            core.flush_pending()
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    def _request_reopen(self, **changes) -> None:
        with self._lock:
            self._config = replace(self._config, **changes)
            self._reopen = True
        self._wake.set()

    # -- recording (control thread) -------------------------------------

    def _start_recording(self, path: str) -> None:
        self._stop_recording()
        with self._lock:
            rate = self._config.sample_rate

        def report(message: str) -> None:
            recorder = self._recorder
            self._report(RecordStatus(
                recorder is not None and not recorder.failed, message))

        try:
            self._recorder = WavRecorder(path, rate, report)
        except OSError as exc:
            self._report(RecordStatus(False, str(exc)))
            return
        self._report(RecordStatus(True))

    def _stop_recording(self) -> None:
        recorder, self._recorder = self._recorder, None
        if recorder is not None:
            recorder.stop()

    # -- audio callback -------------------------------------------------

    def _render(self, out: np.ndarray) -> None:
        try:
            self._engine.render(out)
        except Exception:  # noqa: BLE001 - never kill the stream
            self._render_errors += 1
            out.fill(0)
        recorder = self._recorder
        if recorder is not None:
            recorder.push(out)


def run_sound_process(inbox: Connection, outbox: Connection, settings: SoundSettings,
                      backend_factory: Callable[[], AudioBackend] | None = None,
                      engine_factory: EngineFactory | None = None) -> None:
    """Process target: run the engine until ``Shutdown`` or the inbox closes."""
    previous_switch = sys.getswitchinterval()
    sys.setswitchinterval(SWITCH_INTERVAL)
    try:
        try:
            backend = (backend_factory or SoundDeviceBackend)()
        except Exception as exc:  # noqa: BLE001
            try:
                outbox.send(Failed(str(exc) or type(exc).__name__))
            except (OSError, EOFError):
                pass
            return
        _SoundProcess(inbox, outbox, settings, backend,
                      engine_factory or create_engine).run()
    finally:
        sys.setswitchinterval(previous_switch)
