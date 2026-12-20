import json
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QCheckBox

from midi.device import MidiDeviceInfo
from organizer.models import (
    MidiControlAssignment,
    coupler_midi_note,
    midi_control_id,
)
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


def test_note_assignments_control_voices_generals_and_feed_back_state(
    tmp_path,
):
    # Task 10: no input mirroring. Voice/coupler state is confirmed by the
    # (simulated) host, then sent to the assigned device on its own note;
    # a General assigned to a device is confirmed by that device's own press.
    app = _qt_app()
    organ_service = OrganService(tmp_path / "organizer.json")
    keyboard = organ_service.add_keyboard("Great", "Manual", "great")
    organ_service.add_keyboard("Pedal", "Pedal", "pedal")
    voice = organ_service.add_voice(keyboard.object_id, "Principal")
    # A cross-keyboard coupler (default OFF, and OFF in a new General); the
    # same-keyboard unisons stay ON in both, so the General changes only it.
    pedal_id = organ_service.state.keyboards[1].object_id
    coupler = next(
        item
        for item in organ_service.state.couplers
        if item.source_id == keyboard.object_id
        and item.destination_id == pedal_id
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
        ["Controller A", "Controller B", "ORGANizer-Input", "ORGANizer-Output"],
        ["Controller A", "Controller B", "ORGANizer-Input", "ORGANizer-Output"],
    ).mirror_host()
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
    window._combination_set_mode = False
    window._combination_actions = {}
    window._apply_combination_control = (
        lambda control_id, enabled: MainWindow._apply_combination_control(
            window, control_id, enabled
        )
    )
    midi_service.assignment_message_received.connect(
        lambda *args: _dispatch_assignment(window, *args)
    )

    def fire(device, message):
        device.input_endpoint._port.fire(message)
        _settle(app)
        midi_service.poll_messages()
        _settle(app)

    try:
        midi_service._rescan()
        assert midi_service.is_input_connected("controller-a")
        assert midi_service.is_input_connected("controller-b")
        device_a = midi_service._devices["controller-a"]
        device_b = midi_service._devices["controller-b"]

        fire(device_a, [0x91, 60, 100])
        assert voice.enabled
        assert device_a.output_endpoint._port.sent == [[0x91, 60, 127]]
        assert device_b.output_endpoint._port.sent == []

        fire(device_a, [0x91, 60, 100])
        assert device_a.output_endpoint._port.sent == [[0x91, 60, 127]]

        fire(device_a, [0x81, 60, 0])
        assert not voice.enabled
        assert device_a.output_endpoint._port.sent[-1] == [0x81, 60, 0]

        fire(device_b, [0x92, 62, 100])
        assert coupler.enabled
        assert device_b.output_endpoint._port.sent[-1] == [0x92, 62, 127]

        fire(device_b, [0x92, 61, 100])
        # The press is a request the pressing device has already confirmed;
        # the General's note goes back to it and its echo is absorbed.
        assert [0x92, 61, 100] in device_b.output_endpoint._port.sent
        assert organ_service.active_general_id == general.general_id
        fire(device_b, [0x92, 61, 100])
        assert organ_service.active_general_id == general.general_id
        # The (empty) General turns the coupler off, which is fed back on the
        # coupler's note.
        assert device_b.output_endpoint._port.sent[-1] == [0x82, 62, 0]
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
    rtmidi = FakeRtMidi(["Controller A", "Controller B", "ORGANizer-Input", "ORGANizer-Output"])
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


def _controller_setup(
    tmp_path, names=("a", "b", "c"), with_output=True, harness=True
):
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
        port_names + ["ORGANizer-Input", "ORGANizer-Output"],
        (port_names if with_output else []) + ["ORGANizer-Input", "ORGANizer-Output"],
    ).mirror_host()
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
    window._combination_set_mode = False
    window._combination_actions = {}
    window._apply_combination_control = (
        lambda control_id, enabled: MainWindow._apply_combination_control(
            window, control_id, enabled
        )
    )
    if harness:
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


