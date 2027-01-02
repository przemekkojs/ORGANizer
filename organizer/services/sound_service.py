"""Qt facade for the sound engine process.

Owns the engine process and its two pipes, observes ``OrganService.state``
and forwards keyboard notes from the driver tap. Threads:

- Qt thread: ``start``/``stop``/``apply_settings``/``sync*`` and the 30 ms
  ``poll`` timer (drains engine -> app messages, emits the signals).
- MIDI input thread: the tap listener only does a non-blocking
  ``SimpleQueue.put`` (or drops the note when the engine is not ready).
- Sender thread (one per process): the only place that calls ``send`` on the
  app -> engine pipe, so a full pipe never blocks the Qt or MIDI thread and
  every message keeps its order.

A device, buffer size or driver change reopens the audio stream inside the
running process (``AudioConfigChanged``). The status is RUNNING only while the
process is ready and its last ``StreamStatus`` was open; the registry, drawn
state and notes are mirrored whenever it is ready, stream or not. A *failed
open* in WASAPI exclusive mode falls back to shared; a stream that stops by
itself and a fatal ``Failed`` never change the saved driver.

The profile's engine mode decides whether there is a process at all
(``"off"``, or a mode that cannot run yet, has none). ``FullSync`` is sent on
``Ready`` (start/restart) and by ``sync_registry`` (profile replaced or mode
changed); everything else, tuning and swell/tremolo modulation included, is
incremental and diffed against the last sent snapshot. Every new process starts clean, so held
notes are released implicitly on stop/restart/crash. ``ReleaseAll`` is sent
when the MIDI service resets its note inputs (``note_inputs_reset``: rescan
start/end, endpoint (re)connect/configure, shutdown).
"""
from __future__ import annotations

import logging
import os
import queue
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Protocol

from PySide6.QtCore import QObject, QTimer, Signal

from voicelib.library import default_library_root
from voicelib.reverbs import ReverbLibrary

from organizer.services.auto_volume import MEASURE_MS, chord, new_master
from organizer.models.aux_registers import (
    ALL_KEYBOARDS, FLOATING_BASS, FLOATING_MELODY, accessory_key, couple_key, stop_key)
from organizer.models.engine_options import effective_engine_mode, read_temperament, read_tuning_a4
from organizer.models.synth_fit import applied_overrides
import edition
from sound.expression import DEFAULT_SWELL_DEPTH_DB, DEFAULT_SWELL_SHAPE
from sound.protocol import (
    STREAM_STOPPED,
    Analysis,
    AnalysisWatch,
    AudioConfigChanged,
    DrawnState,
    Failed,
    FullSync,
    KeyboardModulation,
    KeyboardsChanged,
    LoadCancel,
    LoadFinished,
    LoadProgress,
    KeyboardPlacement, PlacementChanged, ModulationChanged,
    NoteEvent,
    Ready,
    ReleaseAll,
    SamplerConfig,
    ReverbChanged,
    SamplerStatus,
    SettingsChanged,
    Shutdown,
    Stage,
    Stats,
    StreamStatus,
    TuningChanged,
    VoiceAdded,
    VoiceChanged,
    VoiceRemoved,
    VoiceSample,
    Feed,
    SectionChanged,
    SectionEntry,
    UnisonNote,
    RecordStart,
    RecordStatus,
    RecordStop,
)
from sound.section import ACCESSORIES, STOPS, feed_range, fixed
from sound.reverb.bank import KIND_LIBRARY, LIBRARY_PREFIX, ReverbEntry, builtin_entries
from sound.settings import DRIVER_SHARED, DRIVER_WASAPI_EXCLUSIVE, SoundSettings, SoundSettingsStore, default_settings_path

logger = logging.getLogger(__name__)

DISABLE_ENV = "ORGANIZER_DISABLE_SOUND"
POLL_INTERVAL_MS = 30
JOIN_TIMEOUT = 2.0
_STOP_SENDER = object()

STOPPED = "stopped"
STARTING = "starting"
RUNNING = "running"
ERROR = "error"


class SoundProcessHandle(Protocol):
    """A started engine process and its app-side pipe ends."""

    def send(self, msg: Any) -> None: ...
    def poll(self) -> bool: ...
    def recv(self) -> Any: ...
    def is_alive(self) -> bool: ...
    def join(self, timeout: float | None = None) -> None: ...
    def terminate(self) -> None: ...
    def close(self) -> None: ...


ProcessFactory = Callable[[SoundSettings], SoundProcessHandle]


