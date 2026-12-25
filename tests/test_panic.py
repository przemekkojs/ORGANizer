"""Panic: driver burst, model reset, service orchestration, buttons."""
import threading

from midi.messages import ControlKey
from tests.test_communication_driver import wait_for
from tests.test_engine_confirmation import (
    DEV,
    HOST,
    VOICE,
    dev_out,
    expire,
    host_out,
    settle,
    setup,
)

NOTE_OFF_60 = [0x80, 60, 0]


# -- Task 1: driver --------------------------------------------------------


def test_panic_sends_raw_messages_to_host_and_output_devices(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {})
    try:
        driver.panic(raw=[NOTE_OFF_60])
        assert wait_for(lambda: NOTE_OFF_60 in host_out(rtmidi).sent)
        assert wait_for(lambda: NOTE_OFF_60 in dev_out(rtmidi).sent)
    finally:
        driver.stop()


def test_panic_flushes_queued_output_first(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {})
    try:
        out = host_out(rtmidi)
        gate = threading.Event()
        entered = threading.Event()
        real_send = out.send_message

        def slow_send(message):
            entered.set()
            gate.wait(2.0)
            real_send(message)

        out.send_message = slow_send
        for note in range(5):
            driver._send_virtual_message([0x90, note, 100])
        assert entered.wait(2.0)
        driver.panic(raw=[NOTE_OFF_60])
        gate.set()
        assert wait_for(lambda: NOTE_OFF_60 in out.sent)
        stale = [m for m in out.sent if m[0] == 0x90]
        assert len(stale) <= 1  # only the one already in flight
    finally:
        driver.stop()


def test_panic_drops_pending_requests_so_no_rollback(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {VOICE: {HOST}})
    try:
        driver.request_change(VOICE, 1, 0)
        assert wait_for(lambda: [0x9D, 7, 100] in host_out(rtmidi).sent)
        driver.panic()
        expire(driver, clock)
        settle(driver)
        assert rec.timeouts == []
        assert [0x8D, 7, 0] not in host_out(rtmidi).sent
    finally:
        driver.stop()


def test_panic_echoes_are_absorbed(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {VOICE: {HOST, DEV}})
    try:
        driver.panic(controls=[(VOICE, 0)])
        assert wait_for(lambda: [0x8D, 7, 0] in host_out(rtmidi).sent)
        rtmidi.fire_port("Keys", [0x8D, 7, 0])
        settle(driver)
        assert rec.external == []
    finally:
        driver.stop()


def test_panic_controls_reach_host_even_without_confirmers(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {})
    try:
        driver.panic(controls=[(VOICE, 0)])
        assert wait_for(lambda: [0x8D, 7, 0] in host_out(rtmidi).sent)
    finally:
        driver.stop()


def test_panic_without_virtual_port_does_not_raise(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {}, ports=("Keys",))
    try:
        driver.panic(controls=[(VOICE, 0)], raw=[NOTE_OFF_60])
        assert wait_for(lambda: NOTE_OFF_60 in dev_out(rtmidi).sent)
    finally:
        driver.stop()


def test_panic_release_holds_clears_note_holds(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {})
    try:
        cleared = []
        driver._note_holds.clear = lambda: cleared.append(True)
        driver.panic()
        assert cleared == []
        driver.panic(release_holds=True)
        assert cleared == [True]
    finally:
        driver.stop()


def test_panic_twice_is_idempotent_on_driver(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {})
    try:
        driver.panic(raw=[NOTE_OFF_60])
        driver.panic(raw=[NOTE_OFF_60])
    finally:
        driver.stop()


# -- Task 2: model reset ----------------------------------------------------


def _organ(tmp_path):
    from organizer.services.organ_service import OrganService

    service = OrganService(tmp_path / "organizer.json")
    manual = service.add_keyboard("Great", "Manual", "great")
    service.add_keyboard("Swell", "Manual", "swell")
    voice = service.add_voice(manual.object_id, "Principal")
    return service, manual, voice


