import json
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QCheckBox

from midi.device import MidiDeviceInfo
from organizer.models import MidiControlAssignment, midi_control_id
from organizer.services.midi_service import MidiService
from organizer.services.organ_service import OrganService
from organizer.ui.main_window import MainWindow
from organizer.ui.widgets.generals_matrix import GeneralsMatrix
from tests.fakes import FakeRtMidi


def _qt_app():
    return QApplication.instance() or QApplication([])


def _dispatch_assignment(window, device_id, message, enabled, control_ids):
    return MainWindow._assignment_message_received(
        window, device_id, message, enabled, control_ids
    )


def test_note_assignments_control_voices_generals_and_mirror_source_device(
    tmp_path,
):
    app = _qt_app()
    organ_service = OrganService(tmp_path / "organizer.json")
    keyboard = organ_service.add_keyboard("Great", "Manual", "great")
    organ_service.add_keyboard("Pedal", "Pedal", "pedal")
    voice = organ_service.add_voice(keyboard.object_id, "Principal")
    coupler = next(
        item
        for item in organ_service.state.couplers
        if item.source_id == keyboard.object_id
        and item.destination_id == keyboard.object_id
        and item.octave_shift == 0
    )
    general = organ_service.create_general("Full")
    voice_control = midi_control_id("voice", voice.voice_id)
    coupler_control = midi_control_id("coupler", *coupler.key)
    general_control = midi_control_id("general", general.general_id)
    organ_service.set_midi_assignment(
        voice_control,
        MidiControlAssignment(2, 60, ["controller-a"]),
    )
    organ_service.set_midi_assignment(
        general_control,
        MidiControlAssignment(3, 61, ["controller-b"]),
    )
    organ_service.set_midi_assignment(
        coupler_control,
        MidiControlAssignment(3, 62, ["controller-b"]),
    )
    organ_service.set_device_infos(
        [
            MidiDeviceInfo(
                "controller-a", "Controller A", "Controller A",
                "Controller A", 0, 0,
            ),
            MidiDeviceInfo(
                "controller-b", "Controller B", "Controller B",
                "Controller B", 1, 1,
            ),
        ]
    )
    rtmidi = FakeRtMidi(
        ["Controller A", "Controller B", "ORGANizer"],
        ["Controller A", "Controller B", "ORGANizer"],
    )
    midi_service = MidiService(organ_service, rtmidi_module=rtmidi)
    window = type("MIDIWindowHarness", (), {})()
    window.organ_service = organ_service
    window.midi_service = midi_service
    window._crescendo_state_snapshot = lambda: MainWindow._crescendo_state_snapshot(
        window
    )
    window._sync_crescendo_outputs = lambda _before: None
    window._render_all = lambda: None
    window._perform = lambda operation: _perform_without_dialog(operation)
    midi_service.assignment_message_received.connect(
        lambda *args: _dispatch_assignment(window, *args)
    )

    try:
        midi_service._rescan()
        assert midi_service.is_input_connected("controller-a")
        assert midi_service.is_input_connected("controller-b")
        device_a = midi_service._devices["controller-a"]
        device_b = midi_service._devices["controller-b"]

        device_a.input_endpoint._port.fire([0x91, 60, 100])
        midi_service.poll_messages()
        app.processEvents()
        assert voice.enabled
        assert device_a.output_endpoint._port.sent == [[0x91, 60, 100]]
        assert device_b.output_endpoint._port.sent == []

        device_a.input_endpoint._port.fire([0x91, 60, 100])
        midi_service.poll_messages()
        app.processEvents()
        assert device_a.output_endpoint._port.sent == [[0x91, 60, 100]]

        device_a.input_endpoint._port.fire([0x81, 60, 0])
        midi_service.poll_messages()
        app.processEvents()
        assert not voice.enabled
        assert device_a.output_endpoint._port.sent[-1] == [0x81, 60, 0]

        device_b.input_endpoint._port.fire([0x92, 62, 100])
        midi_service.poll_messages()
        app.processEvents()
        assert coupler.enabled
        assert device_b.output_endpoint._port.sent[-1] == [0x92, 62, 100]

        device_b.input_endpoint._port.fire([0x92, 61, 100])
        midi_service.poll_messages()
        app.processEvents()
        assert organ_service.active_general_id == general.general_id
        assert device_b.output_endpoint._port.sent[-1] == [0x92, 61, 100]
    finally:
        midi_service.shutdown()