class _SpawnedProcess:
    """``sound.entry.run`` in a ``spawn`` child with two one-way pipes.

    The target is the light ``sound.entry`` module, so this process never
    imports numpy or the native engine; the child imports ``sound.process``."""

    def __init__(self, settings: SoundSettings) -> None:
        import multiprocessing

        from sound.entry import run

        ctx = multiprocessing.get_context("spawn")
        engine_inbox, self._to_engine = ctx.Pipe(duplex=False)
        self._from_engine, engine_outbox = ctx.Pipe(duplex=False)
        self._process = ctx.Process(
            target=run,
            args=(engine_inbox, engine_outbox, settings),
            name="organizer-sound",
            daemon=True,
        )
        try:
            self._process.start()
        finally:
            # The child owns these now; the parent must not keep them open.
            engine_inbox.close()
            engine_outbox.close()

    def send(self, msg: Any) -> None:
        self._to_engine.send(msg)

    def poll(self) -> bool:
        return self._from_engine.poll()

    def recv(self) -> Any:
        return self._from_engine.recv()

    def is_alive(self) -> bool:
        return self._process.is_alive()

    def join(self, timeout: float | None = None) -> None:
        self._process.join(timeout)

    def terminate(self) -> None:
        self._process.terminate()

    def close(self) -> None:
        for conn in (self._to_engine, self._from_engine):
            try:
                conn.close()
            except OSError:
                pass


def _settings_message(settings: SoundSettings) -> SettingsChanged:
    return SettingsChanged(
        int(settings.sample_rate), int(_capped(settings).max_polyphony),
        float(settings.master_volume), float(settings.pedal_volume_db),
        float(settings.high_note_db), int(settings.treble_hz), float(settings.treble_cut_db))


class _Session:
    """One engine process plus its sender thread."""

    def __init__(self, handle: SoundProcessHandle) -> None:
        self.handle = handle
        self.queue: queue.SimpleQueue = queue.SimpleQueue()
        self.thread = threading.Thread(
            target=self._send_loop, name="sound-sender", daemon=True)
        self.thread.start()

    def _send_loop(self) -> None:
        while True:
            msg = self.queue.get()
            if msg is _STOP_SENDER:
                return
            try:
                self.handle.send(msg)
            except (OSError, EOFError, ValueError):
                return  # the engine is gone; poll() reports it

    def close(self, graceful: bool) -> None:
        if graceful:
            self.queue.put(Shutdown())
        self.queue.put(_STOP_SENDER)
        self.thread.join(JOIN_TIMEOUT / 2)
        handle = self.handle
        try:
            handle.join(JOIN_TIMEOUT)
            if handle.is_alive():
                handle.terminate()
                handle.join(JOIN_TIMEOUT / 2)
        except (OSError, ValueError, AssertionError):
            pass
        handle.close()


def _capped(settings: SoundSettings) -> SoundSettings:
    """``settings`` as the engine gets them: polyphony within this edition. The
    saved value is kept."""
    return replace(settings, max_polyphony=min(settings.max_polyphony,
                                               edition.MAX_POLYPHONY))


def _voicing(voice) -> tuple[dict, tuple]:
    """The synth parameters and fit correction this edition applies. What it
    may not apply stays stored: editing the profile unlocks nothing."""
    if not edition.SYNTH:
        return {}, ()
    from sound.synth.presets import effective_params

    fit = voice.fit
    hand = applied_overrides(voice) if edition.VOICE_PARAMS else {}
    return (effective_params(voice.name, voice.voice_type.value, None, hand),
            fit.correction if fit is not None and edition.FIT else ())


def _voice_message(cls, voice):
    ref = voice.sample
    sample = (VoiceSample(ref.library_voice_id, ref.rel_path, float(ref.volume_db),
                          float(ref.cents), ref.release_ms, ref.notes)
              if ref is not None else None)
    synth, correction = _voicing(voice)
    return cls(voice.voice_id, voice.name, voice.voice_type.value, voice.footage,
               synth=tuple(sorted(synth.items())), sample=sample,
               width=voice.width,
               correction=correction,
               noise_role=voice.noise_role,
               synthesized=voice.synthesized,
               ranks=voice.ranks, repeats=voice.repeats)


def _default_sampler_preferences() -> tuple[Path, int]:
    return default_library_root(), 75


@dataclass
class _Measurement:
    notes: list[tuple[int, int]]
    peak: float = 0.0
    stats_seen: bool = False


