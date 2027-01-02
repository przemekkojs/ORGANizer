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
from organizer.services.auto_volume import TARGET_PEAK  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.services.sound_service import SoundService  # noqa: E402
from sound.protocol import (  # noqa: E402
    DrawnState, Failed, FullSync, KeyboardsChanged, NoteEvent, Ready,
    AudioConfigChanged, ReleaseAll, STREAM_STOPPED, SettingsChanged, Shutdown, Stage,
    Stats, StreamStatus, VoiceAdded, VoiceChanged, VoiceRemoved,
    KeyboardModulation, ModulationChanged, TuningChanged,
    KeyboardPlacement, PlacementChanged,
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

    def started(self, driver="shared"):
        """Script the messages of a start whose stream opened."""
        self.outbox += [StreamStatus(True, None, driver), Ready()]

    def messages(self, kind):
        with self._lock:
            return [m for m in self.sent if isinstance(m, kind)]


class FakeDriver:
    def __init__(self):
        self.listeners = []
        self.unison_listeners = []

    def add_virtual_note_listener(self, listener):
        return self._add(self.listeners, listener)

    def add_unison_note_listener(self, listener):
        return self._add(self.unison_listeners, listener)

    @staticmethod
    def _add(listeners, listener):
        listeners.append(listener)

        def remove():
            if listener in listeners:
                listeners.remove(listener)
        return remove


def wait_for(condition, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.005)
    return condition()


class Setup:
    def __init__(self, tmp_path, mode="synth", exits_on_shutdown=True):
        _app()
        self.organ = OrganService(tmp_path / "organizer.json")
        self.organ.create_empty_profile("Sound")
        self.great = self.organ.add_keyboard("Great", "Manual", "great")
        self.v1 = self.organ.add_voice(
            self.great.object_id, "Principal", VoiceType.PRINCIPAL, "8'")
        self.v2 = self.organ.add_voice(
            self.great.object_id, "Quint", VoiceType.FLUTE, "2 2/3'")
        self.organ.state.engine_mode = mode
        self.driver = FakeDriver()
        self.midi = SimpleNamespace(driver=self.driver)
        self.store = SoundSettingsStore(tmp_path / "sound-engine.json")
        self.store.save(SoundSettings())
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
        """Start and deliver StreamStatus + Ready."""
        self.service.start()
        self.process.started(self.service.settings.driver)
        self.service.poll()

    def set_mode(self, mode):
        """What a profile switch or a mode change does."""
        self.organ.state.engine_mode = mode
        self.service.sync_registry()

    def tap(self, channel, note, on):
        for listener in list(self.driver.listeners):
            listener(channel, note, on)


PRINCIPAL_PRESET = (("volume_db", 2.0),)  # sent because of the voice's name


def _user_voices(sync):
    """Without the section's fixed voices, which every FullSync carries."""
    return tuple(v for v in sync.voices if v.voice_id < 256)


@pytest.fixture
def setup(tmp_path):
    s = Setup(tmp_path)
    yield s
    s.service.shutdown()


def test_settings_path_and_load(setup):
    assert setup.service.settings == SoundSettings()


def test_start_reports_running_after_stream_status_and_ready(setup):
    setup.service.start()
    assert setup.statuses == ["starting"]
    setup.process.outbox.append(Stage("Compiling", 0.3))
    setup.process.outbox.append(StreamStatus(True, None, "shared"))
    setup.service.poll()
    assert setup.statuses == ["starting"]  # not ready yet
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
    assert _user_voices(sync) == (
        VoiceAdded(setup.v1.voice_id, "Principal", "principal", "8", synth=PRINCIPAL_PRESET),
        VoiceAdded(setup.v2.voice_id, "Quint", "flute", "2 2/3", synth=(("brightness", 0.42),)),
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
        VoiceAdded(v3.voice_id, "Trumpet", "reed", "8",
                   synth=(("aggression", 0.6), ("brightness", 0.62), ("volume_db", 1.0)))]
    assert setup.process.messages(KeyboardsChanged)[-1].keyboards[0][2] == (
        setup.v1.voice_id, setup.v2.voice_id, v3.voice_id)
    assert len(setup.process.messages(FullSync)) == 1

    setup.v1.name = "Principal Major"
    setup.service.sync()
    assert wait_for(lambda: setup.process.messages(VoiceChanged))
    assert setup.process.messages(VoiceChanged) == [
        VoiceChanged(setup.v1.voice_id, "Principal Major", "principal", "8",
                     synth=(("aggression", 0.58), ("brightness", 0.56), ("volume_db", 2.0)))]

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
    setup.process.started()
    setup.service.poll()
    setup.tap(1, 62, True)
    assert wait_for(lambda: setup.process.messages(NoteEvent))
    time.sleep(0.05)
    assert setup.process.messages(NoteEvent) == [NoteEvent(1, 62, True)]
    setup.service.stop()
    setup.tap(1, 63, True)
    time.sleep(0.05)
    assert setup.process.messages(NoteEvent) == [NoteEvent(1, 62, True)]


def test_off_mode_stops_and_sends_shutdown(setup):
    setup.run()
    process = setup.process
    setup.set_mode("off")
    assert process.messages(Shutdown) == [Shutdown()]
    assert process.joined and process.closed and not process.terminated
    assert setup.statuses[-1] == "stopped"


def test_off_mode_never_starts_the_process(tmp_path):
    s = Setup(tmp_path, mode="off")
    try:
        s.service.start()
        s.service.apply_settings(SoundSettings(device="Other"))
        assert s.processes == []
        assert s.statuses == []
    finally:
        s.service.shutdown()


def test_profile_switch_applies_the_mode(setup):
    setup.run()
    first = setup.process
    setup.set_mode("off")
    assert setup.service.status == "stopped"
    assert first.closed and not first.alive
    setup.set_mode("synth")
    assert len(setup.processes) == 2
    assert not first.alive
    setup.process.started()
    setup.service.poll()
    assert wait_for(lambda: setup.process.messages(FullSync))
    assert len(setup.process.messages(FullSync)) == 1


def test_mode_off_before_ready_stops_the_process(setup):
    setup.service.start()
    setup.organ.state.engine_mode = "off"
    setup.process.started()
    setup.service.poll()
    assert setup.service.status == "stopped"
    assert setup.process.closed
    assert setup.process.messages(FullSync) == []


def test_toggling_the_mode_leaves_no_orphans(setup):
    for _ in range(3):
        setup.set_mode("synth")
        setup.set_mode("off")
    assert len(setup.processes) == 3
    assert all(not p.alive and p.closed for p in setup.processes)


def test_sampler_profile_runs_the_engine(setup):
    setup.organ.state.engine_mode = "sampler"
    assert setup.service.engine_mode == "sampler"
    setup.service.start()
    assert len(setup.processes) == 1


def test_full_sync_carries_tuning_modulation_and_mode(setup):
    kb = setup.great.object_id
    swell = setup.organ.add_controller("Swell", "Pedal", "dev", 11)
    setup.organ.set_keyboard_swell(kb, swell.object_id)
    swell.value, swell.value_received = 40, True
    setup.organ.set_tuning(432.0, "vallotti")
    setup.organ.set_tremolo_enabled(kb, True)
    setup.run()
    assert wait_for(lambda: setup.process.messages(FullSync))
    sync = setup.process.messages(FullSync)[0]
    assert sync.tuning == TuningChanged(432.0, "vallotti")
    assert sync.modulation == ModulationChanged((KeyboardModulation(kb, 40, True),))
    assert sync.mode == "synth"
    setup.service.sync()
    time.sleep(0.05)
    assert setup.process.messages(TuningChanged) == []
    assert setup.process.messages(ModulationChanged) == []


def _swell_setup(setup, **attributes):
    swell = setup.organ.add_controller("Swell", "Pedal", "dev", 11)
    setup.organ.set_keyboard_swell(setup.great.object_id, swell.object_id)
    for name, value in attributes.items():
        setattr(swell, name, value)
    return swell


def _swell_of(setup):
    return setup.service._modulation().keyboards[0].swell


def test_swell_is_open_until_a_value_arrives(setup):
    swell = _swell_setup(setup)
    assert _swell_of(setup) is None
    setup.organ.set_value("Swell", swell.object_id, 0)
    assert _swell_of(setup) == 0


def test_inactive_swell_is_open(setup):
    _swell_setup(setup, value=40, value_received=True, active=False)
    assert _swell_of(setup) is None


def test_swell_shape_reaches_the_modulation(setup):
    swell = _swell_setup(setup)
    setup.run()
    setup.organ.set_swell_shape(swell.object_id, depth_db=30, shape="linear")
    setup.service.sync_modulation()
    assert wait_for(lambda: setup.process.messages(ModulationChanged))
    entry = setup.process.messages(ModulationChanged)[-1].keyboards[0]
    assert (entry.swell_depth_db, entry.swell_shape) == (30.0, "linear")


def test_tuning_change_sends_tuning_changed_once(setup):
    setup.run()
    setup.organ.set_tuning(415.0, "meantone4")
    setup.service.sync()
    setup.service.sync()
    assert wait_for(lambda: setup.process.messages(TuningChanged))
    time.sleep(0.05)
    assert setup.process.messages(TuningChanged) == [TuningChanged(415.0, "meantone4")]


def test_tremolo_listener_sends_modulation(setup):
    setup.run()
    kb = setup.great.object_id
    setup.organ.set_tremolo_enabled(kb, True)
    assert wait_for(lambda: setup.process.messages(ModulationChanged))
    assert setup.process.messages(ModulationChanged) == [
        ModulationChanged((KeyboardModulation(kb, None, True),))]


def test_modulation_carries_the_keyboard_tremolo_rate(setup):
    setup.run()
    kb = setup.great.object_id
    setup.organ.set_tremolo_rate(kb, 6.2)
    setup.service.sync()
    assert wait_for(lambda: setup.process.messages(ModulationChanged))
    assert setup.process.messages(ModulationChanged)[-1] == ModulationChanged(
        (KeyboardModulation(kb, None, False, tremolo_rate_hz=6.2),))


def test_shutdown_removes_the_tremolo_listener(setup, monkeypatch):
    calls = []
    monkeypatch.setattr(setup.service, "sync_modulation", lambda: calls.append(1))
    setup.organ.set_tremolo_enabled(setup.great.object_id, True)
    assert calls == [1]
    setup.service.shutdown()
    setup.organ.set_tremolo_enabled(setup.great.object_id, False)
    assert calls == [1]


def test_general_swell_moves_the_assigned_swell_in_the_engine(setup):
    swell = _swell_setup(setup)
    general = setup.organ.add_general_swell("All", "dev", 7)
    setup.organ.assign_general_swell(general.object_id, swell.object_id, True)
    setup.run()
    setup.organ.set_value("General Swell", general.object_id, 90)
    setup.service.poll()
    assert wait_for(lambda: setup.process.messages(ModulationChanged))
    assert setup.process.messages(ModulationChanged) == [ModulationChanged((
        KeyboardModulation(setup.great.object_id, 90, False),))]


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


def test_mode_off_and_on_in_error_state_retries(setup):
    _fail_start(setup)
    setup.set_mode("off")
    assert setup.statuses[-1] == "stopped"
    setup.set_mode("synth")
    assert len(setup.processes) == 2


def test_volume_change_sends_settings_changed(setup):
    setup.run()
    setup.service.apply_settings(SoundSettings(master_volume=0.5, max_polyphony=64))
    assert wait_for(lambda: setup.process.messages(SettingsChanged))
    assert setup.process.messages(SettingsChanged) == [
        SettingsChanged(48000, 64, 0.5)]
    assert len(setup.processes) == 1


def test_device_change_reopens_in_process_without_full_sync(setup):
    setup.run()
    setup.service.apply_settings(SoundSettings(device="New"))
    assert wait_for(lambda: setup.process.messages(AudioConfigChanged))
    assert len(setup.processes) == 1
    assert setup.process.sent[-1] == AudioConfigChanged("New", 512, "shared")
    assert len(setup.process.messages(FullSync)) == 1
    assert setup.process.messages(Shutdown) == []


def test_device_and_volume_change_send_both_messages(setup):
    setup.run()
    setup.service.apply_settings(SoundSettings(buffer_size=256, master_volume=0.5))
    assert wait_for(lambda: setup.process.messages(SettingsChanged))
    assert setup.process.sent[-2:] == [
        AudioConfigChanged(None, 256, "shared"), SettingsChanged(48000, 2048, 0.5)]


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
        processes[-1].started()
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
    s.store.save(SoundSettings(driver="wasapi-exclusive"))
    s.service._settings = s.store.load()
    if factory is not None:
        s.service._factory = factory
    s.fallbacks = []
    s.service.driver_fallback.connect(s.fallbacks.append)


def test_driver_change_reopens_in_process(setup):
    setup.run()
    setup.service.apply_settings(SoundSettings(driver="wasapi-exclusive"))
    assert wait_for(lambda: setup.process.messages(AudioConfigChanged))
    assert setup.process.messages(AudioConfigChanged) == [
        AudioConfigChanged(None, 512, "wasapi-exclusive")]
    assert len(setup.processes) == 1


@pytest.mark.parametrize("running", [False, True])
def test_exclusive_failure_falls_back_to_shared_in_process(setup, running):
    _exclusive(setup)
    if running:  # a reopen that fails mid-session
        setup.run()
    else:
        setup.service.start()
    setup.process.outbox.append(StreamStatus(False, "busy", "wasapi-exclusive"))
    if not running:
        setup.process.outbox.append(Ready())
    setup.service.poll()
    assert setup.fallbacks == ["busy"]
    assert setup.store.load().driver == "shared"
    assert wait_for(lambda: setup.process.messages(AudioConfigChanged))
    assert setup.process.messages(AudioConfigChanged) == [
        AudioConfigChanged(None, 512, "shared")]
    assert len(setup.processes) == 1
    assert setup.errors == []
    assert setup.service.status != "running"
    setup.process.outbox.append(StreamStatus(True, None, "shared"))
    setup.service.poll()
    assert setup.service.status == "running"


def test_shared_stream_failure_is_an_error_but_keeps_the_session(setup):
    setup.run()
    setup.process.outbox.append(StreamStatus(False, "gone", "shared"))
    setup.service.poll()
    assert setup.service.status == "error"
    assert setup.errors == ["gone"]
    assert not setup.process.closed
    setup.service.apply_settings(SoundSettings(device="Other"))
    assert wait_for(lambda: setup.process.messages(AudioConfigChanged))
    setup.process.outbox.append(StreamStatus(True, None, "shared"))
    setup.service.poll()
    assert setup.service.status == "running"
    assert len(setup.processes) == 1


def test_stopped_exclusive_stream_does_not_fall_back(setup):
    _exclusive(setup)
    setup.run()
    setup.process.outbox.append(
        StreamStatus(False, STREAM_STOPPED, "wasapi-exclusive"))
    setup.service.poll()
    assert setup.service.status == "error"
    assert setup.errors == [STREAM_STOPPED]
    assert setup.fallbacks == []
    assert setup.store.load().driver == "wasapi-exclusive"
    time.sleep(0.05)
    assert setup.process.messages(AudioConfigChanged) == []
    assert not setup.process.closed


@pytest.mark.parametrize("ready", [False, True])
def test_fatal_failure_in_exclusive_does_not_fall_back(setup, ready):
    _exclusive(setup)
    if ready:
        setup.run()
    else:
        setup.service.start()
    setup.process.outbox.append(Failed("sound engine crashed (render panic)"))
    setup.service.poll()
    assert setup.service.status == "error"
    assert setup.fallbacks == []
    assert setup.store.load().driver == "wasapi-exclusive"
    assert len(setup.processes) == 1


def test_registry_is_synced_while_the_stream_is_down(setup):
    setup.service.start()
    setup.process.outbox += [StreamStatus(False, "gone", "shared"), Ready()]
    setup.service.poll()
    assert setup.service.status == "error"
    assert wait_for(lambda: setup.process.messages(FullSync))
    setup.tap(1, 60, True)
    setup.service.release_all()
    assert wait_for(lambda: setup.process.messages(ReleaseAll))
    assert setup.process.messages(NoteEvent) == [NoteEvent(1, 60, True)]


def test_limiter_changed_emitted_on_change_only(setup):
    changes = []
    setup.service.limiter_changed.connect(changes.append)
    setup.run()
    setup.process.outbox += [Stats(1, 0, flag) for flag in (False, True, True, False)]
    setup.service.poll()
    assert changes == [True, False]


def test_limiter_clears_when_the_engine_stops(setup):
    changes = []
    setup.service.limiter_changed.connect(changes.append)
    setup.run()
    setup.process.outbox.append(Stats(1, 0, True))
    setup.service.poll()
    setup.service.stop()
    assert changes == [True, False]


def test_plays_locally_follows_the_mode_and_the_disable_env(tmp_path, monkeypatch):
    monkeypatch.setenv("ORGANIZER_DISABLE_SOUND", "1")
    s = Setup(tmp_path)
    try:
        assert s.service.plays_locally()  # an injected factory is not blocked
        s.service._factory = None
        assert not s.service.plays_locally()
        monkeypatch.delenv("ORGANIZER_DISABLE_SOUND")
        assert s.service.plays_locally()
        s.organ.state.engine_mode = "off"
        assert not s.service.plays_locally()
    finally:
        s.service.shutdown()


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
    _exclusive(setup)
    setup.service.start()
    setup.process.outbox += [
        StreamStatus(False, "busy", "wasapi-exclusive"), Ready(),
        StreamStatus(False, "no device", "shared")]
    setup.service.poll()
    assert setup.service.status == "error"
    assert setup.errors == ["no device"]
    assert setup.fallbacks == ["busy"]
    assert len(setup.processes) == 1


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


def test_level_follows_stats_and_is_zero_when_stopped(setup):
    levels = []
    setup.service.level_changed.connect(levels.append)
    assert setup.service.level == 0.0
    setup.run()
    setup.process.outbox.append(Stats(1, 0, False, 0.42))
    setup.service.poll()
    assert setup.service.level == 0.42
    assert levels[-1] == 0.42
    setup.service.stop()
    assert setup.service.level == 0.0
    assert levels[-1] == 0.0


def test_full_sync_carries_the_reverb(setup):
    from sound.protocol import ReverbChanged
    setup.organ.set_reverb("builtin:medium", 90, 20)
    setup.run()
    assert wait_for(lambda: setup.process.messages(FullSync))
    assert setup.process.messages(FullSync)[0].reverb == ReverbChanged("builtin:medium", 90, 20)
    setup.service.sync()
    time.sleep(0.05)
    assert setup.process.messages(ReverbChanged) == []


def test_reverb_change_sends_reverb_changed_once(setup):
    from sound.protocol import ReverbChanged
    setup.run()
    setup.organ.set_reverb("builtin:large", 100, 35)
    setup.service.sync_reverb()
    setup.service.sync()
    assert wait_for(lambda: setup.process.messages(ReverbChanged))
    time.sleep(0.05)
    assert setup.process.messages(ReverbChanged) == [ReverbChanged("builtin:large", 100, 35)]


def test_reverb_entries_are_the_builtin_rooms(setup, tmp_path):
    setup.service._sampler_preferences = lambda: (tmp_path / "lib", 75)
    assert [e.id for e in setup.service.reverb_entries()] == [
        "builtin:small", "builtin:medium", "builtin:large"]


def test_reverb_entries_include_the_library_rooms(setup, tmp_path):
    import numpy as np
    from tests.voicelib.builders import write_wav
    from voicelib.reverbs import ReverbLibrary
    wav = write_wav(tmp_path / "hall.wav", (np.arange(4800) % 7 / 20).tolist())
    ReverbLibrary(tmp_path / "lib").import_wav(wav, "Old Hall")
    setup.service._sampler_preferences = lambda: (tmp_path / "lib", 75)
    entries = setup.service.reverb_entries()
    assert [e.id for e in entries][-1] == "library:old-hall"
    assert (entries[-1].name, entries[-1].kind) == ("Old Hall", "library")
    assert [e.id for e in entries[:3]] == ["builtin:small", "builtin:medium", "builtin:large"]


def test_full_sync_carries_width_and_placement(setup):
    pedal = setup.organ.add_keyboard("Pedal", "Pedal", "pedal-device")
    setup.organ.set_voice_width(setup.v1.voice_id, 30)
    setup.run()
    assert wait_for(lambda: setup.process.messages(FullSync))
    sync = setup.process.messages(FullSync)[0]
    assert [voice.width for voice in _user_voices(sync)] == [30, 0]
    assert sync.placement == PlacementChanged((
        KeyboardPlacement(setup.great.object_id, "center", "middle", "middle", False),
        KeyboardPlacement(pedal.object_id, "center", "bottom", "middle", True)))
    setup.service.sync()
    time.sleep(0.05)
    assert setup.process.messages(PlacementChanged) == []


def test_width_and_position_changes_send_only_their_own_message(setup):
    setup.run()
    setup.organ.set_voice_width(setup.v1.voice_id, -50)
    setup.service.sync()
    assert wait_for(lambda: setup.process.messages(VoiceChanged))
    assert [m.width for m in setup.process.messages(VoiceChanged)] == [-50]
    setup.organ.set_keyboard_position(setup.great.object_id, "depth", "far")
    setup.service.sync()
    assert wait_for(lambda: setup.process.messages(PlacementChanged))
    time.sleep(0.05)
    assert setup.process.messages(PlacementChanged)[0].keyboards[0].depth == "far"
    assert setup.process.messages(KeyboardsChanged) == []
    assert len(setup.process.messages(VoiceChanged)) == 1


def test_a_restart_sends_the_current_width_and_placement(setup):
    setup.run()
    setup.organ.set_voice_width(setup.v1.voice_id, 70)
    setup.organ.set_keyboard_position(setup.great.object_id, "lr", "left")
    setup.service.stop()
    setup.run()
    assert wait_for(lambda: setup.process.messages(FullSync))
    sync = setup.process.messages(FullSync)[0]
    assert sync.voices[0].width == 70
    assert sync.placement.keyboards[0].lr == "left"


def test_a_fit_reaches_the_engine_as_a_voice_change(setup):
    setup.run()
    correction = tuple((1.0,) * 32 for _ in range(6))
    setup.organ.apply_voice_fit(setup.v1.voice_id, correction,
                                {"volume_db": 0.0, "noise": 0.5, "attack": 1.0}, "A")
    setup.service.sync()
    assert wait_for(lambda: setup.process.messages(VoiceChanged))
    assert setup.process.messages(VoiceChanged)[0].correction == correction


def test_modulation_carries_the_keyboard_tremolo_depth(setup):
    setup.run()
    kb = setup.great.object_id
    setup.organ.set_tremolo_depth(kb, 30)
    setup.service.sync()
    assert wait_for(lambda: setup.process.messages(ModulationChanged))
    assert setup.process.messages(ModulationChanged)[-1] == ModulationChanged(
        (KeyboardModulation(kb, None, False, tremolo_depth_cents=30.0),))


def _measure(setup):
    setup.run()
    assert wait_for(lambda: setup.process.messages(FullSync))
    assert setup.service.start_auto_volume() is True
    assert wait_for(lambda: any(m.on for m in setup.process.messages(NoteEvent)))


def _stats(setup, *peaks):
    setup.process.outbox += [Stats(1, 0, peak=peak) for peak in peaks]
    setup.service.poll()


def _sent_after_measurement(setup):
    """Waits for the Note Offs, then returns every message."""
    assert wait_for(lambda: any(not m.on for m in setup.process.messages(NoteEvent)))
    wait_for(lambda: False, timeout=0.05)
    return list(setup.process.sent)


def test_auto_volume_sends_tutti_then_the_chord(setup):
    _measure(setup)
    sent = setup.process.sent
    start = next(i for i, m in enumerate(sent) if isinstance(m, ReleaseAll))
    drawn, modulation, first = sent[start + 1:start + 4]
    assert drawn == DrawnState(frozenset({setup.v1.voice_id, setup.v2.voice_id}))
    assert isinstance(modulation, ModulationChanged)
    assert all(m.swell is None and not m.tremolo for m in modulation.keyboards)
    assert isinstance(first, NoteEvent) and first.on
    assert setup.service.start_auto_volume() is False


def test_auto_volume_needs_a_running_engine(setup):
    assert setup.service.start_auto_volume() is False


def test_auto_volume_keeps_device_notes_and_state_changes_out(setup):
    _measure(setup)
    before = len(setup.process.messages(DrawnState))
    setup.tap(1, 61, True)
    setup.service.sync()
    setup.service.sync_drawn()
    wait_for(lambda: False, timeout=0.05)
    assert len(setup.process.messages(DrawnState)) == before
    assert not any(m.note == 61 for m in setup.process.messages(NoteEvent))


def test_auto_volume_sets_the_master_from_the_loudest_stats(setup):
    _measure(setup)
    results = []
    setup.service.auto_volume_finished.connect(results.append)
    master = setup.service.settings.master_volume
    _stats(setup, 9.0, 1.0, 2 * TARGET_PEAK)  # the first one does not count
    setup.service._measure_timer.timeout.emit()
    assert results == [pytest.approx(master / 2)]
    assert setup.store.load().master_volume == pytest.approx(master / 2)
    _sent_after_measurement(setup)
    assert not setup.service.measuring_volume


def test_cancelled_auto_volume_restores_the_state_and_keeps_the_master(setup):
    _measure(setup)
    results = []
    setup.service.auto_volume_finished.connect(results.append)
    master = setup.service.settings.master_volume
    _stats(setup, 0.5, 0.5)
    setup.service.cancel_auto_volume()
    sent = _sent_after_measurement(setup)
    assert [m for m in sent if isinstance(m, DrawnState)][-1] == setup.service._drawn()
    assert results == [None]
    assert setup.service.settings.master_volume == master


def test_auto_volume_without_a_signal_changes_nothing(setup):
    _measure(setup)
    results = []
    setup.service.auto_volume_finished.connect(results.append)
    master = setup.service.settings.master_volume
    _stats(setup, 0.0, 0.0)
    setup.service._measure_timer.timeout.emit()
    assert results == [None]
    assert setup.service.settings.master_volume == master


@pytest.mark.parametrize("interrupt", [
    lambda s: s.service.sync_registry(),
    lambda s: s.service.release_all(),
    lambda s: s.service.stop(),
    lambda s: s.service.shutdown(),
    lambda s: (s.process.outbox.append(StreamStatus(False, STREAM_STOPPED, "shared")),
               s.service.poll()),
])
def test_auto_volume_is_interrupted(setup, interrupt):
    _measure(setup)
    results = []
    setup.service.auto_volume_finished.connect(results.append)
    master = setup.service.settings.master_volume
    interrupt(setup)
    assert results == [None]
    assert not setup.service.measuring_volume
    assert setup.service.settings.master_volume == master


def test_reverb_width_is_sent(setup):
    from sound.protocol import ReverbChanged
    setup.run()
    setup.organ.set_reverb("builtin:large", 100, 35, 60)
    setup.service.sync_reverb()
    assert wait_for(lambda: setup.process.messages(ReverbChanged))
    assert setup.process.messages(ReverbChanged)[-1] == ReverbChanged(
        "builtin:large", 100, 35, 60)