def test_control_assignment_scan_listens_to_any_input_and_learns_channel_note(
    tmp_path,
):
    _qt_app()
    organ_service = OrganService(tmp_path / "organizer.json")
    keyboard = organ_service.add_keyboard("Great", "Manual", "great")
    voice = organ_service.add_voice(keyboard.object_id, "Principal")
    organ_service.set_device_infos(
        [
            MidiDeviceInfo("a", "Controller A", "Controller A", None, 0, None),
            MidiDeviceInfo("b", "Controller B", "Controller B", None, 1, None),
        ]
    )
    rtmidi = FakeRtMidi(["Controller A", "Controller B", "ORGANizer"])
    midi_service = MidiService(organ_service, rtmidi_module=rtmidi)
    scan_results = []
    midi_service.assignment_scan_result.connect(
        lambda *result: scan_results.append(result)
    )
    try:
        assert midi_service.scan_for_control_assignment(
            midi_control_id("voice", voice.voice_id)
        )
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            scan_inputs = [
                item for item in rtmidi.inputs
                if item.open and item.callback is not None
            ]
            if len(scan_inputs) >= 2:
                break
            time.sleep(0.005)
        assert len(scan_inputs) >= 2
        scan_inputs[-1].fire([0x92, 67, 110])
        deadline = time.monotonic() + 1
        while not scan_results and time.monotonic() < deadline:
            _qt_app().processEvents()
            time.sleep(0.005)

        assert scan_results
        control_id, info, message = scan_results[0]
        assert control_id == midi_control_id("voice", voice.voice_id)
        assert info.name == "Controller B"
        assert message == [0x92, 67, 110]
    finally:
        midi_service.shutdown()


def test_general_trigger_is_a_stateful_checkbox(tmp_path):
    app = _qt_app()
    organ_service = OrganService(tmp_path / "organizer.json")
    general = organ_service.create_general("Full")
    matrix = GeneralsMatrix()
    triggered = []
    matrix.trigger_requested.connect(
        lambda general_id, enabled: triggered.append((general_id, enabled))
    )
    matrix.render([], [], [], [general], set(), set(), None)

    checkbox = matrix.findChild(QCheckBox)
    assert checkbox is not None
    assert not checkbox.isChecked()
    checkbox.click()
    app.processEvents()
    assert triggered == [(general.general_id, True)]


def test_assignments_persist_and_profiles_without_assignments_still_load(
    tmp_path,
):
    config_path = tmp_path / "organizer.json"
    service = OrganService(config_path)
    keyboard = service.add_keyboard("Great", "Manual", "great")
    voice = service.add_voice(keyboard.object_id, "Principal")
    control_id = midi_control_id("voice", voice.voice_id)
    assignment = MidiControlAssignment(4, 72, ["temporarily-offline-device"])
    profile_id = service.create_profile("House")
    service.set_midi_assignment(control_id, assignment)
    service.save_profile()

    service.load_profile(profile_id)
    restored = service.state.midi_assignments[control_id]
    assert restored.channel == 4
    assert restored.note == 72
    assert restored.device_ids == ["temporarily-offline-device"]

    profile_path = service.profile_store.directory / "House.json"
    profile_data = json.loads(profile_path.read_text(encoding="utf-8"))
    profile_data["state"].pop("midi_assignments")
    profile_path.write_text(json.dumps(profile_data), encoding="utf-8")
    service.load_profile(profile_id)
    assert service.state.midi_assignments == {}


def _perform_without_dialog(operation):
    try:
        operation()
    except (ValueError, OSError, RuntimeError):
        return False
    return True