class SoundService(QObject):
    status_changed = Signal(str)
    stage_changed = Signal(str, float)
    error_occurred = Signal(str)
    stats_changed = Signal(int, int)
    driver_fallback = Signal(str)
    limiter_changed = Signal(bool)
    level_changed = Signal(float)
    analysis = Signal(object)       # sound.protocol.Analysis, while watched
    load_progress = Signal(object)  # LoadProgress
    load_finished = Signal(object)  # LoadFinished
    sampler_status_changed = Signal()
    recording_changed = Signal(bool)  # the output is being written to a file
    auto_volume_finished = Signal(object)  # the new master, or None: unchanged

    def __init__(
        self,
        organ_service,
        midi_service,
        settings_store: SoundSettingsStore | None = None,
        process_factory: ProcessFactory | None = None,
        parent: QObject | None = None,
        sampler_preferences: Callable[[], tuple[Path, int]] | None = None,
    ) -> None:
        super().__init__(parent)
        self._organ = organ_service
        self._sampler_preferences = sampler_preferences or _default_sampler_preferences
        self._sent_sampler_config: SamplerConfig | None = None
        self._silence: dict[int, str] = {}
        self._sampler_memory: tuple[int, bool, str | None] = (0, True, None)
        if settings_store is None:
            settings_store = SoundSettingsStore(self.default_store_path(organ_service))
        self._store = settings_store
        self._settings = settings_store.load()
        self._factory = process_factory
        self._session: _Session | None = None
        # Read by the MIDI thread: the queue to enqueue notes on, or None.
        self._note_queue: queue.SimpleQueue | None = None
        self._status = STOPPED
        self._ready = False  # the engine process sent Ready
        self._stream_open = False  # its last StreamStatus
        self._limiter_active = False
        self._watch = (False, False)    # analysis on, reverb line
        self._active_pipes = 0
        self._level = 0.0
        self._shut_down = False
        self._recording = False
        self._sent_voices: dict[int, VoiceAdded] = {}
        self._sent_keyboards: KeyboardsChanged | None = None
        self._sent_drawn: DrawnState | None = None
        self._sent_tuning: TuningChanged | None = None
        self._sent_reverb: ReverbChanged | None = None
        self._sent_modulation: ModulationChanged | None = None
        self._sent_placement: PlacementChanged | None = None
        self._sent_section: tuple[SectionEntry, ...] | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_INTERVAL_MS)
        self._timer.timeout.connect(self.poll)
        self._measurement: _Measurement | None = None
        self._measure_timer = QTimer(self)
        self._measure_timer.setSingleShot(True)
        self._measure_timer.setInterval(MEASURE_MS)
        self._measure_timer.timeout.connect(self._finish_auto_volume)
        self._remove_listener = midi_service.driver.add_virtual_note_listener(
            self._on_note)
        add_unison = getattr(midi_service.driver, "add_unison_note_listener", None)
        self._remove_unison_listener = (
            add_unison(self._on_unison_note) if add_unison is not None else None)
        add_direct = getattr(midi_service.driver, "add_direct_note_listener", None)
        self._remove_direct_listener = (
            add_direct(self._on_direct_note) if add_direct is not None else None)
        applied = getattr(midi_service, "control_state_changed", None)
        if applied is not None:
            applied.connect(lambda *_args: self.sync_drawn())
        inputs_reset = getattr(midi_service, "note_inputs_reset", None)
        if inputs_reset is not None:
            inputs_reset.connect(self.release_all)
        add_tremolo = getattr(organ_service, "add_tremolo_listener", None)
        self._remove_tremolo_listener = (
            add_tremolo(lambda _control_id: self.sync_modulation())
            if add_tremolo is not None else None)
        add_aux = getattr(organ_service, "add_aux_listener", None)
        self._remove_aux_listener = (
            add_aux(lambda _key: self.sync_section())
            if add_aux is not None else None)

    @staticmethod
    def default_store_path(organ_service) -> Path:
        config_path = getattr(organ_service, "config_path", None)
        if config_path is None:
            return default_settings_path()
        return Path(config_path).parent / "sound-engine.json"

    # -- properties -----------------------------------------------------

    @property
    def settings(self) -> SoundSettings:
        return replace(self._settings)

    @property
    def active_pipes(self) -> int:
        return self._active_pipes if self._status == RUNNING else 0

    @property
    def level(self) -> float:
        """Loudest output sample of the last stats tick (0 unless running)."""
        return self._level if self._status == RUNNING else 0.0

    @property
    def limiter_active(self) -> bool:
        return self._limiter_active

    def _set_level(self, peak: float) -> None:
        if peak != self._level:
            self._level = peak
            self.level_changed.emit(self.level)

    @property
    def status(self) -> str:
        return self._status

    @property
    def engine_mode(self) -> str:
        """The profile's mode, as far as it can run today."""
        return effective_engine_mode(self._organ.state.engine_mode)

    def plays_locally(self) -> bool:
        """Whether this app makes the sound: the mode is not off, and the
        engine process is not blocked by ``ORGANIZER_DISABLE_SOUND``."""
        return self.engine_mode != "off" and not self._spawn_blocked()

    @property
    def recording(self) -> bool:
        return self._recording

    def record_start(self, path: str) -> bool:
        """Ask the engine to write its output to ``path``; the answer comes as
        ``recording_changed`` or ``error_occurred``."""
        if self._status != RUNNING:
            self.error_occurred.emit(
                "Audio recording needs the built-in sound engine to be running")
            return False
        self._send(RecordStart(str(path)))
        return True

    def record_stop(self) -> None:
        self._send(RecordStop())

    def _record_status(self, msg: RecordStatus) -> None:
        self._set_recording(bool(msg.active))
        if msg.error:
            self.error_occurred.emit(msg.error)

    def _set_recording(self, active: bool) -> None:
        if active != self._recording:
            self._recording = active
            self.recording_changed.emit(active)

    def _spawn_blocked(self) -> bool:
        return self._factory is None and bool(os.environ.get(DISABLE_ENV))

    # -- auto volume ------------------------------------------------------

    @property
    def measuring_volume(self) -> bool:
        return self._measurement is not None

    def start_auto_volume(self) -> bool:
        """Play a tutti chord for ``MEASURE_MS`` and set the master from its
        peak. Only the engine hears it: the model and the host are untouched.
        False when the engine is not running or a measurement is going on."""
        if self._status != RUNNING or not self._ready or self.measuring_volume:
            return False
        self.sync()
        state = self._organ.state
        notes = chord(state.keyboards)
        self._note_queue = None  # device keys stay out until it is over
        self._send(ReleaseAll())  # their Note Offs would be dropped
        self._send(DrawnState(frozenset(
            voice_id for voice_id, voice in state.voices.items()
            if not voice.locked and voice.noise_role is None)))
        self._send(ModulationChanged(tuple(
            replace(entry, swell=None, tremolo=False)
            for entry in self._modulation().keyboards)))
        for channel, note in notes:
            self._send(NoteEvent(channel, note, True))
        self._measurement = _Measurement(notes)
        self._measure_timer.start()
        return True

    def cancel_auto_volume(self) -> None:
        if self._end_auto_volume(restore=True) is not None:
            self.auto_volume_finished.emit(None)

    def _finish_auto_volume(self) -> None:
        measurement = self._end_auto_volume(restore=True)
        if measurement is None:
            return
        master = new_master(self._settings.master_volume, measurement.peak)
        if master is not None:
            self.apply_settings(replace(self._settings, master_volume=master))
        self.auto_volume_finished.emit(master)

    def _end_auto_volume(self, restore: bool) -> _Measurement | None:
        """Lift the chord and hand the engine back; ``restore`` is off when
        something else sends the whole state anyway."""
        measurement, self._measurement = self._measurement, None
        if measurement is None:
            return None
        self._measure_timer.stop()
        for channel, note in measurement.notes:
            self._send(NoteEvent(channel, note, False))
        if self._session is not None and self._ready:
            self._note_queue = self._session.queue
        if restore:
            self._sent_drawn = None
            self._sent_modulation = None
            self.sync()
        return measurement

    # -- lifecycle (Qt thread) ------------------------------------------

    def start(self) -> None:
        if self._shut_down or self._session is not None or self.engine_mode == "off":
            return
        if self._status == STARTING:
            return  # re-entered while the progress popup was being painted
        if self._spawn_blocked():
            return
        factory = self._factory or _SpawnedProcess
        self._set_status(STARTING)
        try:
            handle = factory(_capped(self._settings))
        except Exception as exc:  # noqa: BLE001 - reported to the UI
            # LOG: logger.exception("Could not start the sound engine")
            reason = str(exc) or type(exc).__name__
            # No process to reopen: the fallback is a new start.
            if self._fallback_to_shared(reason):
                self._set_status(STOPPED)
                self.start()
                return
            self._set_status(ERROR)
            self.error_occurred.emit(reason)
            return
        self._session = _Session(handle)
        self._timer.start()

    def stop(self) -> None:
        if self._session is None:
            if self._status == ERROR:
                self._set_status(STOPPED)
            return
        self._teardown(graceful=True)
        self._set_status(STOPPED)

    def restart(self) -> None:
        self.stop()
        self.start()

    def shutdown(self) -> None:
        if self._shut_down:
            return
        self._shut_down = True
        self._remove_listener()
        if self._remove_tremolo_listener is not None:
            self._remove_tremolo_listener()
        for remove in (self._remove_unison_listener, self._remove_direct_listener,
                       self._remove_aux_listener):
            if remove is not None:
                remove()
        self.stop()

    def apply_settings(self, settings: SoundSettings) -> None:
        old, new = self._settings, replace(settings)
        if new.master_volume != old.master_volume:
            self.cancel_auto_volume()  # the peak so far belongs to the old master
        self._store.save(new)
        self._settings = new
        if self._session is None:
            # After a failed start only a restart-class change (device,
            # buffer, sample rate, driver) retries; volume/polyphony do not.
            restart_class = (
                (new.device, new.buffer_size, new.sample_rate, new.driver)
                != (old.device, old.buffer_size, old.sample_rate, old.driver))
            if self._status != ERROR or restart_class:
                self.start()
            return
        if ((new.device, new.buffer_size, new.driver)
                != (old.device, old.buffer_size, old.driver)):
            self._send_audio_config()
        if new.sample_bits != old.sample_bits:
            self.sync_sampler_config()
        if _settings_message(new) != _settings_message(old):
            self._send(_settings_message(new))

    def watch_analysis(self, on: bool, wet: bool) -> None:
        """Ask for the spectrum and peaks; remembered over engine restarts."""
        self._watch = (bool(on), bool(wet))
        if self._ready:
            self._send(AnalysisWatch(*self._watch))

    def preview_settings(self, settings: SoundSettings) -> None:
        """Let the engine hear a value still being dragged; nothing is saved."""
        self._send(_settings_message(settings))

    def _teardown(self, graceful: bool) -> None:
        self.cancel_auto_volume()
        session, self._session = self._session, None
        self._note_queue = None
        self._ready = False
        self._stream_open = False
        self._set_recording(False)  # the process closes the file
        self._set_limiter(False)
        self._set_level(0.0)
        self._active_pipes = 0
        self._timer.stop()
        self._sent_voices = {}
        self._sent_keyboards = None
        self._sent_drawn = None
        self._sent_tuning = None
        self._sent_reverb = None
        self._sent_modulation = None
        self._sent_placement = None
        self._sent_section = None
        self._sent_sampler_config = None
        self._clear_sampler_status()
        if session is not None:
            session.close(graceful)

    def _fallback_to_shared(self, reason: str) -> bool:
        """Exclusive mode failed to open: save shared. The caller reopens.

        Only runs while the setting is exclusive, so it cannot loop."""
        if self._settings.driver != DRIVER_WASAPI_EXCLUSIVE:
            return False
        self._settings = replace(self._settings, driver=DRIVER_SHARED)
        self._store.save(self._settings)
        self.driver_fallback.emit(reason)
        return True

    def _stream_status(self, msg: StreamStatus) -> None:
        self._stream_open = bool(msg.open)
        if msg.open:
            if self._ready:
                self._set_status(RUNNING)
            return
        self.cancel_auto_volume()
        self._active_pipes = 0
        self._set_limiter(False)
        self._set_level(0.0)
        error = msg.error or "audio stream failed to open"
        failed_open = (msg.error != STREAM_STOPPED
                       and msg.driver == DRIVER_WASAPI_EXCLUSIVE)
        if failed_open and self._fallback_to_shared(error):
            if self._ready:
                self._set_status(STOPPED)  # until the shared stream opens
            self._send_audio_config()
            return
        self._set_status(ERROR)
        self.error_occurred.emit(error)

    def _set_limiter(self, active: bool) -> None:
        if active != self._limiter_active:
            self._limiter_active = active
            self.limiter_changed.emit(active)

    def _fail(self, error: str) -> None:
        self._teardown(graceful=True)
        self._set_status(ERROR)
        self.error_occurred.emit(error)

    def _set_status(self, status: str) -> None:
        if status != self._status:
            self._status = status
            self.status_changed.emit(status)

    # -- engine -> app (Qt timer) ---------------------------------------

    def poll(self) -> None:
        session = self._session
        if session is None:
            return
        if not self._drain(session):
            return
        if not session.handle.is_alive():
            # It may have sent its reason (Failed) just before exiting.
            if self._drain(session):
                self._fail("Sound engine process exited unexpectedly")
            return
        if self._ready:
            # Safety net: applied state changes that reached no hook.
            self.sync()

    def _drain(self, session: _Session) -> bool:
        """Handle every waiting message; False once ``session`` is gone."""
        handle = session.handle
        try:
            while self._session is session and handle.poll():
                self._handle_message(handle.recv())
        except (OSError, EOFError) as exc:
            if self._session is session:
                self._fail(f"Sound engine connection lost: "
                           f"{str(exc) or type(exc).__name__}")
            return False
        return self._session is session

    def _handle_message(self, msg: Any) -> None:
        if isinstance(msg, Stage):
            self.stage_changed.emit(msg.name, float(msg.fraction))
        elif isinstance(msg, StreamStatus):
            self._stream_status(msg)
        elif isinstance(msg, Ready):
            self._ready = True
            if self._stream_open:
                self._set_status(RUNNING)
            self.sync_registry()
            if self._watch[0]:
                self._send(AnalysisWatch(*self._watch))
            if self._session is not None:
                self._note_queue = self._session.queue
        elif isinstance(msg, Analysis):
            if self._watch[0]:
                self.analysis.emit(msg)
        elif isinstance(msg, RecordStatus):
            self._record_status(msg)
        elif isinstance(msg, Failed):
            self._fail(msg.error)  # fatal: never a reason to change driver
        elif isinstance(msg, LoadProgress):
            self.load_progress.emit(msg)
        elif isinstance(msg, LoadFinished):
            self.load_finished.emit(msg)
        elif isinstance(msg, SamplerStatus):
            self._silence = dict(msg.voices)
            self._sampler_memory = (int(msg.loaded_bytes), bool(msg.locked), msg.lock_warning)
            self._set_silent(self._silence)
            self.sampler_status_changed.emit()
        elif isinstance(msg, Stats) and self._status == RUNNING:
            measurement = self._measurement
            if measurement is not None:
                # The first one still covers the time before the chord.
                if measurement.stats_seen:
                    measurement.peak = max(measurement.peak, float(msg.peak))
                measurement.stats_seen = True
            self._set_limiter(bool(msg.limiter_active))
            self._active_pipes = int(msg.active_pipes)
            self._set_level(float(msg.peak))
            self.stats_changed.emit(int(msg.active_pipes), int(msg.underruns))

    # -- app -> engine ---------------------------------------------------

    def _send_audio_config(self) -> None:
        s = self._settings
        self._send(AudioConfigChanged(s.device, int(s.buffer_size), s.driver))

    def _send(self, msg: Any) -> None:
        if self._session is not None:
            self._session.queue.put(msg)

    def _on_note(self, channel: int, note: int, on: bool) -> None:
        """MIDI input thread: non-blocking enqueue, or drop."""
        target = self._note_queue
        if target is not None:
            target.put(NoteEvent(channel, note, on))

    def _on_unison_note(self, channel: int, note: int, on: bool) -> None:
        """As ``_on_note``: what plays the Floating Division and accessories."""
        target = self._note_queue
        if target is not None:
            target.put(UnisonNote(channel, note, on))

    def _on_direct_note(self, channel: int, note: int, on: bool) -> None:
        """As ``_on_note``: a keyboard's own keys, for the floating couplers."""
        target = self._note_queue
        if target is not None:
            target.put(UnisonNote(channel, note, on, direct=True))

    def _snapshot(self):
        state = self._organ.state
        voices = {
            voice_id: _voice_message(VoiceAdded, voice)
            for voice_id, voice in state.voices.items()
            if not voice.locked  # the engine refuses voices beyond the limit
        }
        keyboards = KeyboardsChanged(tuple(
            (keyboard.object_id, int(keyboard.channel),
             tuple(i for i in keyboard.voice_ids or [] if i in voices))
            for keyboard in state.keyboards
        ), tuple(
            (keyboard.object_id, int(keyboard.split_key),
             tuple(sorted(keyboard.voice_ranges.items())))
            for keyboard in state.keyboards
            if keyboard.split_enabled and keyboard.split_key is not None
        ))
        voices.update(self._fixed_voices())
        return voices, keyboards

    def _fixed_voices(self) -> dict[int, VoiceAdded]:
        """The section's voices. A floating stop without a sample is
        synthesized in both modes; an accessory only outside Sampler mode."""
        sampler = self.engine_mode == "sampler"
        messages = {}
        for voice_id, voice in self._organ.state.fixed_voices.items():
            message = _voice_message(VoiceAdded, voice)
            synthesized = voice.synthesized or (
                voice.sample is None
                and (not sampler or fixed(voice_id).kind == "reed"))
            messages[voice_id] = replace(
                message, synthesized=synthesized,
                percussion=voice.percussion if sampler else None)
        return messages

    def _section(self) -> tuple[SectionEntry, ...]:
        """The switched-on fixed voices and the keys that play each."""
        state = self._organ.state

        def on(key: str) -> bool:
            register = state.aux.get(key)
            return register is not None and register.is_enabled

        feeds: dict[int, list[Feed]] = {}
        for stop in STOPS if state.floating_enabled else ():
            if on(stop_key(stop.voice_id)):
                feeds[stop.voice_id] = [
                    Feed(int(keyboard.channel), direct=True,
                         bass=on(FLOATING_BASS), melody=on(FLOATING_MELODY))
                    for keyboard in state.keyboards
                    if on(couple_key(keyboard.object_id))
                    or on(couple_key(ALL_KEYBOARDS))]
        for item in ACCESSORIES:
            feeds[item.voice_id] = [
                Feed(int(keyboard.channel),
                     *feed_range(item, keyboard.keyboard_type == "Pedal"))
                for keyboard in state.keyboards
                if on(accessory_key(item.key, keyboard.object_id))]
        return tuple(
            SectionEntry(voice_id, tuple(dict.fromkeys(items)))
            for voice_id, items in feeds.items() if items)

    def _drawn(self) -> DrawnState:
        return DrawnState(frozenset(
            voice_id for voice_id, voice in self._organ.state.voices.items()
            if voice.is_enabled))

    def _tuning(self) -> TuningChanged:
        # The engine raises on an invalid tuning: only validated values.
        state = self._organ.state
        return TuningChanged(a4=read_tuning_a4(state.tuning_a4),
                             temperament=read_temperament(state.temperament))

    def _reverb(self) -> ReverbChanged:
        state = self._organ.state
        return ReverbChanged(state.reverb_id, state.reverb_dry, state.reverb_room,
                             state.reverb_width)

    def reverb_entries(self) -> tuple[ReverbEntry, ...]:
        """The rooms the Engine tab offers after "None"."""
        root = self._sampler_preferences()[0]
        library = tuple(
            ReverbEntry(f"{LIBRARY_PREFIX}{reverb.id}", reverb.name, KIND_LIBRARY)
            for reverb in ReverbLibrary(root).reverbs())
        return builtin_entries() + library

    def _modulation(self) -> ModulationChanged:
        state = self._organ.state
        swells = {swell.object_id: swell for swell in state.swells}
        entries = []
        for keyboard in state.keyboards:
            swell = swells.get(keyboard.swell_id)
            tremolo = state.tremolos.get(keyboard.object_id)
            entries.append(KeyboardModulation(
                keyboard_id=keyboard.object_id,
                # Open while the box is inactive or its position is unknown.
                swell=(swell.value if swell is not None and swell.active
                       and swell.value_received else None),
                tremolo=tremolo is not None and bool(tremolo.is_enabled),
                tremolo_rate_hz=(tremolo.rate_hz if tremolo is not None
                                 else None),
                tremolo_depth_cents=(tremolo.depth_cents if tremolo is not None
                                     else None),
                # None = the default, so an untouched box compares as before.
                swell_depth_db=(swell.swell_depth_db if swell is not None
                                and swell.swell_depth_db != DEFAULT_SWELL_DEPTH_DB
                                else None),
                swell_shape=(swell.swell_shape if swell is not None
                             and swell.swell_shape != DEFAULT_SWELL_SHAPE
                             else None)))
        return ModulationChanged(keyboards=tuple(entries))

    def _placement(self) -> PlacementChanged:
        entries = []
        for keyboard in self._organ.state.keyboards:
            at = keyboard.placement()
            entries.append(KeyboardPlacement(
                keyboard.object_id, at.lr, at.height, at.depth, at.pedal))
        return PlacementChanged(tuple(entries))

    def sync_registry(self) -> None:
        """The profile was replaced or its mode changed: stop, start, or send
        the whole state (clears held keys)."""
        if self._end_auto_volume(restore=False) is not None:
            self.auto_volume_finished.emit(None)
        if self.engine_mode != "sampler":
            self._clear_sampler_status()
        if self.engine_mode == "off":
            self.stop()
            return
        if self._session is None:
            self.start()  # its Ready sends the FullSync
            return
        if not self._ready:
            return
        self.sync_sampler_config()  # the engine needs the library before the voices
        voices, keyboards = self._snapshot()
        drawn, tuning, modulation = self._drawn(), self._tuning(), self._modulation()
        reverb, placement = self._reverb(), self._placement()
        section = self._section()
        self._send(FullSync(voices=tuple(voices.values()), keyboards=keyboards,
                            drawn=drawn, tuning=tuning, modulation=modulation,
                            mode=self.engine_mode, reverb=reverb, placement=placement,
                            section=section))
        self._sent_section = section
        self._sent_voices, self._sent_keyboards, self._sent_drawn = voices, keyboards, drawn
        self._sent_tuning, self._sent_modulation = tuning, modulation
        self._sent_reverb = reverb
        self._sent_placement = placement

    def sync_structure(self) -> None:
        """Send voice/keyboard differences from the last sent snapshot."""
        if not self._ready:
            return
        voices, keyboards = self._snapshot()
        sent = self._sent_voices
        for voice_id in sent.keys() - voices.keys():
            self._send(VoiceRemoved(voice_id))
        for voice_id, added in voices.items():
            previous = sent.get(voice_id)
            if previous is None:
                self._send(added)
            elif previous != added:
                self._send(VoiceChanged(added.voice_id, added.name,
                                        added.voice_type, added.footage,
                                        synth=added.synth, sample=added.sample,
                                        width=added.width, correction=added.correction,
                                        noise_role=added.noise_role,
                                        synthesized=added.synthesized,
                                        percussion=added.percussion,
                                        ranks=added.ranks, repeats=added.repeats))
        self._sent_voices = voices
        if keyboards != self._sent_keyboards:
            self._send(keyboards)
            self._sent_keyboards = keyboards

    def _clear_sampler_status(self) -> None:
        had = bool(self._silence) or self._sampler_memory != (0, True, None)
        self._silence = {}
        self._sampler_memory = (0, True, None)
        self._set_silent({})
        if had:
            self.sampler_status_changed.emit()

    def _set_silent(self, silence: dict[int, str]) -> None:
        """Tell the model which accessories have nothing to play."""
        self._organ.set_silent_accessories(
            voice_id for voice_id, reason in silence.items()
            if fixed(voice_id) is not None and reason not in ("loading", "partial"))

    def sync_sampler_config(self) -> None:
        """Send ``SamplerConfig`` when the library, bits or RAM limit changed
        (Sampler mode only: no other mode reads it)."""
        if not self._ready or self.engine_mode != "sampler":
            return
        root, percent = self._sampler_preferences()
        config = SamplerConfig(str(Path(root).resolve()), int(self._settings.sample_bits),
                               int(percent))
        if config != self._sent_sampler_config:
            self._send(config)
            self._sent_sampler_config = config

    def cancel_load(self) -> None:
        if self._ready:
            self._send(LoadCancel())

    def reload_samples(self) -> None:
        """Ask the engine for the whole sample set again (a FullSync does it)."""
        self.sync_registry()

    def voice_silence(self, voice_id: int) -> str | None:
        """Why a voice cannot sound in Sampler mode, else ``None``."""
        if self.engine_mode != "sampler":
            return None
        voice = self._organ.state.voice(voice_id)
        item = fixed(voice_id)
        if voice is not None and (voice.synthesized or (
                voice.sample is None and item is not None and item.kind == "reed")):
            return None if edition.SYNTH else "no-synth"
        if voice is not None and voice.sample is None and voice.percussion is None:
            return "no-sample"
        return self._silence.get(voice_id)

    @property
    def sampler_memory(self) -> tuple[int, bool, str | None]:
        return self._sampler_memory

    def sync_drawn(self) -> None:
        """Send ``DrawnState`` if the effectively drawn voices changed."""
        if not self._ready or self.measuring_volume:
            return
        drawn = self._drawn()
        if drawn != self._sent_drawn:
            self._send(drawn)
            self._sent_drawn = drawn

    def sync_tuning(self) -> None:
        """Send ``TuningChanged`` if A4 or the temperament changed."""
        if not self._ready:
            return
        tuning = self._tuning()
        if tuning != self._sent_tuning:
            self._send(tuning)
            self._sent_tuning = tuning

    def sync_reverb(self) -> None:
        """Send ``ReverbChanged`` if the room or a level changed."""
        if not self._ready:
            return
        reverb = self._reverb()
        if reverb != self._sent_reverb:
            self._send(reverb)
            self._sent_reverb = reverb

    def sync_modulation(self) -> None:
        """Send ``ModulationChanged`` if a swell or tremolo changed."""
        if not self._ready or self.measuring_volume:
            return
        modulation = self._modulation()
        if modulation != self._sent_modulation:
            self._send(modulation)
            self._sent_modulation = modulation

    def sync_placement(self) -> None:
        """Send ``PlacementChanged`` if a keyboard was moved."""
        if not self._ready:
            return
        placement = self._placement()
        if placement != self._sent_placement:
            self._send(placement)
            self._sent_placement = placement

    def sync_section(self) -> None:
        """Send ``SectionChanged`` if a switch or a coupled keyboard changed."""
        if not self._ready:
            return
        section = self._section()
        if section != self._sent_section:
            self._send(SectionChanged(section))
            self._sent_section = section

    def sync(self) -> None:
        if self.measuring_volume:
            return  # the engine plays the measurement; the rest follows it
        self.sync_structure()
        self.sync_drawn()
        self.sync_tuning()
        self.sync_reverb()
        self.sync_modulation()
        self.sync_placement()
        self.sync_section()

    def release_all(self) -> None:
        """Release every sounding pipe (MIDI input stopped or was lost, so
        held keys' Note Offs may never come). Ordered after queued notes."""
        self.cancel_auto_volume()
        if self._ready:
            self._send(ReleaseAll())