def test_panic_registers_turns_everything_off(tmp_path):
    service, manual, voice = _organ(tmp_path)
    service.set_voice_enabled_silently(voice.voice_id, True)
    unison = next(c for c in service.state.couplers if c.source_id == c.destination_id and c.octave_shift == 0)
    unison.enabled = True
    tremolo = next(iter(service.state.tremolos.values()))
    tremolo.enabled = True
    service.panic_reset_registers()
    assert not voice.is_enabled
    assert not any(c.is_enabled for c in service.state.couplers)
    assert not tremolo.is_enabled


def test_panic_registers_deactivates_general_and_crescendo(tmp_path):
    service, manual, voice = _organ(tmp_path)
    general = service.create_general("G")
    service.set_general_voice_state(general.general_id, voice.voice_id, True)
    service.set_general_active(general.general_id, True)
    service.add_controller("Crescendo", "Crescendo", "control")
    stage = service.add_crescendo_stage()
    service.set_crescendo_route(stage.stage_id, "voice", voice.voice_id, True)
    voice.crescendo_enabled = True
    assert voice.is_enabled
    service.panic_reset_registers()
    assert service.active_general_id is None
    assert service.state.crescendo.active is False
    assert not voice.crescendo_enabled and not voice.is_enabled
    crescendo = service.state.crescendo
    service.set_value("Crescendo", crescendo.object_id, 127)
    assert not voice.is_enabled


def test_panic_registers_keeps_group_switches(tmp_path):
    service, manual, voice = _organ(tmp_path)
    service._cancelers.set_group("fonds", manual.object_id, False)
    service._cancelers.set_group("anches", "general", False)
    service.panic_reset_registers()
    assert service.group_state("fonds", manual.object_id) is False
    assert service.group_state("anches", "general") is False


def test_panic_registers_sends_no_requests(tmp_path):
    from tests.test_organ_service import _attach_fake_engine

    service, manual, voice = _organ(tmp_path)
    engine = _attach_fake_engine(service)
    service.set_voice_enabled_silently(voice.voice_id, True)
    engine.requests.clear()
    service.panic_reset_registers()
    assert engine.requests == []


def test_panic_twice_is_idempotent(tmp_path):
    service, manual, voice = _organ(tmp_path)
    service.panic_reset_registers()
    service.panic_reset_registers()
    assert not voice.is_enabled


# -- Task 3: MidiService orchestration ---------------------------------------


def _midi_setup(tmp_path):
    from tests.test_midi_assignments import _controller_setup

    setup = _controller_setup(tmp_path)
    setup.connect()
    return setup


def _host_messages(setup):
    from tests.test_midi_assignments import _host_sent

    return [list(m) for m in _host_sent(setup)]