def _controller_setup(tmp_path, names=("a", "b", "c"), with_output=True):
    """OrganService + MidiService with fake controllers a/b/c connected."""
    app = _qt_app()
    organ_service = OrganService(tmp_path / "organizer.json")
    keyboard = organ_service.add_keyboard("Great", "Manual", "great")
    organ_service.add_keyboard("Pedal", "Pedal", "pedal")
    voice = organ_service.add_voice(keyboard.object_id, "Principal")
    flute = organ_service.add_voice(keyboard.object_id, "Flute")
    coupler = next(
        item
        for item in organ_service.state.couplers
        if item.source_id == keyboard.object_id
        and item.destination_id == keyboard.object_id
        and item.octave_shift == 0
    )
    general = organ_service.create_general("Full")
    port_names = [f"Controller {name.upper()}" for name in names]
    infos = [
        MidiDeviceInfo(
            f"controller-{name}", port_names[index], port_names[index],
            port_names[index] if with_output else None, index,
            index if with_output else None,
        )
        for index, name in enumerate(names)
    ]
    organ_service.set_device_infos(infos)
    rtmidi = FakeRtMidi(
        port_names + ["ORGANizer"],
        (port_names if with_output else []) + ["ORGANizer"],
    )
    midi_service = MidiService(organ_service, rtmidi_module=rtmidi)
    window = type("MIDIWindowHarness", (), {})()
    window.organ_service = organ_service
    window.midi_service = midi_service
    window._crescendo_state_snapshot = lambda: MainWindow._crescendo_state_snapshot(
        window
    )
    window._sync_crescendo_outputs = lambda _before: None
    window._render_all = lambda: None
    window._perform = lambda operation: _perform_without_dialog(operation)
    midi_service.assignment_message_received.connect(
        lambda *args: _dispatch_assignment(window, *args)
    )
    setup = type("Setup", (), {})()
    setup.app = app
    setup.organ = organ_service
    setup.midi = midi_service
    setup.rtmidi = rtmidi
    setup.window = window
    setup.voice = voice
    setup.flute = flute
    setup.coupler = coupler
    setup.general = general
    setup.names = names
    setup.devices = {}

    def connect():
        midi_service._rescan()
        setup.devices = {
            name: midi_service._devices[f"controller-{name}"]
            for name in names
            if f"controller-{name}" in midi_service._devices
        }

    setup.connect = connect
    return setup


def _fire(setup, name, message):
    setup.devices[name].input_endpoint._port.fire(message)
    setup.midi.poll_messages()
    setup.app.processEvents()


def _sent(setup, name):
    return setup.devices[name].output_endpoint._port.sent


def test_controls_do_not_fire_while_learning(tmp_path):
    setup = _controller_setup(tmp_path)
    received = []
    setup.midi.assignment_message_received.connect(
        lambda *args: received.append(args)
    )
    try:
        setup.organ.set_midi_assignment(
            midi_control_id("voice", setup.voice.voice_id),
            MidiControlAssignment(2, 60, ["controller-a"]),
        )
        setup.connect()
        assert setup.midi.scan_for_control_assignment(
            midi_control_id("voice", setup.flute.voice_id)
        )
        _fire(setup, "a", [0x91, 60, 100])
        assert received == []
        assert not setup.voice.enabled
    finally:
        setup.midi.cancel_automatic_scan()
        setup.midi.shutdown()


def test_dialog_close_cancels_scan_and_disconnects(tmp_path):
    from organizer.ui.dialogs.midi_assignment_dialog import (
        MidiAssignmentDialog,
    )

    setup = _controller_setup(tmp_path)
    try:
        setup.connect()
        control_id = midi_control_id("voice", setup.voice.voice_id)
        dialog = MidiAssignmentDialog(
            control_id, "Principal", None, setup.midi
        )
        dialog.scan_button.click()
        assert setup.midi.scanning
        dialog.reject()
        deadline = time.monotonic() + 2
        while setup.midi.scanning and time.monotonic() < deadline:
            setup.app.processEvents()
            time.sleep(0.005)
        assert not setup.midi.scanning
        before = dialog.detected_label.text()
        setup.midi.assignment_scan_result.emit(
            control_id,
            MidiDeviceInfo("x", "X", "X", None, 0, None),
            [0x92, 61, 100],
        )
        assert dialog.detected_label.text() == before
    finally:
        setup.midi.shutdown()
