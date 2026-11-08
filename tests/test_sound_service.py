"""SoundService with an in-process fake engine process (no spawn, no audio)."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import threading  # noqa: E402
import time  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import pytest  # noqa: E402
from PySide6.QtCore import QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from organizer.models.voice_types import VoiceType  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.services.sound_service import SoundService  # noqa: E402
from sound.protocol import (  # noqa: E402
    DrawnState, Failed, FullSync, KeyboardsChanged, NoteEvent, Ready,
    ReleaseAll, SettingsChanged, Shutdown, Stage, Stats, VoiceAdded, VoiceChanged,
    VoiceRemoved,
)
from sound.settings import SoundSettings, SoundSettingsStore  # noqa: E402


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


class FakeProcess:
    """Stands in for the spawned engine: records sends, scripted replies."""

    def __init__(self, settings, exits_on_shutdown=True):
        self.settings = settings
        self.sent: list = []
        self.send_threads: set[int] = set()
        self.outbox: list = []
        self.alive = True
        self.exits_on_shutdown = exits_on_shutdown
        self.joined = False
        self.terminated = False
        self.closed = False
        self._lock = threading.Lock()

    # app -> engine (sender thread)
    def send(self, msg) -> None:
        with self._lock:
            self.sent.append(msg)
            self.send_threads.add(threading.get_ident())
        if isinstance(msg, Shutdown) and self.exits_on_shutdown:
            self.alive = False

    # engine -> app (Qt thread)
    def poll(self) -> bool:
        return bool(self.outbox)

    def recv(self):
        return self.outbox.pop(0)

    def is_alive(self) -> bool:
        return self.alive

    def join(self, timeout=None) -> None:
        self.joined = True

    def terminate(self) -> None:
        self.terminated = True
        self.alive = False

    def close(self) -> None:
        self.closed = True

    def messages(self, kind):
        with self._lock:
            return [m for m in self.sent if isinstance(m, kind)]


class FakeDriver:
    def __init__(self):
        self.listeners = []

    def add_virtual_note_listener(self, listener):
        self.listeners.append(listener)

        def remove():
            if listener in self.listeners:
                self.listeners.remove(listener)
        return remove


def wait_for(condition, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.005)
    return condition()


class Setup:
    def __init__(self, tmp_path, enabled=True, exits_on_shutdown=True):
        _app()
        self.organ = OrganService(tmp_path / "organizer.json")
        self.organ.create_empty_profile("Sound")
        self.great = self.organ.add_keyboard("Great", "Manual", "great")
        self.v1 = self.organ.add_voice(
            self.great.object_id, "Principal", VoiceType.PRINCIPAL, "8'")
        self.v2 = self.organ.add_voice(
            self.great.object_id, "Quint", VoiceType.FLUTE, "2 2/3'")
        self.driver = FakeDriver()
        self.midi = SimpleNamespace(driver=self.driver)
        self.store = SoundSettingsStore(tmp_path / "sound-engine.json")
        self.store.save(SoundSettings(enabled=enabled))
        self.processes: list[FakeProcess] = []
        self.exits_on_shutdown = exits_on_shutdown

        def factory(settings):
            process = FakeProcess(settings, self.exits_on_shutdown)
            self.processes.append(process)
            return process

        self.service = SoundService(self.organ, self.midi, self.store,
                                    process_factory=factory)
        self.statuses: list[str] = []
        self.errors: list[str] = []
        self.stages: list = []
        self.stats: list = []
        self.service.status_changed.connect(self.statuses.append)
        self.service.error_occurred.connect(self.errors.append)
        self.service.stage_changed.connect(lambda n, f: self.stages.append((n, f)))
        self.service.stats_changed.connect(lambda a, u: self.stats.append((a, u)))

    @property
    def process(self) -> FakeProcess:
        return self.processes[-1]

    def run(self):
        """Start and deliver Ready."""
        self.service.start()
        self.process.outbox.append(Ready())
        self.service.poll()

    def tap(self, channel, note, on):
        for listener in list(self.driver.listeners):
            listener(channel, note, on)


@pytest.fixture
def setup(tmp_path):
    s = Setup(tmp_path)
    yield s
    s.service.shutdown()


def test_settings_path_and_load(setup):
    assert setup.service.settings.enabled is True


def test_start_reports_starting_then_running_on_ready(setup):
    setup.service.start()
    assert setup.statuses == ["starting"]
    setup.process.outbox.append(Stage("Compiling", 0.3))
    setup.process.outbox.append(Ready())
    setup.process.outbox.append(Stats(3, 1))
    setup.service.poll()
    assert setup.stages == [("Compiling", 0.3)]
    assert setup.statuses == ["starting", "running"]
    assert setup.stats == [(3, 1)]
    assert setup.service.status == "running"


def test_failed_gives_error(setup):
    setup.service.start()
    setup.process.outbox.append(Failed("no device"))
    setup.service.poll()
    assert setup.statuses[-1] == "error"
    assert setup.errors == ["no device"]
    assert setup.process.closed


def test_failed_after_ready_gives_error_and_cleans_up(setup):
    setup.run()
    setup.process.outbox.append(Failed("reopen failed"))
    setup.service.poll()
    assert setup.statuses == ["starting", "running", "error"]
    assert setup.errors == ["reopen failed"]
    assert setup.process.joined and setup.process.closed


def test_dead_process_gives_error(setup):
    setup.run()
    setup.process.alive = False
    setup.service.poll()
    assert setup.service.status == "error"
    assert len(setup.errors) == 1
    assert setup.process.closed


def test_connection_lost_error_names_the_exception_type(setup):
    setup.run()

    def broken():
        raise EOFError()  # str() is empty

    setup.process.outbox.append(Stats(0, 0))
    setup.process.recv = broken
    setup.service.poll()
    assert setup.service.status == "error"
    assert setup.errors == ["Sound engine connection lost: EOFError"]


def test_failed_arriving_as_process_exits_is_reported(setup):
    setup.run()
    process = setup.process
    late = iter([False])

    # The engine sends Failed and exits between our poll() and is_alive().
    process.poll = lambda: next(late, True) and bool(process.outbox)
    process.outbox.append(Failed("device vanished"))
    process.alive = False
    setup.service.poll()
    assert setup.service.status == "error"
    assert setup.errors == ["device vanished"]


def test_ready_sends_one_full_sync(setup):
    setup.v1.enabled = True
    setup.run()
    assert wait_for(lambda: setup.process.messages(FullSync))
    syncs = setup.process.messages(FullSync)
    assert len(syncs) == 1
    sync = syncs[0]
    assert sync.voices == (
        VoiceAdded(setup.v1.voice_id, "Principal", "principal", "8"),
        VoiceAdded(setup.v2.voice_id, "Quint", "flute", "2 2/3"),
    )
    assert sync.keyboards == KeyboardsChanged((
        (setup.great.object_id, setup.great.channel,
         (setup.v1.voice_id, setup.v2.voice_id)),
    ))
    assert sync.drawn == DrawnState(frozenset({setup.v1.voice_id}))


def test_sync_registry_sends_full_sync(setup):
    setup.run()
    setup.service.sync_registry()
    assert wait_for(lambda: len(setup.process.messages(FullSync)) == 2)


def test_sync_drawn_only_when_changed(setup):
    setup.run()
    setup.v2.enabled = True
    setup.service.sync_drawn()
    setup.service.sync_drawn()
    assert wait_for(lambda: setup.process.messages(DrawnState))
    time.sleep(0.05)
    assert setup.process.messages(DrawnState) == [
        DrawnState(frozenset({setup.v2.voice_id}))]


def test_cancelled_voice_is_not_drawn(setup):
    setup.run()
    setup.v1.enabled = True
    setup.v1.cancelled = True
    setup.service.sync_drawn()
    time.sleep(0.05)
    assert setup.process.messages(DrawnState) == []


def test_poll_catches_drawn_changes_from_any_path(setup):
    setup.run()
    setup.v1.crescendo_enabled = True
    setup.service.poll()
    assert wait_for(lambda: setup.process.messages(DrawnState) == [
        DrawnState(frozenset({setup.v1.voice_id}))])


def test_structure_changes_are_incremental(setup):
    setup.run()
    v3 = setup.organ.add_voice(setup.great.object_id, "Trumpet", VoiceType.REED, "8'")
    setup.service.sync()
    assert wait_for(lambda: setup.process.messages(KeyboardsChanged))
    assert setup.process.messages(VoiceAdded) == [
        VoiceAdded(v3.voice_id, "Trumpet", "reed", "8")]
    assert setup.process.messages(KeyboardsChanged)[-1].keyboards[0][2] == (
        setup.v1.voice_id, setup.v2.voice_id, v3.voice_id)
    assert len(setup.process.messages(FullSync)) == 1

    setup.v1.name = "Principal Major"
    setup.service.sync()
    assert wait_for(lambda: setup.process.messages(VoiceChanged))
    assert setup.process.messages(VoiceChanged) == [
        VoiceChanged(setup.v1.voice_id, "Principal Major", "principal", "8")]

    setup.organ.remove_voice(setup.great.object_id, v3.voice_id)
    setup.service.sync()
    assert wait_for(lambda: setup.process.messages(VoiceRemoved))
    assert setup.process.messages(VoiceRemoved) == [VoiceRemoved(v3.voice_id)]
    assert len(setup.process.messages(FullSync)) == 1


def test_sync_without_changes_sends_nothing(setup):
    setup.run()
    assert wait_for(lambda: setup.process.messages(FullSync))
    count = len(setup.process.sent)
    setup.service.sync()
    setup.service.poll()
    time.sleep(0.05)
    assert len(setup.process.sent) == count


def test_tap_forwards_notes_off_the_midi_thread(setup):
    setup.run()
    errors = []

    def midi_thread():
        try:
            setup.tap(1, 60, True)
            setup.tap(1, 60, False)
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    thread = threading.Thread(target=midi_thread)
    thread.start()
    thread.join()
    assert not errors
    assert wait_for(lambda: len(setup.process.messages(NoteEvent)) == 2)
    assert setup.process.messages(NoteEvent) == [
        NoteEvent(1, 60, True), NoteEvent(1, 60, False)]
    assert thread.ident not in setup.process.send_threads
    assert threading.get_ident() not in setup.process.send_threads


def test_tap_drops_notes_when_not_running(setup):
    setup.tap(1, 60, True)  # stopped
    setup.service.start()
    setup.tap(1, 61, True)  # starting: not ready yet
    setup.process.outbox.append(Ready())
    setup.service.poll()
    setup.tap(1, 62, True)
    assert wait_for(lambda: setup.process.messages(NoteEvent))
    time.sleep(0.05)
    assert setup.process.messages(NoteEvent) == [NoteEvent(1, 62, True)]
    setup.service.stop()
    setup.tap(1, 63, True)
    time.sleep(0.05)
    assert setup.process.messages(NoteEvent) == [NoteEvent(1, 62, True)]


def test_disabling_stops_and_sends_shutdown(setup):
    setup.run()
    process = setup.process
    setup.service.apply_settings(SoundSettings(enabled=False))
    assert process.messages(Shutdown) == [Shutdown()]
    assert process.joined and process.closed and not process.terminated
    assert setup.statuses[-1] == "stopped"
    assert setup.store.load().enabled is False


def test_enabling_starts(tmp_path):
    s = Setup(tmp_path, enabled=False)
    try:
        s.service.start()
        assert s.processes == []
        s.service.apply_settings(SoundSettings(enabled=True))
        assert len(s.processes) == 1
        assert s.statuses == ["starting"]
    finally:
        s.service.shutdown()


def test_toggling_enabled_leaves_no_orphans(setup):
    for _ in range(3):
        setup.service.apply_settings(SoundSettings(enabled=True))
        setup.service.apply_settings(SoundSettings(enabled=False))
    assert len(setup.processes) == 3
    assert all(not p.alive and p.closed for p in setup.processes)


def _fail_start(s):
    s.service.start()
    s.process.outbox.append(Failed("no device"))
    s.service.poll()
    assert s.service.status == "error"


def test_non_restart_change_in_error_state_does_not_start(setup):
    _fail_start(setup)
    setup.service.apply_settings(
        SoundSettings(master_volume=0.3, max_polyphony=32))
    assert len(setup.processes) == 1
    assert setup.service.status == "error"
    assert setup.statuses == ["starting", "error"]
    assert setup.store.load().master_volume == pytest.approx(0.3)


@pytest.mark.parametrize("change", [
    {"buffer_size": 1024}, {"device": "Speakers"}, {"sample_rate": 44100}])
def test_restart_class_change_in_error_state_retries(setup, change):
    _fail_start(setup)
    setup.service.apply_settings(SoundSettings(**change))
    assert len(setup.processes) == 2
    assert setup.statuses == ["starting", "error", "starting"]


def test_enabling_in_error_state_retries(setup):
    _fail_start(setup)
    setup.service.apply_settings(SoundSettings(enabled=False))
    assert setup.statuses[-1] == "stopped"
    setup.service.apply_settings(SoundSettings(enabled=True))
    assert len(setup.processes) == 2


def test_volume_change_sends_settings_changed(setup):
    setup.run()
    setup.service.apply_settings(SoundSettings(master_volume=0.5, max_polyphony=64))
    assert wait_for(lambda: setup.process.messages(SettingsChanged))
    assert setup.process.messages(SettingsChanged) == [
        SettingsChanged(48000, 64, 0.5)]
    assert len(setup.processes) == 1


def test_device_change_restarts_with_full_sync(setup):
    setup.run()
    first = setup.process
    setup.service.apply_settings(SoundSettings(buffer_size=256))
    assert first.messages(Shutdown) and first.closed
    assert len(setup.processes) == 2
    assert setup.process.settings.buffer_size == 256
    setup.process.outbox.append(Ready())
    setup.service.poll()
    assert wait_for(lambda: len(setup.process.messages(FullSync)) == 1)


def test_shutdown_is_idempotent_and_terminates_stuck_process(tmp_path):
    s = Setup(tmp_path, exits_on_shutdown=False)
    s.run()
    s.service.shutdown()
    s.service.shutdown()
    assert s.process.terminated
    assert s.driver.listeners == []
    assert s.statuses.count("stopped") == 1
    s.service.start()
    assert len(s.processes) == 1


class _ResetSignals(QObject):
    note_inputs_reset = Signal()


def test_midi_input_reset_sends_release_all_in_order(tmp_path):
    _app()
    organ = OrganService(tmp_path / "organizer.json")
    store = SoundSettingsStore(tmp_path / "sound-engine.json")
    signals = _ResetSignals()
    driver = FakeDriver()
    midi = SimpleNamespace(driver=driver, note_inputs_reset=signals.note_inputs_reset)
    processes = []
    service = SoundService(organ, midi, store,
                           process_factory=lambda s: processes.append(FakeProcess(s))
                           or processes[-1])
    try:
        signals.note_inputs_reset.emit()  # not running: nothing to release
        service.start()
        processes[-1].outbox.append(Ready())
        service.poll()
        for listener in driver.listeners:
            listener(1, 60, True)
        signals.note_inputs_reset.emit()
        process = processes[-1]
        assert wait_for(lambda: process.messages(ReleaseAll))
        kinds = [type(m) for m in process.sent if isinstance(m, (NoteEvent, ReleaseAll))]
        assert kinds == [NoteEvent, ReleaseAll]
        assert len(process.messages(ReleaseAll)) == 1
    finally:
        service.shutdown()


def test_midi_service_emits_note_inputs_reset(tmp_path):
    from organizer.services.midi_service import MidiService
    from tests.fakes import FakeRtMidi

    _app()
    organ = OrganService(tmp_path / "organizer.json")
    organ.create_empty_profile("Reset")
    midi = MidiService(organ, rtmidi_module=FakeRtMidi(
        ["Device", "ORGANizer-Input", "ORGANizer-Output"]))
    resets = []
    midi.note_inputs_reset.connect(lambda: resets.append(1))
    try:
        midi.reload_profile_devices()  # rescan: at start and at completion
        assert resets == [1]
        assert wait_for(lambda: (QApplication.processEvents(), len(resets) == 2)[1])
        midi.disconnect_endpoint("missing", "input")  # fails, still a reset
        assert wait_for(lambda: (QApplication.processEvents(), len(resets) == 3)[1])
        midi.shutdown()
        assert len(resets) == 4
    finally:
        midi.shutdown()


def test_disable_env_blocks_real_spawn(tmp_path, monkeypatch):
    monkeypatch.setenv("ORGANIZER_DISABLE_SOUND", "1")
    _app()
    organ = OrganService(tmp_path / "organizer.json")
    store = SoundSettingsStore(tmp_path / "sound-engine.json")
    service = SoundService(organ, SimpleNamespace(driver=FakeDriver()), store)
    try:
        service.start()
        assert service.status == "stopped"
    finally:
        service.shutdown()


# -- audio driver: restart and fallback to shared ---------------------------

def _exclusive(s, factory=None):
    s.store.save(SoundSettings(enabled=True, driver="wasapi-exclusive"))
    s.service._settings = s.store.load()
    if factory is not None:
        s.service._factory = factory
    s.fallbacks = []
    s.service.driver_fallback.connect(s.fallbacks.append)


def _failing_factory(s, fail_when):
    """Factory whose handle answers Failed when ``fail_when(settings)``."""
    def factory(settings):
        process = FakeProcess(settings)
        s.processes.append(process)
        if fail_when(settings):
            process.outbox.append(Failed("device busy"))
        return process
    return factory


def test_driver_change_restarts_the_engine(setup):
    setup.run()
    setup.service.apply_settings(SoundSettings(driver="wasapi-exclusive"))
    assert len(setup.processes) == 2
    assert setup.process.settings.driver == "wasapi-exclusive"


def test_exclusive_failure_falls_back_to_shared(setup):
    _exclusive(setup, _failing_factory(
        setup, lambda st: st.driver == "wasapi-exclusive"))
    setup.service.start()
    setup.service.poll()
    assert setup.service.settings.driver == "shared"
    assert setup.store.load().driver == "shared"
    assert len(setup.fallbacks) == 1 and "device busy" in setup.fallbacks[0]
    assert len(setup.processes) == 2
    assert setup.process.settings.driver == "shared"
    assert setup.statuses == ["starting", "stopped", "starting"]
    assert setup.errors == []


def test_fallback_start_exception(setup):
    def factory(settings):
        if settings.driver == "wasapi-exclusive":
            raise RuntimeError("device busy")
        process = FakeProcess(settings)
        setup.processes.append(process)
        return process

    _exclusive(setup, factory)
    setup.service.start()
    assert setup.service.settings.driver == "shared"
    assert setup.store.load().driver == "shared"
    assert len(setup.fallbacks) == 1 and "device busy" in setup.fallbacks[0]
    assert len(setup.processes) == 1
    assert setup.statuses == ["starting", "stopped", "starting"]


def test_shared_failure_after_fallback_is_a_normal_error(setup):
    calls = []
    inner = _failing_factory(setup, lambda st: True)

    def factory(settings):
        calls.append(settings.driver)
        return inner(settings)

    _exclusive(setup, factory)
    setup.service.start()
    setup.service.poll()
    setup.service.poll()
    assert calls == ["wasapi-exclusive", "shared"]
    assert setup.service.status == "error"
    assert len(setup.errors) == 1
    assert len(setup.fallbacks) == 1


def test_shared_failure_does_not_fall_back(setup):
    fallbacks = []
    setup.service.driver_fallback.connect(fallbacks.append)
    _fail_start(setup)
    assert fallbacks == []
    assert setup.service.status == "error"


def test_unexpected_exit_in_exclusive_does_not_fall_back(setup):
    _exclusive(setup)
    setup.run()
    setup.process.alive = False
    setup.service.poll()
    assert setup.service.status == "error"
    assert setup.fallbacks == []
    assert setup.service.settings.driver == "wasapi-exclusive"