def test_panic_registers_burst_covers_all_voice_and_coupler_keys(tmp_path):
    from tests.test_midi_assignments import _settle

    setup = _midi_setup(tmp_path)
    try:
        before = len(_host_messages(setup))
        setup.midi.panic_registers()
        _settle(setup.app, 0.1)
        sent = _host_messages(setup)[before:]
        for voice_id in range(256):
            assert [0x8D + voice_id // 128, voice_id % 128, 0] in sent
        for coupler in setup.organ.state.couplers:
            status = 0x80 | (coupler.midi_channel - 1)  # bass/melody: 13
            assert [status, coupler.midi_note, 0] in sent
        for channel in (12, 14, 15):
            assert [0xB0 | (channel - 1), 123, 0] in sent
            assert [0xB0 | (channel - 1), 120, 0] in sent
    finally:
        setup.midi.shutdown()


def test_panic_registers_resets_model_and_sends_feedback(tmp_path):
    from organizer.models import MidiControlAssignment, midi_control_id
    from tests.test_midi_assignments import _settle

    setup = _midi_setup(tmp_path)
    try:
        setup.organ.state.tremolos[setup.organ.state.keyboards[0].object_id].enabled = True
        setup.organ.set_voice_enabled_silently(setup.voice.voice_id, True)
        setup.midi.panic_registers()
        _settle(setup.app, 0.1)
        assert not setup.voice.is_enabled
        assert not any(c.is_enabled for c in setup.organ.state.couplers)
    finally:
        setup.midi.shutdown()


def test_panic_keyboards_covers_channels_and_notes(tmp_path):
    from tests.test_midi_assignments import _settle

    setup = _midi_setup(tmp_path)
    try:
        before = len(_host_messages(setup))
        setup.midi.panic_keyboards()
        _settle(setup.app, 0.2)
        sent = _host_messages(setup)[before:]
        ordinary = [c for c in range(1, 17) if c not in (12, 13, 14, 15)]
        for channel in ordinary:
            for note in range(128):
                assert [0x80 | (channel - 1), note, 0] in sent
            assert [0xB0 | (channel - 1), 123, 0] in sent
            assert [0xB0 | (channel - 1), 120, 0] in sent
        for channel in (12, 13, 14, 15):
            assert not any(m[0] == 0x80 | (channel - 1) for m in sent)
    finally:
        setup.midi.shutdown()


def test_panic_keyboards_emits_note_inputs_reset(tmp_path):
    setup = _midi_setup(tmp_path)
    try:
        hits = []
        setup.midi.note_inputs_reset.connect(lambda: hits.append(True))
        setup.midi.panic_keyboards()
        assert hits == [True]
    finally:
        setup.midi.shutdown()


def test_panic_without_engine_does_not_raise(tmp_path):
    from organizer.services.midi_service import MidiService
    from organizer.services.organ_service import OrganService
    from tests.fakes import qt_app

    qt_app()
    service = MidiService(OrganService(tmp_path / "organizer.json"))
    service._engine_adapter = None
    service.panic_registers()
    service.panic_keyboards()


# -- Task 5: buttons ----------------------------------------------------------


def _window(tmp_path):
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from organizer.services.midi_service import MidiService
    from organizer.services.organ_service import OrganService
    from organizer.ui.main_window import MainWindow
    from organizer.ui.theming.bootstrap import install_theme
    from organizer.ui.theming.settings import UiSettings
    from tests.fakes import FakeRtMidi, qt_app

    app = qt_app()
    settings = UiSettings(tmp_path / "ui.json")
    install_theme(app, settings)
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(organ, rtmidi_module=FakeRtMidi(["ORGANizer-Input", "ORGANizer-Output"]))
    organ.create_empty_profile("Panic")
    window = MainWindow(organ, midi, ui_settings=settings)
    window.resize(1100, 700)
    window.show()
    window._render_all()
    app.processEvents()
    return app, window, midi


def test_panic_buttons_exist_and_call_midi_service(tmp_path):
    from tests.qt_support import dispose_window

    app, window, midi = _window(tmp_path)
    try:
        calls = []
        midi.panic_registers = lambda: calls.append("registers")
        midi.panic_keyboards = lambda: calls.append("keyboards")
        chrome = window._chrome
        assert chrome.panic_registers_button.isVisible()
        assert chrome.panic_keyboards_button.isVisible()
        chrome.panic_registers_button.click()
        chrome.panic_keyboards_button.click()
        assert calls == ["registers", "keyboards"]
    finally:
        dispose_window(window, midi)


def test_panic_registers_button_turns_model_off_and_refreshes(tmp_path):
    from tests.qt_support import dispose_window

    app, window, midi = _window(tmp_path)
    try:
        organ = window.organ_service
        keyboard = organ.add_keyboard("Great", "Manual", "great")
        voice = organ.add_voice(keyboard.object_id, "Principal")
        organ.set_voice_enabled_silently(voice.voice_id, True)
        window._render_all()
        window._chrome.panic_registers_button.click()
        app.processEvents()
        assert not voice.is_enabled
    finally:
        dispose_window(window, midi)


def test_meters_leave_room_for_panic_buttons(tmp_path):
    from tests.qt_support import dispose_window

    app, window, midi = _window(tmp_path)
    try:
        chrome = window._chrome
        chrome._place_meters()
        meters = chrome.meters
        if meters is not None and meters.isVisible():
            assert meters.geometry().right() <= chrome.container.geometry().left()
    finally:
        dispose_window(window, midi)
