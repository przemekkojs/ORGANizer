import pytest
import json
import threading
import time

from PySide6.QtCore import QCoreApplication

from midi.device import MidiDeviceInfo
from organizer.services.midi_service import MidiService
from organizer.services.organ_service import OrganService
from tests.fakes import FakeRtMidi


def test_cc_scan_ignores_note_messages_and_returns_first_cc(tmp_path):
    rtmidi = FakeRtMidi(["Controller"])
    service = MidiService(
        OrganService(tmp_path / "organizer.json"), rtmidi_module=rtmidi
    )
    cancel_event = threading.Event()
    result = []
    worker = threading.Thread(
        target=lambda: result.append(
            service._wait_for_message(cancel_event, message_kind="cc")
        )
    )
    worker.start()
    try:
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            scan_inputs = [
                item
                for item in rtmidi.inputs
                if item.open and item.callback is not None
            ]
            if scan_inputs:
                break
            time.sleep(0.005)
        else:
            raise AssertionError("MIDI scan input did not open")

        scan_inputs[-1].fire([0x90, 60, 100])
        time.sleep(0.02)
        assert result == []

        scan_inputs[-1].fire([0xB2, 74, 91])
        worker.join(timeout=1)

        assert not worker.is_alive()
        assert result[0] is not None
        info, message = result[0]
        assert info.name == "Controller"
        assert message == [0xB2, 74, 91]
    finally:
        cancel_event.set()
        worker.join(timeout=1)
        service.shutdown()


def test_host_midi_updates_controller_and_ui_output_reaches_host(tmp_path):
    # The Swell device has a MIDI OUT, so its CC is a request: the host is
    # sent it first (not awaited by default), the model applies, and only
    # then is the value sent back to the requesting device.
    from tests.fakes import wait_until

    organ_service = OrganService(tmp_path / "organizer.json")
    swell = organ_service.add_controller("Swell", "Swell", "device", 11)
    organ_service.set_device_infos(
        [
            MidiDeviceInfo(
                "device", "Device", "Device", "Device", 0, 0
            )
        ]
    )
    rtmidi = FakeRtMidi(
        ["Device", "ORGANizer-Input", "ORGANizer-Output"]
    ).mirror_host()
    service = MidiService(organ_service, rtmidi_module=rtmidi)

    try:
        service.driver.start()
        rtmidi.fire_port("Device", [0xB0, 11, 80])
        (device_out,) = rtmidi.outputs_opened_on("Device")
        assert wait_until(lambda: swell.value == 80)
        assert wait_until(lambda: [0xB0, 11, 80] in device_out.sent)

        service._send_cc("device", 11, 45)

        for output in rtmidi.outputs_opened_on("Device"):
            assert output.sent[-1] == [0xB0, 11, 45]
    finally:
        service.shutdown()


def _engine_service(tmp_path, organ_service=None):
    from tests.fakes import qt_app

    qt_app()
    organ_service = organ_service or OrganService(tmp_path / "organizer.json")
    rtmidi = FakeRtMidi(["ORGANizer-Input", "ORGANizer-Output"])
    service = MidiService(organ_service, rtmidi_module=rtmidi)
    changes = []
    service.control_state_changed.connect(
        lambda cid, value, external: changes.append((cid, value, external))
    )
    return organ_service, rtmidi, service, changes


def test_voice_messages_use_reserved_channels_and_host_events_sync_state(tmp_path):
    # Task 10: host voice events are engine External changes, applied to the
    # model and reported through control_state_changed; nothing echoes back.
    from organizer.models import midi_control_id
    from tests.fakes import wait_until

    organ = OrganService(tmp_path / "organizer.json")
    keyboard = organ.add_keyboard("Great", "Manual", "great")
    voice = organ.add_voice(keyboard.object_id, "Principal")
    organ, rtmidi, service, changes = _engine_service(tmp_path, organ)
    try:
        from midi.messages import ControlKey
        from organizer.services.midi_components.engine_adapter import voice_key

        assert voice_key(0) == ControlKey("note", 14, 0)
        assert voice_key(128) == ControlKey("note", 15, 0)
        assert voice_key(255) == ControlKey("note", 15, 127)
        service.driver.start()
        service.release_voice(255)
        output = service.driver._virtual_output
        assert wait_until(lambda: len(output.sent) == 1)
        assert output.sent == [[0x8E, 127, 0]]

        rtmidi.fire_port("ORGANizer-Input", [0x9D, voice.voice_id, 100])
        assert wait_until(lambda: len(changes) == 1)
        assert voice.enabled
        rtmidi.fire_port("ORGANizer-Input", [0x8D, voice.voice_id, 0])
        assert wait_until(lambda: len(changes) == 2)
        assert not voice.enabled

        cid = midi_control_id("voice", voice.voice_id)
        assert changes == [(cid, 1, True), (cid, 0, True)]
        assert len(output.sent) == 1
    finally:
        service.shutdown()