def _settle(app, seconds=0.03):
    """Let the engine threads and the simulated host mirror finish."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.002)
    app.processEvents()


def _fire(setup, name, message):
    setup.devices[name].input_endpoint._port.fire(message)
    _settle(setup.app)
    setup.midi.poll_messages()
    _settle(setup.app)


def _sent(setup, name):
    _settle(setup.app, 0.01)  # device sends run on the engine output thread
    device = setup.devices.get(name)
    return [] if device is None else device.output_endpoint._port.sent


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


def _voice_on_device_a(tmp_path, **kwargs):
    setup = _controller_setup(tmp_path, **kwargs)
    setup.control_id = midi_control_id("voice", setup.voice.voice_id)
    setup.organ.set_midi_assignment(
        setup.control_id, MidiControlAssignment(2, 60, ["controller-a"])
    )
    setup.connect()
    setup.received = []
    setup.midi.assignment_message_received.connect(
        lambda *args: setup.received.append(args)
    )
    return setup


def test_repeated_note_on_changes_state_once(tmp_path):
    setup = _voice_on_device_a(tmp_path)
    changes = []
    original = setup.organ.set_voice_enabled

    def counting(voice_id, enabled):
        changed = original(voice_id, enabled)
        changes.append(changed)
        return changed

    setup.organ.set_voice_enabled = counting
    try:
        _fire(setup, "a", [0x91, 60, 100])
        _fire(setup, "a", [0x91, 60, 101])
        assert setup.voice.enabled
        # The first press is a request (applied on confirmation); the repeat
        # equals the state just fed back and is absorbed like its echo.
        assert changes == [False]
        assert _sent(setup, "a") == [[0x91, 60, 127]]
    finally:
        setup.midi.shutdown()


def test_note_on_velocity_zero_is_note_off(tmp_path):
    setup = _voice_on_device_a(tmp_path)
    try:
        _fire(setup, "a", [0x91, 60, 100])
        assert setup.voice.enabled
        _fire(setup, "a", [0x91, 60, 0])
        assert not setup.voice.enabled
        assert _sent(setup, "a")[-1] == [0x81, 60, 0]
        _fire(setup, "a", [0x91, 60, 0])
        assert not setup.voice.enabled
    finally:
        setup.midi.shutdown()


def test_non_note_messages_are_ignored(tmp_path):
    setup = _voice_on_device_a(tmp_path)
    try:
        for message in (
            [0xB1, 60, 127], [0xC1, 5], [0xE1, 0, 64], [0xA1, 60, 90],
            [0x91, 60], [0x91, 61, 100], [0x90, 60, 100],
        ):
            _fire(setup, "a", message)
        assert not setup.voice.enabled
        assert setup.received == []
        assert _sent(setup, "a") == []
    finally:
        setup.midi.shutdown()


def test_fast_on_off_on_is_not_swallowed(tmp_path):
    setup = _voice_on_device_a(tmp_path)
    try:
        _fire(setup, "a", [0x91, 60, 100])
        _fire(setup, "a", [0x81, 60, 0])
        _fire(setup, "a", [0x91, 60, 100])
        assert setup.voice.enabled
        assert len(setup.received) == 3
        assert len(_sent(setup, "a")) == 3
    finally:
        setup.midi.shutdown()


def test_unconnected_output_still_applies_state(tmp_path):
    # Task 10: feedback to a device without an output is skipped silently
    # (there is no input mirroring that could fail any more).
    setup = _voice_on_device_a(tmp_path, with_output=False)
    errors = []
    setup.midi.error_occurred.connect(errors.append)
    try:
        _fire(setup, "a", [0x91, 60, 100])
        assert setup.voice.enabled
        assert errors == []
    finally:
        setup.midi.shutdown()


def test_coupler_assigned_for_any_device_is_controlled_by_a_third_device(
    tmp_path,
):
    from organizer.ui.dialogs.midi_assignment_dialog import (
        MidiAssignmentDialog,
    )

    setup = _controller_setup(tmp_path)
    try:
        control_id = midi_control_id("coupler", *setup.coupler.key)
        dialog = MidiAssignmentDialog(control_id, "Coupler", None, setup.midi)
        dialog._assignment_scan_result(
            control_id,
            MidiDeviceInfo(
                "controller-a", "Controller A", "Controller A",
                "Controller A", 0, 0,
            ),
            [0x93, 62, 100],
        )
        assignment = dialog.assignment()
        assert (assignment.channel, assignment.note) == (4, 62)
        assert assignment.device_ids is None
        setup.organ.set_midi_assignment(control_id, assignment)
        setup.connect()

        _fire(setup, "c", [0x93, 62, 100])

        assert setup.coupler.enabled
        # "Any device" assignments get no feedback (and no mirror).
        assert _sent(setup, "c") == []
        assert _sent(setup, "a") == []
        assert _sent(setup, "b") == []
    finally:
        setup.midi.shutdown()


def test_two_devices_control_different_components_independently(tmp_path):
    setup = _controller_setup(tmp_path)
    try:
        general_id = midi_control_id("general", setup.general.general_id)
        setup.organ.set_midi_assignment(
            midi_control_id("voice", setup.voice.voice_id),
            MidiControlAssignment(2, 60, ["controller-a"]),
        )
        setup.organ.set_midi_assignment(
            general_id, MidiControlAssignment(3, 61, ["controller-b"])
        )
        setup.organ.set_midi_assignment(
            midi_control_id("coupler", *setup.coupler.key),
            MidiControlAssignment(4, 62, ["controller-c"]),
        )
        setup.connect()

        _fire(setup, "b", [0x91, 60, 100])
        _fire(setup, "a", [0x92, 61, 100])
        assert not setup.voice.enabled
        assert setup.organ.active_general_id is None

        _fire(setup, "a", [0x91, 60, 100])
        _fire(setup, "b", [0x92, 61, 100])
        _fire(setup, "b", [0x92, 61, 100])  # the device mirrors the request
        _fire(setup, "c", [0x93, 62, 100])

        assert setup.voice.enabled
        assert setup.organ.active_general_id == setup.general.general_id
        assert setup.coupler.enabled
        # Voice/coupler: state feedback on the device's own note. General:
        # the press is answered with the General's note.
        # The empty General active from "b" overrides the voice to off; the
        # coupler pressed under the General is model-only (effective state
        # unchanged), so "c" gets nothing.
        assert _sent(setup, "a") == [[0x91, 60, 127], [0x81, 60, 0]]
        assert _sent(setup, "b") == [[0x92, 61, 100]]
        assert _sent(setup, "c") == []
    finally:
        setup.midi.shutdown()


def test_general_checkbox_follows_active_state_from_any_source(tmp_path):
    _qt_app()
    organ_service = OrganService(tmp_path / "organizer.json")
    general = organ_service.create_general("Full")

    def checkbox_state():
        matrix = GeneralsMatrix()
        matrix.render(
            [], [], [], [general], set(), set(), organ_service.active_general_id
        )
        return matrix.findChild(QCheckBox).isChecked()

    assert not checkbox_state()
    organ_service.set_midi_control_state(
        midi_control_id("general", general.general_id), True
    )
    assert checkbox_state()
    organ_service.set_midi_control_state(
        midi_control_id("general", general.general_id), False
    )
    assert not checkbox_state()


def test_midi_updates_checkbox_while_tab_is_hidden(tmp_path):
    setup = _controller_setup(tmp_path, harness=False)
    setup.midi.start = lambda: None
    try:
        control_id = midi_control_id("voice", setup.voice.voice_id)
        setup.organ.set_midi_assignment(
            control_id, MidiControlAssignment(2, 60, ["controller-a"])
        )
        setup.connect()
        window = MainWindow(setup.organ, setup.midi)
        window._message_timer.stop()
        window.tab_widget.setCurrentWidget(window.console_page)
        assert not window._voice_toggles[setup.voice.voice_id][0].isChecked()

        _fire(setup, "a", [0x91, 60, 100])

        assert window._voice_toggles[setup.voice.voice_id][0].isChecked()
        assert _sent(setup, "a") == [[0x91, 60, 127]]
        window.close()
    finally:
        setup.midi.shutdown()


def test_assignment_survives_device_disconnect_and_reconnect(tmp_path):
    setup = _controller_setup(tmp_path)
    try:
        control_id = midi_control_id("voice", setup.voice.voice_id)
        profile_id = setup.organ.create_profile("House")
        setup.organ.set_midi_assignment(
            control_id, MidiControlAssignment(2, 60, ["controller-a"])
        )
        setup.organ.save_profile()
        setup.connect()
        ports = list(setup.rtmidi.input_ports)

        setup.rtmidi.input_ports = [p for p in ports if p != "Controller A"]
        setup.rtmidi.output_ports = [
            p for p in setup.rtmidi.output_ports if p != "Controller A"
        ]
        setup.midi._rescan()
        assert not setup.midi.is_input_connected("controller-a")
        assert setup.organ.state.midi_assignments[control_id].device_ids == [
            "controller-a"
        ]
        setup.organ.load_profile(profile_id)
        assert setup.organ.state.midi_assignments[control_id].device_ids == [
            "controller-a"
        ]

        setup.rtmidi.input_ports = ports
        setup.rtmidi.output_ports = ports + ["ORGANizer-Input", "ORGANizer-Output"]
        setup.connect()
        _fire(setup, "a", [0x91, 60, 100])
        assert setup.organ.state.voices[setup.voice.voice_id].enabled
    finally:
        setup.midi.shutdown()


def _voice_cid(setup):
    return midi_control_id("voice", setup.voice.voice_id)


def test_state_change_is_sent_to_authorized_device_only(tmp_path):
    setup = _voice_on_device_a(tmp_path)
    try:
        setup.organ.set_voice_enabled(setup.voice.voice_id, True)
        _settle(setup.app)
        assert setup.voice.enabled
        assert _sent(setup, "a") == [[0x91, 60, 127]]
        setup.organ.set_voice_enabled(setup.voice.voice_id, True)
        _settle(setup.app)
        assert _sent(setup, "a") == [[0x91, 60, 127]]
        setup.organ.set_voice_enabled(setup.voice.voice_id, False)
        _settle(setup.app)
        assert _sent(setup, "a") == [[0x91, 60, 127], [0x81, 60, 0]]
        assert _sent(setup, "b") == [] and _sent(setup, "c") == []
    finally:
        setup.midi.shutdown()


def test_any_device_assignment_sends_nothing(tmp_path):
    setup = _controller_setup(tmp_path)
    try:
        cid = _voice_cid(setup)
        setup.organ.set_midi_assignment(cid, MidiControlAssignment(2, 60, None))
        setup.connect()
        setup.organ.set_voice_enabled(setup.voice.voice_id, True)
        _settle(setup.app)
        assert setup.voice.enabled
        assert all(_sent(setup, name) == [] for name in "abc")
    finally:
        setup.midi.shutdown()


def test_unassigned_control_change_sends_nothing(tmp_path):
    setup = _voice_on_device_a(tmp_path)
    try:
        setup.organ.set_voice_enabled(setup.flute.voice_id, True)
        _settle(setup.app)
        assert setup.flute.enabled
        assert all(_sent(setup, name) == [] for name in "abc")
    finally:
        setup.midi.shutdown()


def test_missing_output_is_silent(tmp_path):
    setup = _voice_on_device_a(tmp_path, with_output=False)
    errors = []
    setup.midi.error_occurred.connect(errors.append)
    try:
        setup.organ.set_voice_enabled(setup.voice.voice_id, True)
        _settle(setup.app)
        assert setup.voice.enabled
        assert setup.midi.pulse_control_output(setup.control_id) is False
        assert errors == []
    finally:
        setup.midi.shutdown()


def test_pulse_sends_note_on_then_note_off(tmp_path):
    # Task 10: pulses are engine requests; only combination buttons (routed
    # to their devices) pulse. A voice is not a pulse control.
    setup = _controller_setup(tmp_path)
    try:
        cid = midi_control_id("combination", "trigger")
        setup.organ.set_midi_assignment(
            cid, MidiControlAssignment(2, 72, ["controller-a"])
        )
        setup.connect()
        assert setup.midi.pulse_control_output(cid)
        assert _sent(setup, "a") == [[0x91, 72, 100], [0x81, 72, 0]]
        assert _sent(setup, "b") == []
    finally:
        setup.midi.shutdown()


def _window_setup(tmp_path, assignments, **kwargs):
    """Real MainWindow with controllers a/b/c; assignments: {cid_fn: (ch, note, devs)}."""
    setup = _controller_setup(tmp_path, harness=False, **kwargs)
    setup.midi.start = lambda: None
    for control_id, assignment in assignments(setup).items():
        setup.organ.set_midi_assignment(control_id, assignment)
    setup.connect()
    setup.window = MainWindow(setup.organ, setup.midi)
    setup.window._message_timer.stop()
    setup.received = []
    setup.midi.assignment_message_received.connect(
        lambda *args: setup.received.append(args)
    )
    return setup


def _voice_a(setup):
    return {
        midi_control_id("voice", setup.voice.voice_id): MidiControlAssignment(
            2, 60, ["controller-a"]
        )
    }


def test_ticking_voice_checkbox_sends_note_on_to_assigned_device(tmp_path):
    setup = _window_setup(tmp_path, _voice_a)
    try:
        window = setup.window
        window._voice_toggles[setup.voice.voice_id][0].click()
        _settle(setup.app)
        assert _sent(setup, "a") == [[0x91, 60, 127]]
        window._voice_toggles[setup.voice.voice_id][0].click()
        _settle(setup.app)
        assert _sent(setup, "a") == [[0x91, 60, 127], [0x81, 60, 0]]
        window.close()
    finally:
        setup.midi.shutdown()


def test_combination_recall_sends_one_note_per_assigned_voice(tmp_path):
    def assignments(setup):
        return {
            midi_control_id("voice", setup.voice.voice_id): MidiControlAssignment(
                2, 60, ["controller-a"]
            ),
            midi_control_id("voice", setup.flute.voice_id): MidiControlAssignment(
                2, 61, ["controller-a"]
            ),
        }

    setup = _window_setup(tmp_path, assignments)
    try:
        window = setup.window
        keyboard = setup.organ.state.keyboards[0]
        third = setup.organ.add_voice(keyboard.object_id, "Mixture")
        window._render_all()
        voices = [setup.voice, setup.flute, third]
        for voice in voices:
            setup.organ.set_voice_enabled(voice.voice_id, True)
        _settle(setup.app)
        setup.organ.save_combination(1)
        for voice in voices:
            setup.organ.set_voice_enabled(voice.voice_id, False)
        _settle(setup.app)
        for name in "abc":
            if name in setup.devices:
                _sent(setup, name).clear()

        window._trigger_combination(1)
        _settle(setup.app)

        assert all(voice.enabled for voice in voices)
        assert sorted(_sent(setup, "a")) == [[0x91, 60, 127], [0x91, 61, 127]]
        window.close()
    finally:
        setup.midi.shutdown()


def test_device_originated_change_is_sent_once_to_origin(tmp_path):
    setup = _window_setup(tmp_path, _voice_a)
    try:
        window = setup.window
        _fire(setup, "a", [0x91, 60, 100])
        window._poll_midi()
        _settle(setup.app)
        assert setup.voice.enabled
        assert _sent(setup, "a") == [[0x91, 60, 127]]
        window.close()
    finally:
        setup.midi.shutdown()


def test_startup_does_not_send_existing_state(tmp_path):
    setup = _controller_setup(tmp_path, harness=False)
    setup.midi.start = lambda: None
    try:
        setup.organ.set_midi_assignment(
            midi_control_id("voice", setup.voice.voice_id),
            MidiControlAssignment(2, 60, ["controller-a"]),
        )
        setup.voice.enabled = True
        setup.connect()
        window = MainWindow(setup.organ, setup.midi)
        window._message_timer.stop()
        window._poll_midi()
        assert _sent(setup, "a") == []
        window.close()
    finally:
        setup.midi.shutdown()


def _combo(*parts):
    return midi_control_id("combination", *parts)


def test_every_combination_control_is_assignable_from_the_panel(tmp_path):
    from PySide6.QtCore import Qt

    from organizer.models import combination_controls

    setup = _window_setup(tmp_path, lambda _setup: {})
    try:
        widgets = setup.window._combination_widgets
        assert set(widgets) == set(combination_controls())
        assert len(widgets) == 36
        for widget in widgets.values():
            assert (
                widget.contextMenuPolicy()
                == Qt.ContextMenuPolicy.CustomContextMenu
            )
        setup.window.close()
    finally:
        setup.midi.shutdown()


def test_note_on_presses_trigger_digit_and_note_off_does_nothing(tmp_path):
    setup = _window_setup(
        tmp_path,
        lambda _s: {
            _combo("trigger-digit", 3): MidiControlAssignment(
                2, 63, ["controller-a"]
            )
        },
    )
    try:
        window = setup.window
        _fire(setup, "a", [0x91, 63, 100])
        assert setup.organ.state.selected_combination % 10 == 3
        assert window._active_combination == setup.organ.state.selected_combination

        setup.organ.set_selected_combination(0)
        window._active_combination = None
        _fire(setup, "a", [0x81, 63, 0])
        _fire(setup, "a", [0x91, 63, 0])
        assert setup.organ.state.selected_combination == 0
        assert window._active_combination is None
        # The press is pulsed back through the engine (On, then Off).
        assert _sent(setup, "a") == [[0x91, 63, 100], [0x81, 63, 0]]
        window.close()
    finally:
        setup.midi.shutdown()


def test_note_on_digit_selects_and_set_mode_saves_slot(tmp_path):
    setup = _window_setup(
        tmp_path,
        lambda _s: {
            _combo("set"): MidiControlAssignment(2, 70, ["controller-a"]),
            _combo("digit", 5): MidiControlAssignment(2, 71, ["controller-a"]),
        },
    )
    try:
        window = setup.window
        _fire(setup, "a", [0x91, 70, 100])
        assert window.combination_set_checkbox.isChecked()
        _fire(setup, "a", [0x91, 71, 100])
        assert 5 in setup.organ.state.combination_presets
        assert not window.combination_set_checkbox.isChecked()

        pass
        _fire(setup, "a", [0x91, 70, 100])
        assert window.combination_set_checkbox.isChecked()
        _fire(setup, "a", [0x81, 70, 0])
        assert not window.combination_set_checkbox.isChecked()
        window.close()
    finally:
        setup.midi.shutdown()


def test_mouse_click_on_combination_button_pulses_the_device(tmp_path):
    setup = _window_setup(
        tmp_path,
        lambda _s: {
            _combo("trigger"): MidiControlAssignment(2, 72, ["controller-a"]),
            _combo("reset"): MidiControlAssignment(2, 73, None),
        },
    )
    try:
        window = setup.window
        window._combination_widgets[_combo("trigger")].click()
        assert _sent(setup, "a") == [[0x91, 72, 100], [0x81, 72, 0]]
        window._combination_widgets[_combo("reset")].click()
        assert _sent(setup, "a") == [[0x91, 72, 100], [0x81, 72, 0]]
        window.close()
    finally:
        setup.midi.shutdown()


def test_set_checkbox_change_is_sent_to_device(tmp_path):
    setup = _window_setup(
        tmp_path,
        lambda _s: {
            _combo("set"): MidiControlAssignment(2, 70, ["controller-a"])
        },
    )
    try:
        window = setup.window
        window.combination_set_checkbox.click()
        assert _sent(setup, "a") == [[0x91, 70, 100]]
        window.combination_set_checkbox.click()
        assert _sent(setup, "a") == [[0x91, 70, 100], [0x81, 70, 0]]
        window.close()
    finally:
        setup.midi.shutdown()


def test_combination_control_works_while_other_tab_is_visible(tmp_path):
    setup = _window_setup(
        tmp_path,
        lambda _s: {
            _combo("reset"): MidiControlAssignment(2, 73, ["controller-a"])
        },
    )
    try:
        window = setup.window
        setup.organ.set_voice_enabled(setup.voice.voice_id, True)
        window.tab_widget.setCurrentWidget(window.console_page)
        _fire(setup, "a", [0x91, 73, 100])
        assert not setup.voice.enabled
        window.close()
    finally:
        setup.midi.shutdown()


def test_other_controls_changed_by_a_device_message_still_reach_that_device(
    tmp_path,
):
    holder = {}

    def assignments(setup):
        holder["second"] = setup.organ.create_general("Two")
        return {
            midi_control_id("general", setup.general.general_id): (
                MidiControlAssignment(2, 60, ["controller-a"])
            ),
            midi_control_id("general", holder["second"].general_id): (
                MidiControlAssignment(2, 61, ["controller-a"])
            ),
        }

    setup = _window_setup(tmp_path, assignments)
    try:
        window = setup.window
        setup.organ.set_general_active(setup.general.general_id, True)
        assert _sent(setup, "a") == [[0x91, 60, 100]]
        _fire(setup, "a", [0x91, 60, 100])  # the device confirms it
        assert setup.organ.active_general_id == setup.general.general_id

        _fire(setup, "a", [0x91, 61, 100])
        _fire(setup, "a", [0x91, 61, 100])  # the device mirrors the request

        # Generals are exclusive: the device's press of the second General
        # switches the first off and sends its Note Off, exactly once.
        assert setup.organ.active_general_id == holder["second"].general_id
        assert _sent(setup, "a") == [
            [0x91, 60, 100], [0x91, 61, 100], [0x81, 60, 0]
        ]
        _fire(setup, "a", [0x81, 60, 0])  # the device echoes the Off
        assert setup.organ.active_general_id == holder["second"].general_id
        assert _sent(setup, "a") == [
            [0x91, 60, 100], [0x91, 61, 100], [0x81, 60, 0]
        ]
        window.close()
    finally:
        setup.midi.shutdown()


def test_profile_load_does_not_send_notes_for_changed_states(tmp_path):
    setup = _window_setup(tmp_path, _voice_a)
    try:
        window = setup.window
        voice_id = setup.voice.voice_id
        setup.organ.set_voice_enabled(voice_id, True)
        _settle(setup.app)
        profile_id = setup.organ.create_profile("House")
        setup.organ.save_profile()
        setup.organ.set_voice_enabled(voice_id, False)
        _settle(setup.app)
        _sent(setup, "a").clear()

        setup.organ.load_profile(profile_id)
        assert setup.organ.state.voices[voice_id].enabled
        window._poll_midi()
        _settle(setup.app)

        assert _sent(setup, "a") == []
        window.close()
    finally:
        setup.midi.shutdown()


IN_ID = "rtmidi:input:Arduino Leonardo 1"
OUT_ID = "rtmidi:output:Arduino Leonardo 3"


def _paired_setup(tmp_path, device_ids=(IN_ID,), keyboard_device="great"):
    """Voice assigned to the scan-recorded input-only device; the profile
    'leonardo' pairs input 'Arduino Leonardo 1' with output '... 3'."""
    app = _qt_app()
    organ_service = OrganService(tmp_path / "organizer.json")
    keyboard = organ_service.add_keyboard("Great", "Manual", keyboard_device)
    organ_service.add_keyboard("Pedal", "Pedal", "pedal")
    for item in list(organ_service.state.couplers):  # unisons default ON
        organ_service.set_coupler(
            item.source_id, item.destination_id, item.octave_shift, False
        )
    voice = organ_service.add_voice(keyboard.object_id, "Principal")
    control_id = midi_control_id("voice", voice.voice_id)
    organ_service.set_device_infos(
        [
            MidiDeviceInfo(
                "leonardo", "Leonardo", "Arduino Leonardo 1",
                "Arduino Leonardo 3", 0, 0,
                input_id=IN_ID, output_id=OUT_ID,
            )
        ]
    )
    organ_service.set_midi_assignment(
        control_id,
        MidiControlAssignment(
            2, 60, list(device_ids) if device_ids is not None else None
        ),
    )
    rtmidi = FakeRtMidi(
        ["Arduino Leonardo 1", "Other 2", "ORGANizer-Input", "ORGANizer-Output"],
        ["Arduino Leonardo 3", "Other 2", "ORGANizer-Input", "ORGANizer-Output"],
    ).mirror_host()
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
    window._combination_set_mode = False
    window._combination_actions = {}
    window._apply_combination_control = (
        lambda cid, enabled: MainWindow._apply_combination_control(
            window, cid, enabled
        )
    )
    midi_service.assignment_message_received.connect(
        lambda *args: _dispatch_assignment(window, *args)
    )
    setup = type("PairedSetup", (), {})()
    setup.app = app
    setup.organ = organ_service
    setup.midi = midi_service
    setup.rtmidi = rtmidi
    setup.voice = voice
    setup.control_id = control_id
    setup.received = []
    midi_service.assignment_message_received.connect(
        lambda *args: setup.received.append(args)
    )
    setup.connect = midi_service._rescan
    return setup


def _out_sent(setup, port_name):
    _settle(setup.app, 0.01)  # device sends run on the engine output thread
    index = setup.rtmidi.output_ports.index(port_name)
    for out in setup.rtmidi.outputs:
        if out.open and out.opened_port == index:
            return out.sent
    return []


def _fire_in(setup, port_name, message):
    index = setup.rtmidi.input_ports.index(port_name)
    port = next(
        item for item in setup.rtmidi.inputs
        if item.open and item.opened_port == index and item.callback
    )
    port.fire(message)
    _settle(setup.app)
    setup.midi.poll_messages()
    _settle(setup.app)


def test_owning_profile_resolution(tmp_path):
    setup = _paired_setup(tmp_path)
    try:
        setup.connect()
        resolve = setup.midi._owning_profile_id
        assert resolve(IN_ID) == "leonardo"
        assert resolve("leonardo") == "leonardo"
        assert resolve("rtmidi:input:Other 2") == "rtmidi:input:Other 2"
        assert resolve("unknown-device") == "unknown-device"
        setup.midi._infos["aardvark"] = MidiDeviceInfo(
            "aardvark", "Aardvark", "Arduino Leonardo 1", "Other 2", 0, 1,
            input_id=IN_ID, output_id="rtmidi:output:Other 2",
        )
        assert resolve(IN_ID) == "aardvark"
    finally:
        setup.midi.shutdown()


def test_assignment_on_input_port_is_dispatched_via_owning_profile(tmp_path):
    setup = _paired_setup(tmp_path)
    try:
        setup.connect()
        _fire_in(setup, "Arduino Leonardo 1", [0x91, 60, 100])
        assert setup.voice.enabled
        assert [item[0] for item in setup.received] == ["leonardo"]
    finally:
        setup.midi.shutdown()


def test_input_only_device_and_its_profile_are_not_both_registered(tmp_path):
    for name, device_ids in (("explicit", (IN_ID,)), ("any", None)):
        (tmp_path / name).mkdir()
        setup = _paired_setup(tmp_path / name, device_ids)
        try:
            setup.connect()
            registered = {d.device_id for d in setup.midi.driver.devices}
            assert "leonardo" in registered
            assert IN_ID not in registered
        finally:
            setup.midi.shutdown()


def test_deleted_profile_falls_back_to_input_only(tmp_path):
    setup = _paired_setup(tmp_path)
    try:
        setup.connect()
        del setup.midi._infos["leonardo"]
        assert setup.midi._owning_profile_id(IN_ID) == IN_ID
        setup.midi.poll_messages()
    finally:
        setup.midi.shutdown()


def test_feedback_goes_to_paired_output_port(tmp_path):
    setup = _paired_setup(tmp_path)
    try:
        setup.connect()
        setup.organ.set_voice_enabled(setup.voice.voice_id, True)
        _settle(setup.app)
        assert _out_sent(setup, "Arduino Leonardo 3") == [[0x91, 60, 127]]
        assert _out_sent(setup, "Other 2") == []
    finally:
        setup.midi.shutdown()


def test_pulse_goes_to_paired_output_port(tmp_path):
    setup = _paired_setup(tmp_path)
    try:
        cid = midi_control_id("combination", "trigger")
        setup.organ.set_midi_assignment(
            cid, MidiControlAssignment(2, 72, [IN_ID])
        )
        setup.connect()
        assert setup.midi.pulse_control_output(cid)
        assert _out_sent(setup, "Arduino Leonardo 3") == [
            [0x91, 72, 100], [0x81, 72, 0]
        ]
    finally:
        setup.midi.shutdown()


def test_unpaired_input_feedback_is_silent(tmp_path):
    setup = _paired_setup(tmp_path, device_ids=("rtmidi:input:Other 2",))
    errors = []
    try:
        setup.connect()
        setup.midi.error_occurred.connect(errors.append)
        setup.organ.set_voice_enabled(setup.voice.voice_id, True)
        _settle(setup.app)
        assert setup.voice.enabled
        assert errors == []
        assert _out_sent(setup, "Other 2") == []
        assert _out_sent(setup, "Arduino Leonardo 3") == []
    finally:
        setup.midi.shutdown()


def test_unplugged_paired_output_is_silent(tmp_path):
    setup = _paired_setup(tmp_path)
    errors = []
    try:
        setup.connect()
        setup.rtmidi.output_ports = ["Other 2", "ORGANizer-Input", "ORGANizer-Output"]
        setup.connect()
        setup.midi.error_occurred.connect(errors.append)
        setup.organ.set_voice_enabled(setup.voice.voice_id, True)
        _settle(setup.app)
        assert errors == []
    finally:
        setup.midi.shutdown()


def _scan_result_for(setup, port_name, message):
    results = []
    setup.midi.assignment_scan_result.connect(lambda *r: results.append(r))
    assert setup.midi.scan_for_control_assignment(setup.control_id)
    index = setup.rtmidi.input_ports.index(port_name)
    deadline = time.monotonic() + 2
    port = None
    while time.monotonic() < deadline and port is None:
        port = next(
            (
                item for item in setup.rtmidi.inputs
                if item.open and item.opened_port == index and item.callback
            ),
            None,
        )
        time.sleep(0.005)
    assert port is not None
    port.fire(message)
    deadline = time.monotonic() + 2
    while not results and time.monotonic() < deadline:
        setup.app.processEvents()
        time.sleep(0.005)
    return results


def test_scan_result_reports_the_owning_profile(tmp_path):
    setup = _paired_setup(tmp_path, device_ids=("rtmidi:input:Other 2",))
    try:
        results = _scan_result_for(setup, "Arduino Leonardo 1", [0x92, 67, 110])
        assert results
        _control_id, info, message = results[0]
        assert info.device_id == "leonardo"
        assert info.name == "Leonardo"
        assert message == [0x92, 67, 110]
    finally:
        setup.midi.cancel_automatic_scan()
        setup.midi.shutdown()


def test_scan_of_unpaired_input_reports_input_device(tmp_path):
    setup = _paired_setup(tmp_path)
    try:
        results = _scan_result_for(setup, "Other 2", [0x92, 67, 110])
        assert results
        assert results[0][1].device_id == "rtmidi:input:Other 2"
    finally:
        setup.midi.cancel_automatic_scan()
        setup.midi.shutdown()


def test_input_shared_with_a_keyboard_is_opened_once_and_still_gets_feedback(
    tmp_path,
):
    setup = _paired_setup(tmp_path, keyboard_device=IN_ID)
    try:
        setup.connect()
        registered = {d.device_id for d in setup.midi.driver.devices}
        assert IN_ID in registered
        assert "leonardo" not in registered
        opened = [
            item for item in setup.rtmidi.inputs
            if item.open and item.opened_port == 0
        ]
        assert len(opened) == 1

        _fire_in(setup, "Arduino Leonardo 1", [0x91, 60, 100])
        assert setup.voice.enabled
        assert _out_sent(setup, "Arduino Leonardo 3") == [[0x91, 60, 127]]

        setup.organ.set_voice_enabled(setup.voice.voice_id, False)
        _settle(setup.app)
        assert _out_sent(setup, "Arduino Leonardo 3")[-1] == [0x81, 60, 0]
    finally:
        setup.midi.shutdown()


def test_assignment_roundtrip_with_host_confirms(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    keyboard = service.add_keyboard("Great", "Manual", "great")
    first = service.add_voice(keyboard.object_id, "Principal")
    second = service.add_voice(keyboard.object_id, "Flute")
    profile_id = service.create_profile("House")
    yes = midi_control_id("voice", first.voice_id)
    no = midi_control_id("voice", second.voice_id)
    service.set_midi_assignment(yes, MidiControlAssignment(4, 72, None, True))
    service.set_midi_assignment(no, MidiControlAssignment(4, 73, None, False))
    assert MidiControlAssignment(1, 2).host_confirms is False
    assert MidiControlAssignment(4, 72, None, True).to_dict()["host_confirms"] is True
    service.save_profile()

    service.load_profile(profile_id)
    assert service.state.midi_assignments[yes].host_confirms is True
    assert service.state.midi_assignments[no].host_confirms is False


def test_non_bool_host_confirms_is_rejected():
    import pytest
    from organizer.models.organ_objects import OrganState

    data = OrganState().to_dict()
    data["midi_assignments"] = {
        "voice:[1]": {"channel": 1, "note": 1, "device_ids": None, "host_confirms": 1}
    }
    with pytest.raises(ValueError):
        OrganState.from_dict(data)


def test_old_profile_without_host_confirms_loads_unchecked():
    from organizer.models.organ_objects import OrganState

    expected = {
        'voice:[1]': False,
        'coupler:["a","b",0]': False,
        'controller-active:["Swell","x"]': False,
        'controller-active:["General Swell","x"]': False,
        'controller-active:["Crescendo","x"]': False,
        'general:["x"]': False,
        'combination:["trigger"]': False,
    }
    data = OrganState().to_dict()
    data["midi_assignments"] = {
        cid: {"channel": 1, "note": 1, "device_ids": None} for cid in expected
    }
    state = OrganState.from_dict(data)
    assert {
        cid: a.host_confirms for cid, a in state.midi_assignments.items()
    } == expected


def test_dialog_host_confirmation_checkbox_defaults_to_unchecked(tmp_path):
    from organizer.ui.dialogs.midi_assignment_dialog import (
        MidiAssignmentDialog,
    )

    setup = _controller_setup(tmp_path)
    try:
        info = MidiDeviceInfo(
            "controller-a", "Controller A", "Controller A", "Controller A", 0, 0
        )
        coupler_id = midi_control_id("coupler", *setup.coupler.key)
        dialog = MidiAssignmentDialog(coupler_id, "Coupler", None, setup.midi)
        dialog._assignment_scan_result(coupler_id, info, [0x93, 62, 100])
        assert dialog.host_confirms_checkbox.isChecked() is False
        assert dialog.assignment().host_confirms is False
        dialog.host_confirms_checkbox.setChecked(True)
        assert dialog.assignment().host_confirms is True

        cancel_id = midi_control_id("combination", "cancel")
        dialog = MidiAssignmentDialog(cancel_id, "Cancel", None, setup.midi)
        dialog._assignment_scan_result(cancel_id, info, [0x93, 63, 100])
        assert dialog.assignment().host_confirms is False

        existing = MidiControlAssignment(4, 62, None, host_confirms=True)
        dialog = MidiAssignmentDialog(coupler_id, "Coupler", existing, setup.midi)
        dialog._assignment_scan_result(coupler_id, info, [0x93, 64, 100])
        assert dialog.assignment().host_confirms is True
    finally:
        setup.midi.shutdown()


def _engine_organ(tmp_path):
    from organizer.services.midi_components.engine_adapter import EngineAdapter
    from tests.fakes import FakeEngine

    _qt_app()
    organ = OrganService(tmp_path / "organizer.json")
    keyboard = organ.add_keyboard("Great", "Manual", "great-device")
    voice = organ.add_voice(keyboard.object_id, "Principal")
    engine = FakeEngine()
    adapter = EngineAdapter(engine, organ)
    return organ, voice, engine, adapter


def test_general_with_device_assignment_is_requested_and_applied_on_confirmation(
    tmp_path,
):
    from midi.messages import ControlKey

    organ, voice, engine, _adapter = _engine_organ(tmp_path)
    general = organ.create_general("Tutti")
    organ.set_general_voice_state(general.general_id, voice.voice_id, True)
    control_id = midi_control_id("general", general.general_id)
    organ.set_midi_assignment(
        control_id, MidiControlAssignment(2, 40, ["pad"], host_confirms=False)
    )

    assert organ.set_general_active(general.general_id, True) is False
    key = ControlKey("note", 2, 40)
    assert engine.requests == [(key, 1, 0)]
    assert engine.resolver(key) == {"pad"}
    assert organ.active_general_id is None

    engine.on_apply(key, 1)

    assert organ.active_general_id == general.general_id
    # The General's effective voice state goes to the host as a flush.
    assert engine.requests[-1] == (ControlKey("note", 14, voice.voice_id), 1, 0)
    engine.on_apply(ControlKey("note", 14, voice.voice_id), 1)
    assert organ.state.voices[voice.voice_id].enabled is False
    assert organ.state.voices[voice.voice_id].is_enabled is True


def test_unassigned_general_stays_model_only(tmp_path):
    organ, _voice, engine, _adapter = _engine_organ(tmp_path)
    general = organ.create_general("Tutti")

    assert organ.set_general_active(general.general_id, True) is True
    assert organ.active_general_id == general.general_id
    assert engine.requests == []


def test_crescendo_active_with_assignment_is_requested(tmp_path):
    from midi.messages import ControlKey

    organ, _voice, engine, _adapter = _engine_organ(tmp_path)
    crescendo = organ.add_controller("Crescendo", "Crescendo", "pedal", cc=11)
    control_id = midi_control_id("controller-active", "Crescendo", crescendo.object_id)
    organ.set_midi_assignment(
        control_id, MidiControlAssignment(2, 41, ["pad"], host_confirms=False)
    )

    organ.update_controller("Crescendo", crescendo.object_id, active=False)

    key = ControlKey("note", 2, 41)
    assert engine.requests == [(key, 0, 1)]
    assert crescendo.active is True
    engine.on_apply(key, 0)
    assert crescendo.active is False


def test_combination_button_pulse_requests_on_then_off(tmp_path):
    from midi.messages import ControlKey

    organ, _voice, engine, adapter = _engine_organ(tmp_path)
    control_id = midi_control_id("combination", "cancel")
    organ.set_midi_assignment(
        control_id, MidiControlAssignment(2, 42, ["pad"], host_confirms=False)
    )

    assert adapter.pulse(control_id) is True

    key = ControlKey("note", 2, 42)
    assert engine.requests == [(key, 1, 0), (key, 0, 1)]
    applied = []
    adapter.change_applied.connect(lambda cid, value: applied.append((cid, value)))
    selected = organ.state.selected_combination
    engine.on_apply(key, 1)
    engine.on_apply(key, 0)
    # Feedback only: both confirmations surface, the model is untouched and
    # nothing new is requested.
    assert applied == [(control_id, 1), (control_id, 0)]
    assert organ.state.selected_combination == selected
    assert len(engine.requests) == 2
    assert adapter.pulse(midi_control_id("combination", "reset")) is False
    assert len(engine.requests) == 2


def test_assignment_colliding_with_voice_protocol_key_is_rejected(tmp_path):
    import pytest

    organ, voice, _engine, _adapter = _engine_organ(tmp_path)
    general = organ.create_general("Tutti")

    with pytest.raises(ValueError, match="voice|coupler"):
        organ.set_midi_assignment(
            midi_control_id("general", general.general_id),
            MidiControlAssignment(14, voice.voice_id, ["pad"]),
        )


def test_route_collision_between_assignments_is_reported(tmp_path):
    organ, _voice, _engine, adapter = _engine_organ(tmp_path)
    first = organ.create_general("A")
    second = organ.create_general("B")
    organ.set_midi_assignment(
        midi_control_id("general", first.general_id),
        MidiControlAssignment(2, 40, ["pad-a"]),
    )
    organ.set_midi_assignment(
        midi_control_id("general", second.general_id),
        MidiControlAssignment(2, 40, ["pad-b"]),
    )
    errors = []
    adapter.midi_error.connect(errors.append)

    adapter.refresh()
    adapter.refresh()

    assert len(errors) == 1 and "B" in errors[0]


def test_late_echo_of_state_feedback_does_not_flip_state(tmp_path):
    setup = _voice_on_device_a(tmp_path)
    try:
        setup.organ.set_voice_enabled(setup.voice.voice_id, True)
        _settle(setup.app)
        setup.organ.set_voice_enabled(setup.voice.voice_id, False)
        _settle(setup.app)
        assert _sent(setup, "a") == [[0x91, 60, 127], [0x81, 60, 0]]
        host_sent = len(setup.midi.driver._virtual_output.sent)

        _fire(setup, "a", [0x91, 60, 127])  # late echo of the On feedback
        _fire(setup, "a", [0x81, 60, 0])  # echo of the Off feedback

        assert not setup.voice.enabled
        assert setup.received == []
        assert len(setup.midi.driver._virtual_output.sent) == host_sent
        assert _sent(setup, "a") == [[0x91, 60, 127], [0x81, 60, 0]]

        _fire(setup, "a", [0x91, 60, 100])  # a real press still works
        assert setup.voice.enabled
    finally:
        setup.midi.shutdown()


def test_state_feedback_skips_confirmers_and_sends_once_per_device(tmp_path):
    setup = _controller_setup(tmp_path)
    try:
        setup.organ.set_midi_assignment(
            _voice_cid(setup),
            MidiControlAssignment(
                2, 60, ["controller-a", "controller-b"]
            ),
        )
        # "c" uses the protocol key, so it is an engine confirmer.
        setup.organ.set_midi_assignment(
            midi_control_id("voice", setup.flute.voice_id),
            MidiControlAssignment(14, setup.flute.voice_id % 128, ["controller-c"]),
        )
        setup.connect()
        setup.midi.refresh_engine_routes()
        assert "controller-c" in setup.midi.engine_adapter.confirmers_of(
            midi_control_id("voice", setup.flute.voice_id)
        )
        setup.voice.enabled = True
        setup.flute.enabled = True
        setup.midi._feedback.send_state_feedback(_voice_cid(setup))
        setup.midi._feedback.send_state_feedback(
            midi_control_id("voice", setup.flute.voice_id)
        )
        assert _sent(setup, "a") == [[0x91, 60, 127]]
        assert _sent(setup, "b") == [[0x91, 60, 127]]
        assert _sent(setup, "c") == []
    finally:
        setup.midi.shutdown()



def _two_generals_on_two_devices(tmp_path):
    holder = {}

    def assignments(setup):
        holder["second"] = setup.organ.create_general("Two")
        return {
            midi_control_id("general", setup.general.general_id): (
                MidiControlAssignment(2, 60, ["controller-a"])
            ),
            midi_control_id("general", holder["second"].general_id): (
                MidiControlAssignment(3, 61, ["controller-b"])
            ),
        }

    setup = _window_setup(tmp_path, assignments)
    setup.second = holder["second"]
    errors = []
    setup.midi.error_occurred.connect(errors.append)
    setup.errors = errors
    return setup


def test_device_press_of_other_general_sends_off_to_first_generals_device(
    tmp_path,
):
    setup = _two_generals_on_two_devices(tmp_path)
    try:
        setup.organ.set_general_active(setup.general.general_id, True)
        _fire(setup, "a", [0x91, 60, 100])  # "a" confirms General 1
        assert setup.organ.active_general_id == setup.general.general_id

        _fire(setup, "b", [0x92, 61, 100])  # "b" presses General 2
        _fire(setup, "b", [0x92, 61, 100])  # and mirrors the request

        assert setup.organ.active_general_id == setup.second.general_id
        assert _sent(setup, "a") == [[0x91, 60, 100], [0x81, 60, 0]]
        assert _sent(setup, "b") == [[0x92, 61, 100]]
        # "a" does not echo the Off: no timeout is reported for it.
        _settle(setup.app, 1.3)
        assert setup.errors == []
        setup.window.close()
    finally:
        setup.midi.shutdown()


def test_ui_switch_of_general_sends_off_to_first_generals_device(tmp_path):
    setup = _two_generals_on_two_devices(tmp_path)
    try:
        setup.organ.set_general_active(setup.general.general_id, True)
        _fire(setup, "a", [0x91, 60, 100])
        setup.organ.set_general_active(setup.second.general_id, True)
        assert _sent(setup, "b") == [[0x92, 61, 100]]
        _fire(setup, "b", [0x92, 61, 100])  # "b" confirms General 2

        assert setup.organ.active_general_id == setup.second.general_id
        assert _sent(setup, "a") == [[0x91, 60, 100], [0x81, 60, 0]]
        _settle(setup.app, 1.3)
        assert setup.errors == []
        assert _sent(setup, "a") == [[0x91, 60, 100], [0x81, 60, 0]]
        setup.window.close()
    finally:
        setup.midi.shutdown()


def test_feedback_echo_memory_expires_after_the_timeout(tmp_path):
    setup = _controller_setup(tmp_path)
    now = [100.0]
    feedback = setup.midi._feedback
    feedback._clock = lambda: now[0]
    try:
        feedback._expect_feedback_echo("controller-a", [0x91, 60, 127])
        now[0] += 0.5
        assert feedback._consume_feedback_echo("controller-a", [0x91, 60, 127])
        feedback._expect_feedback_echo("controller-a", [0x91, 60, 127])
        now[0] += 1.01
        assert not feedback._consume_feedback_echo(
            "controller-a", [0x91, 60, 127]
        )
        assert feedback._expected_feedback == {}
    finally:
        setup.midi.shutdown()


def test_crescendo_active_follows_a_latching_device_that_does_not_echo(tmp_path):
    from PySide6.QtWidgets import QCheckBox

    setup = _controller_setup(tmp_path, harness=False)
    setup.midi.start = lambda: None
    crescendo = setup.organ.add_controller(
        "Crescendo", "Crescendo", "controller-a", cc=11
    )
    setup.organ.update_controller("Crescendo", crescendo.object_id, active=False)
    setup.organ.set_midi_assignment(
        midi_control_id("controller-active", "Crescendo", crescendo.object_id),
        MidiControlAssignment(1, 70, ["controller-a"]),
    )
    setup.connect()
    window = MainWindow(setup.organ, setup.midi)
    window._message_timer.stop()
    # Hidden tabs re-render only when shown: look at the Crescendo tab.
    window.tab_widget.setCurrentIndex(
        next(
            index
            for index in range(window.tab_widget.count())
            if window.tab_widget.tabText(index) == "Crescendo"
        )
    )

    def checked():
        return [
            box.isChecked()
            for box in window.crescendo_body.parentWidget().findChildren(QCheckBox)
            if box.objectName() == "controller-active"
        ]

    try:
        _settle(setup.app)  # routes are rebuilt after the assignment changed
        _fire(setup, "a", [0x90, 70, 100])
        assert crescendo.active is True and checked() == [True]
        _fire(setup, "a", [0x80, 70, 0])
        assert crescendo.active is False and checked() == [False]
        window.close()
    finally:
        setup.midi.shutdown()



def test_startup_sends_default_unison_couplers_to_host_and_out_devices(
    tmp_path,
):
    setup = _controller_setup(tmp_path, harness=False)
    setup.midi.start = lambda: None
    try:
        keyboard = setup.organ.state.keyboards[0]
        note = coupler_midi_note(
            keyboard.coupler_slot, keyboard.coupler_slot, 0
        )
        setup.organ.set_midi_assignment(
            midi_control_id("coupler", *setup.coupler.key),
            MidiControlAssignment(12, note, ["controller-a"]),
        )
        setup.connect()
        setup.coupler.enabled = True  # default-on unison
        setup.midi._job_completed("rescan", None, None)
        _settle(setup.app, 0.1)
        assert [0x9B, note, 100] in _sent(setup, "a")
        host = setup.midi.driver._virtual_output.sent
        assert [0x9B, note, 100] in host
        # sent once per run
        before = len(host)
        setup.midi._job_completed("rescan", None, None)
        _settle(setup.app, 0.05)
        assert len(setup.midi.driver._virtual_output.sent) == before
    finally:
        setup.midi.shutdown()


def test_startup_sends_default_couplers_without_output_device(tmp_path):
    setup = _controller_setup(tmp_path, with_output=False, harness=False)
    setup.midi.start = lambda: None
    try:
        errors = []
        setup.midi.error_occurred.connect(errors.append)
        setup.connect()
        setup.midi._job_completed("rescan", None, None)
        _settle(setup.app, 0.1)
        assert errors == []
    finally:
        setup.midi.shutdown()


# -- Task 7: Tremolo assignment (no protocol key, model-only) ---------------


def _tremolo_on_device_a(tmp_path, device_ids=("controller-a",)):
    setup = _controller_setup(tmp_path)
    # A changed model-only control makes the window refresh its panels.
    setup.window._control_panels = MainWindow._control_panels
    setup.window._refresh = lambda *panels: None
    setup.keyboard = setup.organ.state.keyboards[0]
    setup.control_id = midi_control_id("tremolo", setup.keyboard.object_id)
    setup.organ.set_midi_assignment(
        setup.control_id,
        MidiControlAssignment(
            5, 40, None if device_ids is None else list(device_ids)
        ),
    )
    setup.connect()
    return setup


def _host_sent(setup):
    _settle(setup.app, 0.01)
    return setup.midi.driver._virtual_output.sent


def test_tremolo_toggle_sends_unconfirmed_feedback_to_host_and_device(tmp_path):
    setup = _tremolo_on_device_a(tmp_path)
    try:
        before = len(_host_sent(setup))
        assert setup.organ.set_tremolo_enabled(setup.keyboard.object_id, True)
        _settle(setup.app)
        assert setup.organ.tremolo_enabled(setup.keyboard.object_id)
        assert _host_sent(setup)[before:] == [[0x94, 40, 127]]
        assert _sent(setup, "a") == [[0x94, 40, 127]]
        assert _sent(setup, "b") == []
        # The mirroring host echoes it back: absorbed, nothing flips.
        assert setup.organ.tremolo_enabled(setup.keyboard.object_id)

        setup.organ.set_tremolo_enabled(setup.keyboard.object_id, False)
        _settle(setup.app)
        assert _host_sent(setup)[before:] == [[0x94, 40, 127], [0x84, 40, 0]]
        assert _sent(setup, "a") == [[0x94, 40, 127], [0x84, 40, 0]]
        assert not setup.organ.tremolo_enabled(setup.keyboard.object_id)
    finally:
        setup.midi.shutdown()


def test_unassigned_tremolo_sends_nothing(tmp_path):
    setup = _controller_setup(tmp_path)
    try:
        setup.connect()
        keyboard = setup.organ.state.keyboards[0]
        _settle(setup.app)
        before = list(_host_sent(setup))
        assert setup.organ.set_tremolo_enabled(keyboard.object_id, True)
        _settle(setup.app)
        assert _host_sent(setup) == before
        assert all(_sent(setup, name) == [] for name in "abc")
    finally:
        setup.midi.shutdown()


def test_device_note_on_toggles_tremolo(tmp_path):
    setup = _tremolo_on_device_a(tmp_path)
    try:
        # Register "b" too (assigned to something else) so it can send.
        setup.organ.set_midi_assignment(
            midi_control_id("voice", setup.flute.voice_id),
            MidiControlAssignment(2, 61, ["controller-b"]),
        )
        setup.connect()
        _fire(setup, "a", [0x94, 40, 100])
        assert setup.organ.tremolo_enabled(setup.keyboard.object_id)
        assert _sent(setup, "a") == [[0x94, 40, 127]]
        _fire(setup, "a", [0x84, 40, 0])
        assert not setup.organ.tremolo_enabled(setup.keyboard.object_id)
        _fire(setup, "b", [0x94, 40, 100])  # not an assigned device
        assert not setup.organ.tremolo_enabled(setup.keyboard.object_id)
    finally:
        setup.midi.shutdown()


def test_host_note_on_toggles_tremolo(tmp_path):
    setup = _tremolo_on_device_a(tmp_path)
    try:
        setup.rtmidi.fire_port("ORGANizer-Input", [0x94, 40, 100])
        _settle(setup.app, 0.08)
        assert setup.organ.tremolo_enabled(setup.keyboard.object_id)
        setup.rtmidi.fire_port("ORGANizer-Input", [0x84, 40, 0])
        _settle(setup.app, 0.08)
        assert not setup.organ.tremolo_enabled(setup.keyboard.object_id)
    finally:
        setup.midi.shutdown()


# -- Task 8: Crescendo/General/recall-driven tremolo feedback ---------------


def test_general_driven_tremolo_change_sends_feedback_once(tmp_path):
    setup = _tremolo_on_device_a(tmp_path)
    try:
        kid = setup.keyboard.object_id
        general = setup.organ.create_general("Tutti")
        setup.organ.set_general_tremolo_state(general.general_id, kid, True)
        _settle(setup.app)
        before = len(_host_sent(setup))
        setup.organ.trigger_general(general.general_id)
        # The window flushes the same differences again: no second message.
        setup.organ.flush_effective_changes(({}, {}, {kid: False}))
        _settle(setup.app)
        assert setup.organ.state.tremolos[kid].is_enabled
        assert not setup.organ.tremolo_enabled(kid)  # hand register unchanged
        assert [m for m in _host_sent(setup)[before:] if m[1] == 40] == [
            [0x94, 40, 127]
        ]
        assert _sent(setup, "a") == [[0x94, 40, 127]]
    finally:
        setup.midi.shutdown()


def test_startup_sends_assigned_tremolo_state(tmp_path):
    setup = _tremolo_on_device_a(tmp_path)
    try:
        kid = setup.keyboard.object_id
        setup.organ.state.tremolos[kid].enabled = True  # loaded state
        setup.midi._startup_couplers_sent = False
        before = len(_host_sent(setup))
        setup.midi._send_startup_couplers()
        _settle(setup.app)
        assert [0x94, 40, 127] in _host_sent(setup)[before:]
        assert _sent(setup, "a") == [[0x94, 40, 127]]
    finally:
        setup.midi.shutdown()


def _mirror_pulse_back(setup, name):
    """A device that echoes every message it receives (a confirmer)."""
    messages = [list(m) for m in setup.devices[name].output_endpoint._port.sent]
    for message in messages:
        _fire(setup, name, message)
    return messages


def test_combination_next_steps_once_when_pulse_is_mirrored(tmp_path):
    setup = _controller_setup(tmp_path)
    try:
        cid = midi_control_id("combination", "next")
        setup.organ.set_midi_assignment(
            cid, MidiControlAssignment(2, 72, ["controller-a"])
        )
        setup.connect()
        calls = []
        setup.window._combination_actions[cid] = lambda: calls.append(1)
        _fire(setup, "a", [0x91, 72, 100])
        assert calls == [1]
        pulse = _mirror_pulse_back(setup, "a")
        assert [0x91, 72, 100] in pulse  # the pulse did reach the device
        assert calls == [1]
        _fire(setup, "a", [0x81, 72, 0])  # the release never runs an action
        assert calls == [1]
        # A second, real press steps again.
        _fire(setup, "a", [0x91, 72, 100])
        assert calls == [1, 1]
    finally:
        setup.midi.shutdown()


def test_combination_held_press_does_not_repeat(tmp_path):
    # A device that holds the Note On (no Off yet) while its mirror of the
    # pulse arrives, repeatedly.
    setup = _controller_setup(tmp_path)
    try:
        cid = midi_control_id("combination", "previous")
        setup.organ.set_midi_assignment(
            cid, MidiControlAssignment(2, 73, ["controller-a"])
        )
        setup.connect()
        calls = []
        setup.window._combination_actions[cid] = lambda: calls.append(1)
        _fire(setup, "a", [0x91, 73, 100])
        for _ in range(3):
            setup.devices["a"].output_endpoint._port.sent[:] = []
            setup.midi.pulse_control_output(cid)  # app-side pulse again
            _mirror_pulse_back(setup, "a")
        assert calls == [1]
    finally:
        setup.midi.shutdown()