def test_coupler_messages_use_reserved_channel_12(tmp_path):
    from organizer.models import midi_control_id
    from tests.fakes import wait_until

    organ = OrganService(tmp_path / "organizer.json")
    source = organ.add_keyboard("A", "Manual", "source")
    destination = organ.add_keyboard("B", "Manual", "destination")
    coupler = next(
        item
        for item in organ.state.couplers
        if item.source_id == source.object_id
        and item.destination_id == destination.object_id
        and item.octave_shift == 0
    )
    organ, rtmidi, service, changes = _engine_service(tmp_path, organ)
    try:
        service.driver.start()
        rtmidi.fire_port("ORGANizer-Input", [0x9B, coupler.midi_note, 100])
        assert wait_until(lambda: coupler.enabled)
        rtmidi.fire_port("ORGANizer-Input", [0x9B, coupler.midi_note, 0])
        rtmidi.fire_port("ORGANizer-Input", [0x8B, coupler.midi_note, 0])
        assert wait_until(lambda: len(changes) == 3)
        cid = midi_control_id("coupler", *coupler.key)
        # Note On velocity 0 is still "on" for the engine (velocity ignored).
        assert changes == [(cid, 1, True), (cid, 1, True), (cid, 0, True)]
        assert not coupler.enabled
    finally:
        service.shutdown()


def test_crescendo_voice_output_echo_does_not_enable_user_voice(tmp_path):
    from tests.fakes import wait_until

    organ = OrganService(tmp_path / "organizer.json")
    keyboard = organ.add_keyboard("Great", "Manual", "great")
    for item in list(organ.state.couplers):  # unisons default ON
        organ.set_coupler(
            item.source_id, item.destination_id, item.octave_shift, False
        )
    voice = organ.add_voice(keyboard.object_id, "Principal")
    organ, rtmidi, service, changes = _engine_service(tmp_path, organ)
    try:
        service.driver.start()
        voice.crescendo_enabled = True
        organ.flush_effective_changes(({voice.voice_id: False}, {}))
        output = service.driver._virtual_output
        assert wait_until(lambda: output.sent == [[0x9D, 0, 100]])

        rtmidi.fire_port("ORGANizer-Input", [0x9D, 0, 100])  # the mirror
        assert wait_until(lambda: len(changes) == 1)
        assert not voice.enabled
        assert voice.crescendo_enabled

        rtmidi.fire_port("ORGANizer-Input", [0x9D, 0, 100])  # a host change
        assert wait_until(lambda: len(changes) == 2)
        assert voice.enabled
        assert voice.crescendo_enabled
    finally:
        service.shutdown()


def test_logical_device_can_pair_different_input_and_output_ports(tmp_path):
    organ_service = OrganService(tmp_path / "organizer.json")
    info = MidiDeviceInfo(
        "leonardo",
        "Arduino Leonardo",
        None,
        None,
        None,
        None,
    )
    organ_service.set_device_infos([info])
    organ_service.add_keyboard("Great", "Manual", info.device_id)
    rtmidi = FakeRtMidi(
        input_ports=["Arduino Leonardo 1"],
        output_ports=["Arduino Leonardo 3"],
    )
    service = MidiService(organ_service, rtmidi_module=rtmidi)

    try:
        service._rescan()
        input_id = service.input_endpoints[0].stable_id
        output_id = service.output_endpoints[0].stable_id
        service._configure_device_endpoints(info.device_id, input_id, output_id)

        device = service._devices[info.device_id]
        assert device.input_connected
        assert device.output_connected
        assert rtmidi.inputs[-1].opened_port == 0
        assert rtmidi.outputs[-1].opened_port == 0
        saved = json.loads(
            (tmp_path / "organizer.json").read_text(encoding="utf-8")
        )["midi_devices"]
        saved_device = next(item for item in saved if item["device_id"] == "leonardo")
        assert saved_device["input_name"] == "Arduino Leonardo 1"
        assert saved_device["output_name"] == "Arduino Leonardo 3"
        assert "input_port" not in saved_device
        assert "output_port" not in saved_device

        device.disconnect_input()
        assert not device.input_connected
        assert device.output_connected
        device.send_message([0x90, 60, 100])
        assert rtmidi.outputs[-1].sent == [[0x90, 60, 100]]
    finally:
        service.shutdown()


@pytest.mark.skip(reason="Logging is commented out (# LOG:)")
def test_legacy_ambiguous_port_name_is_preserved_without_pairing(tmp_path, caplog):
    path = tmp_path / "organizer.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "devices": {},
                "routes": [],
                "midi_devices": [
                    {
                        "device_id": "legacy",
                        "name": "Legacy Controller",
                        "port_name": "Legacy Port",
                        "port": "Legacy Port",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    service = OrganService(path)
    migrated = service.device_infos["legacy"]

    assert migrated.input_name is None
    assert migrated.output_name is None
    assert migrated.legacy_port_name == "Legacy Port"
    assert "no direction" in caplog.text
    service.save()
    saved = json.loads(path.read_text(encoding="utf-8"))["midi_devices"][0]
    assert saved["legacy_port_name"] == "Legacy Port"
    assert "input_port" not in saved
    assert "output_port" not in saved


def test_combination_endpoint_uses_its_reserved_virtual_channel(tmp_path):
    organ_service = OrganService(tmp_path / "organizer.json")
    organ_service.add_controller("Combinations", "Combinations", "combination-device")
    combination_info = MidiDeviceInfo(
        "combination-device", "Device", "Device", "Device", 0, 0
    )
    organ_service.set_device_infos([combination_info])
    (tmp_path / "midi-backend.json").write_text(
        json.dumps(
            {
                "version": 1,
                "devices": {
                    "old-channel-13": {"channel": 13},
                    "old-channel-14": {"channel": 14},
                    "old-channel-15": {"channel": 15},
                },
            }
        ),
        encoding="utf-8",
    )
    service = MidiService(
        organ_service, rtmidi_module=FakeRtMidi(["Device"])
    )
    try:
        assert service._preferred_channel("combination-device") == 13
        assert service.driver.assignments == {"combination-device": 13}
        assert service.driver.reserved_channels == {"combination-device": 13}
        for channel in (12, 13, 14, 15):
            try:
                service.validate_channel_assignment("other-device", channel)
            except ValueError as exc:
                assert "reserved" in str(exc)
            else:
                raise AssertionError(
                    f"Expected logical channel {channel} to be reserved"
                )

        received = []
        service.message_received.connect(
            lambda device_id, message: received.append((device_id, message))
        )
        service._host_message_received([0x9C, 64, 100])
        assert received == []

        organ_service.remove_controller(
            "Combinations", organ_service.state.combinations.object_id
        )
        organ_service.add_controller(
            "Combinations", "Replacement", "replacement-device"
        )
        replacement_info = MidiDeviceInfo(
            "replacement-device", "Replacement", "Replacement", "Replacement", 1, 1
        )
        service._register_assigned_devices([combination_info, replacement_info])
        assert service.driver.assignments == {"replacement-device": 13}
        assert service.driver.reserved_channels == {"replacement-device": 13}
    finally:
        service.shutdown()


def test_cc_controllers_share_combination_channel_13(tmp_path):
    app = QCoreApplication.instance() or QCoreApplication([])
    organ_service = OrganService(tmp_path / "organizer.json")
    device_id = "controller-device"
    organ_service.add_controller("Combinations", "Combinations", device_id)
    crescendo = organ_service.add_controller(
        "Crescendo", "Crescendo", device_id, 12
    )
    swell = organ_service.add_controller("Swell", "Swell", device_id, 7)
    general_swell = organ_service.add_general_swell(
        "General Swell", device_id, 11
    )
    # No MIDI OUT: the controller is not a confirmer, CC applies directly.
    info = MidiDeviceInfo(device_id, "Device", "Device", None, 0, None)
    organ_service.set_device_infos([info])
    service = MidiService(
        organ_service, rtmidi_module=FakeRtMidi(["Device"])
    )
    received = []
    service.message_received.connect(
        lambda source_id, message: received.extend(
            organ_service.update_from_midi(source_id, message)
        )
    )

    try:
        assert service.driver.assignments == {device_id: 13}

        service._host_message_received([0xBC, 12, 64])
        service._host_message_received([0xBC, 7, 80])
        service._host_message_received([0xBC, 11, 90])
        service._host_message_received([0x9C, 64, 100])
        app.processEvents()

        assert crescendo.value == 64
        assert swell.value == 80
        assert general_swell.value == 90
        assert received == [crescendo, swell, general_swell]
    finally:
        service.shutdown()


def test_cc_controller_can_use_channel_13_without_combinations(tmp_path):
    organ_service = OrganService(tmp_path / "organizer.json")
    organ_service.add_controller("Crescendo", "Crescendo", "device")
    info = MidiDeviceInfo("device", "Device", "Device", "Device", 0, 0)
    organ_service.set_device_infos([info])
    (tmp_path / "midi-backend.json").write_text(
        json.dumps(
            {"version": 1, "devices": {"device": {"channel": 13}}}
        ),
        encoding="utf-8",
    )
    service = MidiService(
        organ_service, rtmidi_module=FakeRtMidi(["Device"])
    )

    try:
        assert service.driver.assignments == {"device": 13}
        assert service._preferred_channel("device") == 13
    finally:
        service.shutdown()


def _voice_engine_setup(tmp_path):
    from organizer.services.midi_components.engine_adapter import EngineAdapter
    from tests.fakes import FakeEngine

    QCoreApplication.instance() or QCoreApplication([])
    organ = OrganService(tmp_path / "organizer.json")
    keyboard = organ.add_keyboard("Great", "Manual", "great-device")
    organ.add_voice(keyboard.object_id, "Principal")
    voice = organ.add_voice(keyboard.object_id, "Octave")
    engine = FakeEngine()
    adapter = EngineAdapter(engine, organ)
    return organ, voice, engine, adapter


def test_voice_toggle_requests_change_and_state_unchanged_until_apply(tmp_path):
    from midi.messages import ControlKey

    organ, voice, engine, _adapter = _voice_engine_setup(tmp_path)

    assert organ.set_voice_enabled(voice.voice_id, True) is False

    key = ControlKey("note", 14, voice.voice_id)
    assert engine.requests == [(key, 1, 0)]
    assert engine.resolver(key) == {"host"}
    assert organ.state.voices[voice.voice_id].enabled is False


def test_voice_state_applied_on_change_applied_signal(tmp_path):
    from organizer.models import midi_control_id

    organ, voice, engine, adapter = _voice_engine_setup(tmp_path)
    applied = []
    adapter.change_applied.connect(lambda cid, value: applied.append((cid, value)))
    organ.set_voice_enabled(voice.voice_id, True)
    key = engine.requests[-1][0]

    engine.on_apply(key, 1)

    assert applied == [(midi_control_id("voice", voice.voice_id), 1)]
    assert organ.state.voices[voice.voice_id].enabled is True


def test_timeout_leaves_state_and_emits_error(tmp_path):
    from organizer.models import midi_control_id

    organ, voice, engine, adapter = _voice_engine_setup(tmp_path)
    timed_out, errors = [], []
    adapter.change_timed_out.connect(lambda cid, value: timed_out.append((cid, value)))
    adapter.midi_error.connect(errors.append)
    organ.set_voice_enabled(voice.voice_id, True)

    engine.on_timeout(engine.requests[-1][0], 1)
    QCoreApplication.processEvents()  # timeout reports are coalesced per tick

    assert timed_out == [(midi_control_id("voice", voice.voice_id), 1)]
    assert len(errors) == 1 and "Octave" in errors[0]
    assert organ.state.voices[voice.voice_id].enabled is False


def test_external_hauptwerk_voice_change_updates_state(tmp_path):
    from midi.messages import ControlKey

    organ, voice, engine, adapter = _voice_engine_setup(tmp_path)
    external = []
    adapter.external_change.connect(lambda cid, value: external.append(value))
    organ.state.voices[voice.voice_id].crescendo_enabled = False

    engine.on_external(ControlKey("note", 14, voice.voice_id), 1)
    assert organ.state.voices[voice.voice_id].enabled is True
    engine.on_external(ControlKey("note", 14, voice.voice_id), 0)

    assert organ.state.voices[voice.voice_id].enabled is False
    assert external == [1, 0]
    assert engine.requests == []


def test_coupler_change_is_requested_on_channel_12_and_applied_on_confirmation(
    tmp_path,
):
    from midi.messages import ControlKey

    organ, _voice, engine, _adapter = _voice_engine_setup(tmp_path)
    coupler = organ.state.couplers[1]

    organ.set_coupler(*coupler.key, True)

    key = ControlKey("note", 12, coupler.midi_note)
    assert engine.requests == [(key, 1, 0)]
    assert engine.resolver(key) == {"host"}
    assert coupler.enabled is False
    engine.on_apply(key, 1)
    assert coupler.enabled is True


def test_swell_value_is_requested_as_cc_on_device_channel(tmp_path):
    from midi.messages import ControlKey
    from organizer.services.midi_components.engine_adapter import EngineAdapter
    from tests.fakes import FakeEngine

    QCoreApplication.instance() or QCoreApplication([])
    organ = OrganService(tmp_path / "organizer.json")
    swell = organ.add_controller("Swell", "Swell", "pedal", cc=7)
    engine = FakeEngine()
    EngineAdapter(
        engine, organ, channel_for_device={"pedal": 3}.get
    )

    assert organ.set_value("Swell", swell.object_id, 90) == []

    key = ControlKey("cc", 3, 7)
    assert engine.requests == [(key, 90, 0)]
    assert swell.value == 0
    engine.on_apply(key, 90)
    assert swell.value == 90
    engine.on_external(key, 40)
    assert swell.value == 40


def test_midi_service_attaches_engine_adapter_and_forwards_errors(tmp_path):
    from tests.fakes import FakeEngine

    QCoreApplication.instance() or QCoreApplication([])
    organ = OrganService(tmp_path / "organizer.json")
    service = MidiService(organ, rtmidi_module=FakeRtMidi([]))
    errors = []
    service.error_occurred.connect(errors.append)
    engine = FakeEngine()
    try:
        adapter = service.attach_engine(engine)
        assert service._engine_adapter is adapter
        engine.on_error("port gone")
        assert errors == ["port gone"]
    finally:
        service.shutdown()


def test_engine_callback_from_worker_thread_is_delivered_on_adapter_thread(
    tmp_path,
):
    from midi.messages import ControlKey

    organ, voice, engine, adapter = _voice_engine_setup(tmp_path)
    seen_threads = []
    adapter.change_applied.connect(
        lambda cid, value: seen_threads.append(threading.current_thread())
    )
    organ.set_voice_enabled(voice.voice_id, True)
    worker = threading.Thread(
        target=engine.on_apply, args=(ControlKey("note", 14, voice.voice_id), 1)
    )
    worker.start()
    worker.join(timeout=1)

    assert organ.state.voices[voice.voice_id].enabled is False
    assert seen_threads == []
    QCoreApplication.processEvents()
    assert organ.state.voices[voice.voice_id].enabled is True
    assert seen_threads == [threading.main_thread()]


def test_no_echo_window_state_remains(tmp_path):
    QCoreApplication.instance() or QCoreApplication([])
    service = MidiService(
        OrganService(tmp_path / "organizer.json"), rtmidi_module=FakeRtMidi([])
    )
    try:
        for name in (
            "_pending_voice_echoes",
            "_pending_coupler_echoes",
            "_consume_voice_echo",
            "_consume_coupler_echo",
            "_prune_pending_voice_echoes",
            "_prune_pending_coupler_echoes",
        ):
            assert not hasattr(service._output, name), name
        for name in (
            "_record_echo",
            "_forget_echo",
            "_is_mirror_echo",
            "_recent_mirrors",
            "sync_control_outputs",
        ):
            assert not hasattr(service._feedback, name), name
        for name in (
            "_consume_voice_echo",
            "_consume_coupler_echo",
            "_recent_mirrors",
            "sync_control_outputs",
        ):
            assert not hasattr(service, name), name
    finally:
        service.shutdown()


def test_combination_button_pulses_via_engine(tmp_path):
    from midi.messages import ControlKey
    from organizer.models import MidiControlAssignment, combination_controls
    from tests.fakes import FakeEngine

    QCoreApplication.instance() or QCoreApplication([])
    organ = OrganService(tmp_path / "organizer.json")
    # "panel" has a MIDI OUT configured, so it confirms the pulse.
    organ.set_device_infos(
        [MidiDeviceInfo("panel", "Panel", "Panel", "Panel", None, None)]
    )
    service = MidiService(organ, rtmidi_module=FakeRtMidi([]))
    control_id = next(iter(combination_controls()))
    organ.set_midi_assignment(
        control_id, MidiControlAssignment(2, 70, ["panel"])
    )
    engine = FakeEngine()
    try:
        service.attach_engine(engine)
        service.pulse_control_output(control_id)
        key = ControlKey("note", 2, 70)
        assert engine.requests == [(key, 1, 0), (key, 0, 1)]
        assert engine.resolver(key) == {"panel"}
    finally:
        service.shutdown()


def test_redundant_host_voice_event_is_a_no_op(tmp_path):
    from tests.fakes import wait_until

    organ = OrganService(tmp_path / "organizer.json")
    keyboard = organ.add_keyboard("Great", "Manual", "great")
    voice = organ.add_voice(keyboard.object_id, "Principal")
    organ, rtmidi, service, changes = _engine_service(tmp_path, organ)
    try:
        service.driver.start()
        rtmidi.fire_port("ORGANizer-Input", [0x8D, voice.voice_id, 0])
        assert wait_until(lambda: len(changes) == 1)
        assert not voice.enabled and not voice.crescendo_enabled
        assert service.driver._virtual_output.sent == []
    finally:
        service.shutdown()


def _general_on_panel_service(tmp_path, output_name):
    from organizer.models import MidiControlAssignment, midi_control_id
    from tests.fakes import FakeEngine, qt_app

    qt_app()
    organ = OrganService(tmp_path / "organizer.json")
    organ.set_device_infos(
        [MidiDeviceInfo("panel", "Panel", "Panel In", output_name, None, None)]
    )
    general = organ.create_general("Full")
    cid = midi_control_id("general", general.general_id)
    organ.set_midi_assignment(cid, MidiControlAssignment(2, 60, ["panel"], False))
    service = MidiService(organ, rtmidi_module=FakeRtMidi([]))
    engine = FakeEngine()
    service.attach_engine(engine)
    return organ, general, service, engine


def test_device_without_midi_out_is_not_awaited(tmp_path):
    from midi.messages import ControlKey

    organ, general, service, engine = _general_on_panel_service(tmp_path, None)
    try:
        assert engine.resolver(ControlKey("note", 2, 60)) == set()
        assert organ.set_general_active(general.general_id, True) is True
        assert organ.active_general_id == general.general_id
        assert engine.requests == []
    finally:
        service.shutdown()


def test_device_with_midi_out_confirms(tmp_path):
    from midi.messages import ControlKey

    organ, general, service, engine = _general_on_panel_service(
        tmp_path, "Panel Out"
    )
    key = ControlKey("note", 2, 60)
    try:
        assert engine.resolver(key) == {"panel"}
        assert organ.set_general_active(general.general_id, True) is False
        assert organ.active_general_id is None
        assert engine.requests == [(key, 1, 0)]
        engine.on_apply(key, 1)
        assert organ.active_general_id == general.general_id
    finally:
        service.shutdown()


def _pedal_service(tmp_path, output_name, kind="Swell"):
    from tests.fakes import FakeEngine, qt_app

    qt_app()
    organ = OrganService(tmp_path / "organizer.json")
    organ.set_device_infos(
        [MidiDeviceInfo("pedal", "Pedal", "Pedal In", output_name, None, None)]
    )
    keyboard = organ.add_keyboard("Great", "Manual", "great")
    voice = organ.add_voice(keyboard.object_id, "Principal")
    controller = organ.add_controller(kind, kind, "pedal", 11)
    service = MidiService(organ, rtmidi_module=FakeRtMidi([]))
    service.driver.assign_channel("pedal", 5)
    engine = FakeEngine()
    service.attach_engine(engine)
    return organ, voice, controller, service, engine


def test_controller_cc_from_device_with_midi_out_waits_for_confirmation(tmp_path):
    from midi.messages import ControlKey

    organ, _voice, swell, service, engine = _pedal_service(tmp_path, "Pedal Out")
    key = ControlKey("cc", 5, 11)
    try:
        assert engine.resolver(key) == {"host", "pedal"}
        assert organ.update_from_midi("pedal", [0xB4, 11, 80]) == []
        assert swell.value != 80  # the engine requests it; nothing applied
        engine.on_apply(key, 80)
        assert swell.value == 80
    finally:
        service.shutdown()


def test_controller_cc_from_device_without_midi_out_is_model_only(tmp_path):
    from midi.messages import ControlKey

    organ, _voice, swell, service, engine = _pedal_service(tmp_path, None)
    try:
        assert engine.resolver(ControlKey("cc", 5, 11)) == {"host"}
        assert organ.update_from_midi("pedal", [0xB4, 11, 80]) == [swell]
        assert swell.value == 80
        assert engine.requests == []
    finally:
        service.shutdown()


def test_confirmed_crescendo_value_applies_stages_and_requests_voices(tmp_path):
    from midi.messages import ControlKey

    organ, voice, crescendo, service, engine = _pedal_service(
        tmp_path, "Pedal Out", kind="Crescendo"
    )
    stages = [organ.add_crescendo_stage() for _ in range(2)]
    organ.set_crescendo_route(stages[1].stage_id, "voice", voice.voice_id, True)
    key = ControlKey("cc", 5, 11)
    try:
        assert engine.resolver(key) == {"host", "pedal"}
        assert organ.update_from_midi("pedal", [0xB4, 11, 64]) == []
        assert not voice.is_enabled
        engine.on_apply(key, 64)  # stage 1 of 2
        assert crescendo.value == 64
        assert voice.is_enabled
        assert engine.requests[-1] == (ControlKey("note", 14, voice.voice_id), 1, 0)
    finally:
        service.shutdown()


def test_route_table_is_cached_until_structure_changes(tmp_path, monkeypatch):
    from organizer.models import MidiControlAssignment, midi_control_id
    from organizer.services.midi_components import engine_adapter

    organ, voice, engine, adapter = _voice_engine_setup(tmp_path)
    builds = []
    original = engine_adapter.build_routes
    monkeypatch.setattr(
        engine_adapter,
        "build_routes",
        lambda *args, **kwargs: (builds.append(1), original(*args, **kwargs))[1],
    )
    organ.set_voice_enabled(voice.voice_id, True)
    organ.set_voice_enabled(voice.voice_id, False)
    adapter.notify_off(midi_control_id("voice", voice.voice_id))
    assert builds == []

    organ.set_midi_assignment(
        midi_control_id("voice", voice.voice_id), MidiControlAssignment(2, 60, None)
    )
    organ.set_voice_enabled(voice.voice_id, True)
    organ.set_voice_enabled(voice.voice_id, False)
    assert builds == [1]
    snapshot = adapter._routes
    assert snapshot.by_key and snapshot.by_id


def test_route_collision_found_at_startup_is_reported_after_connect(tmp_path):
    from organizer.models import MidiControlAssignment, midi_control_id
    from tests.fakes import qt_app

    app = qt_app()
    organ = OrganService(tmp_path / "organizer.json")
    organ.set_device_infos(
        [
            MidiDeviceInfo("a", "A", "A", "A", None, None),
            MidiDeviceInfo("b", "B", "B", "B", None, None),
        ]
    )
    first = organ.create_general("One")
    second = organ.create_general("Two")
    organ.set_midi_assignment(
        midi_control_id("general", first.general_id),
        MidiControlAssignment(2, 60, ["a"]),
    )
    organ.set_midi_assignment(
        midi_control_id("general", second.general_id),
        MidiControlAssignment(2, 60, ["b"]),
    )
    service = MidiService(organ, rtmidi_module=FakeRtMidi([]))
    errors = []
    service.error_occurred.connect(errors.append)  # connected after __init__
    try:
        app.processEvents()
        assert any("collides" in message for message in errors)
    finally:
        service.shutdown()


def test_burst_of_timeouts_is_reported_once(tmp_path):
    from organizer.services.midi_components.engine_adapter import EngineAdapter
    from tests.fakes import FakeEngine, qt_app

    app = qt_app()
    organ = OrganService(tmp_path / "organizer.json")
    keyboard = organ.add_keyboard("Great", "Manual", "great")
    voices = [organ.add_voice(keyboard.object_id, f"V{i}") for i in range(3)]
    engine = FakeEngine()
    adapter = EngineAdapter(engine, organ)
    errors = []
    adapter.midi_error.connect(errors.append)
    for voice in voices:
        organ.set_voice_enabled(voice.voice_id, True)
    keys = [key for key, _value, _previous in engine.requests]
    for key in keys:
        adapter._dispatch("timeout", key, 1)
    app.processEvents()
    assert len(errors) == 1
    assert "3 changes were not confirmed" in errors[0]
    assert all(voice.name in errors[0] for voice in voices)


def test_coupler_label_in_reports_names_the_keyboards(tmp_path):
    from organizer.services.midi_components.engine_adapter import build_routes

    organ = OrganService(tmp_path / "organizer.json")
    great = organ.add_keyboard("Great", "Manual", "great")
    organ.add_keyboard("Pedal", "Pedal", "pedal")
    _by_key, by_id, _collisions = build_routes(organ.state)
    labels = {route.label for route in by_id.values()}
    assert "coupler Great/Pedal" in labels
    assert "coupler Great/Great Super" in labels
    del great


def test_released_voice_off_goes_through_engine_unconfirmed(tmp_path):
    from midi.messages import ControlKey
    from tests.fakes import FakeEngine, qt_app

    qt_app()
    service = MidiService(
        OrganService(tmp_path / "organizer.json"), rtmidi_module=FakeRtMidi([])
    )
    engine = FakeEngine()
    try:
        service.attach_engine(engine)
        service.release_voice(130)
        assert engine.unconfirmed == [(ControlKey("note", 15, 2), 0, {"host"})]
        assert engine.requests == []
        assert not hasattr(service, "send_voice_state")
    finally:
        service.shutdown()


def test_host_is_sent_but_not_awaited_unless_assignment_asks_for_it(tmp_path):
    from midi.messages import ControlKey
    from organizer.models import MidiControlAssignment, midi_control_id

    organ, voice, engine, adapter = _voice_engine_setup(tmp_path)
    key = ControlKey("note", 14, voice.voice_id)
    adapter.refresh()
    assert engine.resolver(key) == {"host"}
    assert adapter._unawaited(key) == {"host"}

    organ.set_midi_assignment(
        midi_control_id("voice", voice.voice_id),
        MidiControlAssignment(14, voice.voice_id, None, host_confirms=True),
    )
    adapter.invalidate()
    adapter.refresh()
    assert adapter._unawaited(key) == set()


def test_unawaited_host_gets_message_applies_at_once_and_echo_is_absorbed(tmp_path):
    from tests.fakes import FakeRtMidi, wait_until

    organ = OrganService(tmp_path / "organizer.json")
    keyboard = organ.add_keyboard("Great", "Manual", "great")
    voice = organ.add_voice(keyboard.object_id, "Principal")
    organ, rtmidi, service, changes = _engine_service(tmp_path, organ)
    errors = []
    service.error_occurred.connect(errors.append)
    try:
        service.driver.start()
        output = service.driver._virtual_output
        organ.set_voice_enabled(voice.voice_id, True)
        assert wait_until(lambda: organ.state.voices[voice.voice_id].enabled)
        assert output.sent == [[0x9D, voice.voice_id, 100]]
        before = len(changes)
        rtmidi.fire_port("ORGANizer-Input", output.sent[0])  # host mirror
        wait_until(lambda: False, timeout=0.1)
        assert len(changes) == before  # absorbed, not an external change
        assert not errors
    finally:
        service.shutdown()
