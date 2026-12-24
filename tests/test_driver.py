import json
import time

import pytest

from midi import (
    InvalidChannelAssignment,
    MidiDevice,
    MidiDriver,
    RoutingError,
)
from tests.fakes import FakeRtMidi


def make_devices(rtmidi, config_path=None):
    driver = MidiDriver(config_path=config_path, rtmidi_module=rtmidi)
    device_a = MidiDevice("A", "a", rtmidi_module=rtmidi)
    device_b = MidiDevice("B", "b", rtmidi_module=rtmidi)
    driver.register_device(device_a, channel=1)
    driver.register_device(device_b, channel=2)
    return driver, device_a, device_b


def make_loopmidi_rtmidi(input_ports=(), output_ports=None):
    input_names = [*input_ports, "ORGANizer"]
    output_names = [
        *(input_ports if output_ports is None else output_ports),
        "ORGANizer",
    ]
    return FakeRtMidi(input_names, output_names)


def test_register_assign_and_swap_channels_atomically(tmp_path):
    rtmidi = FakeRtMidi(["A", "B"])
    driver, device_a, device_b = make_devices(rtmidi, tmp_path / "midi.json")

    with pytest.raises(InvalidChannelAssignment):
        driver.assign_channel(device_a, 2)
    with pytest.raises(InvalidChannelAssignment):
        driver.assign_channel(device_a, 17)

    driver.swap_channels(device_a, device_b)

    assert driver.assignments == {"a": 2, "b": 1}
    stored = json.loads((tmp_path / "midi.json").read_text(encoding="utf-8"))
    assert stored["devices"]["a"]["channel"] == 2


def test_unregistered_device_keeps_its_reserved_channel(tmp_path):
    rtmidi = FakeRtMidi(["A", "B"])
    driver, device_a, _ = make_devices(rtmidi, tmp_path / "midi.json")
    driver.unregister_device(device_a)

    with pytest.raises(InvalidChannelAssignment):
        driver.register_device(MidiDevice("Other", "other"), channel=1)
    driver.register_device(MidiDevice("Other", "other"))

    assert driver.assignments == {"b": 2, "other": 3}


def test_driver_rejects_more_than_sixteen_channel_assignments(tmp_path):
    driver = MidiDriver(config_path=tmp_path / "midi.json")
    for index in range(16):
        driver.register_device(MidiDevice(f"Device {index}", f"device-{index}"))

    with pytest.raises(InvalidChannelAssignment, match="All 16"):
        driver.register_device(MidiDevice("Seventeenth", "device-16"))


def test_driver_rejects_routes_to_unregistered_devices(tmp_path):
    rtmidi = FakeRtMidi(["A"])
    driver, device_a, _ = make_devices(rtmidi, tmp_path / "midi.json")

    with pytest.raises(RoutingError):
        driver.router.add_route(device_a, "missing")


def test_assignments_routes_and_settings_restore_after_reconnect(tmp_path):
    path = tmp_path / "midi.json"
    first_rtmidi = FakeRtMidi(["A", "B"])
    driver, device_a, device_b = make_devices(first_rtmidi, path)
    driver.swap_channels(device_a, device_b)
    driver.set_couple_up(device_a, True)
    driver.router.add_route(device_a, device_b)
    driver.set_midi_through(True)

    reconnected_rtmidi = make_loopmidi_rtmidi(
        input_ports=["B", "A"],
        output_ports=["B", "A"],
    )
    restored = MidiDriver(config_path=path, rtmidi_module=reconnected_rtmidi)
    restored_a = MidiDevice("A", "a", rtmidi_module=reconnected_rtmidi)
    restored_b = MidiDevice("B", "b", rtmidi_module=reconnected_rtmidi)
    restored.register_device(restored_a)
    restored.register_device(restored_b)

    assert restored.assignments == {"a": 2, "b": 1}
    assert restored.router.midi_through
    assert restored.router.routes[0].source_id == "a"
    assert restored.router.routes[0].destination_id == "b"
    assert restored._couple_up["a"]

    restored.start()
    try:
        assert reconnected_rtmidi.inputs[1].opened_port == 1
        assert reconnected_rtmidi.inputs[2].opened_port == 0
    finally:
        restored.stop()


def test_octave_interval_change_is_persisted(tmp_path):
    path = tmp_path / "midi.json"
    rtmidi = FakeRtMidi(["A"])
    driver = MidiDriver(config_path=path, rtmidi_module=rtmidi)
    driver.register_device(MidiDevice("A", "a", rtmidi_module=rtmidi), channel=1)
    driver.set_octave_interval(7)

    restored = MidiDriver(config_path=path, rtmidi_module=rtmidi)

    assert restored.octave_interval == 7


def test_route_enablement_change_is_persisted(tmp_path):
    path = tmp_path / "midi.json"
    rtmidi = FakeRtMidi(["A", "B"])
    driver, device_a, device_b = make_devices(rtmidi, path)
    route = driver.router.add_route(device_a, device_b)

    driver.router.disable_route(route)

    restored = MidiDriver(config_path=path, rtmidi_module=rtmidi)
    assert restored.router.routes[0].enabled is False


def test_midi_through_forwards_original_without_octave_coupling_leaking(tmp_path):
    rtmidi = make_loopmidi_rtmidi(["A", "B"])
    driver, device_a, device_b = make_devices(rtmidi, tmp_path / "midi.json")
    driver.router.add_route(device_a, device_b)
    driver.set_midi_through(True)
    driver.set_couple_up(device_a, True)
    driver.set_couple_down(device_a, True)
    driver.start()
    try:
        driver.process_device_message(device_a, [0x90, 64, 100])

        assert rtmidi.outputs[0].sent == [
            [0x90, 52, 100],
            [0x90, 64, 100],
            [0x90, 76, 100],
        ]
        assert rtmidi.outputs[2].sent == [[0x91, 64, 100]]
        rtmidi.outputs[0].sent.clear()
        driver.process_device_message(device_b, [0x91, 64, 100])
        assert rtmidi.outputs[0].sent == [[0x91, 64, 100]]
    finally:
        driver.stop()


def test_note_off_uses_notes_generated_at_note_on_and_zero_velocity_is_note_off(
    tmp_path,
):
    rtmidi = make_loopmidi_rtmidi(["A"])
    driver = MidiDriver(config_path=tmp_path / "midi.json", rtmidi_module=rtmidi)
    device = MidiDevice("A", "a", rtmidi_module=rtmidi)
    driver.register_device(device, channel=1)
    driver.set_couple_up(device, True)
    driver.start()
    try:
        driver.process_device_message(device, [0x90, 64, 100])
        driver.set_couple_up(device, False)
        driver.process_device_message(device, [0x90, 64, 0])

        assert rtmidi.outputs[0].sent == [
            [0x90, 64, 100],
            [0x90, 76, 100],
            [0x80, 76, 0],
            [0x90, 64, 0],
        ]
    finally:
        driver.stop()


def test_explicit_note_off_pairs_octave_note_and_preserves_velocity(tmp_path):
    rtmidi = make_loopmidi_rtmidi(["A"])
    driver = MidiDriver(config_path=tmp_path / "midi.json", rtmidi_module=rtmidi)
    device = MidiDevice("A", "a", rtmidi_module=rtmidi)
    driver.register_device(device, channel=1)
    driver.set_couple_down(device, True)
    driver.start()
    try:
        driver.process_device_message(device, [0x90, 64, 100])
        driver.set_couple_down(device, False)
        driver.process_device_message(device, [0x80, 64, 37])
        driver.process_device_message(device, [0x80, 65, 37])

        assert rtmidi.outputs[0].sent == [
            [0x90, 52, 100],
            [0x90, 64, 100],
            [0x80, 52, 0],
            [0x80, 64, 37],
            [0x80, 65, 37],
        ]
    finally:
        driver.stop()


def test_coupling_respects_note_range_and_keeps_other_messages_unchanged(tmp_path):
    rtmidi = make_loopmidi_rtmidi(["A"])
    driver = MidiDriver(config_path=tmp_path / "midi.json", rtmidi_module=rtmidi)
    device = MidiDevice("A", "a", rtmidi_module=rtmidi)
    driver.register_device(device, channel=1)
    driver.set_couple_up(device, True)
    driver.set_couple_down(device, True)
    driver.start()
    try:
        driver.process_device_message(device, [0x90, 120, 100])
        driver.process_device_message(device, [0xB0, 7, 100])

        assert rtmidi.outputs[0].sent == [
            [0x90, 108, 100],
            [0x90, 120, 100],
            [0xB0, 7, 100],
        ]
    finally:
        driver.stop()


def test_channel_mapping_restores_last_physical_channel(tmp_path):
    rtmidi = make_loopmidi_rtmidi(["A"])
    driver = MidiDriver(config_path=tmp_path / "midi.json", rtmidi_module=rtmidi)
    device = MidiDevice("A", "a", rtmidi_module=rtmidi)
    driver.register_device(device, channel=3)
    driver.start()
    try:
        driver.process_device_message(device, [0x95, 60, 90])
        driver.process_external_message([0x92, 61, 80])

        assert rtmidi.outputs[0].sent == [[0x92, 60, 90]]
        assert rtmidi.outputs[1].sent == [[0x95, 61, 80]]
    finally:
        driver.stop()


def test_driver_callback_processing_does_not_block_and_preserves_messages(tmp_path):
    rtmidi = make_loopmidi_rtmidi(["A"])
    driver = MidiDriver(config_path=tmp_path / "midi.json", rtmidi_module=rtmidi)
    device = MidiDevice("A", "a", rtmidi_module=rtmidi)
    driver.register_device(device, channel=1)
    driver.start()
    try:
        rtmidi.inputs[1].fire([0x90, 60, 90])
        deadline = time.monotonic() + 1
        while not rtmidi.outputs[0].sent and time.monotonic() < deadline:
            time.sleep(0.005)

        assert rtmidi.outputs[0].sent == [[0x90, 60, 90]]
        assert device.get_messages() == [[0x90, 60, 90]]
    finally:
        driver.stop()


def test_missing_loopmidi_port_does_not_prevent_driver_startup():
    driver = MidiDriver(rtmidi_module=FakeRtMidi())

    driver.start()
    try:
        assert driver.running
        assert driver.virtual_midi_error is not None
        assert "ORGANizer" in driver.virtual_midi_error
        assert not driver.virtual_input_available
        assert not driver.virtual_output_available
    finally:
        driver.stop()


def test_base_driver_hides_only_its_exact_virtual_port_name():
    # Task 10: no more name-pattern lists; only the exact configured name
    # (plus rtmidi's trailing index) is hidden.
    rtmidi = FakeRtMidi(
        input_ports=["ORGANizer 3", "ORGANizer: ORGANizer Input", "Keyboard"],
        output_ports=["ORGANizer 4", "ORGANizer: ORGANizer Output", "Keyboard"],
    )
    driver = MidiDriver(rtmidi_module=rtmidi)

    names = {
        name
        for item in driver.available_devices()
        for name in (item.input_name, item.output_name)
        if name is not None
    }
    assert "ORGANizer 3" not in names and "ORGANizer 4" not in names
    assert {"Keyboard", "ORGANizer: ORGANizer Input"} <= names


def test_loopmidi_port_is_used_for_input_and_output(tmp_path):
    rtmidi = make_loopmidi_rtmidi(["Keyboard"])
    driver = MidiDriver(config_path=tmp_path / "midi.json", rtmidi_module=rtmidi)
    device = MidiDevice("Keyboard", "keyboard", rtmidi_module=rtmidi)
    driver.register_device(device, channel=1)

    driver.start()
    try:
        loopmidi_input = rtmidi.inputs[0]
        loopmidi_output = rtmidi.outputs[0]
        assert loopmidi_input.opened_port == 1
        assert loopmidi_output.opened_port == 1
        assert driver.virtual_midi_status["backend"] == "loopMIDI"

        driver.process_device_message(device, [0x90, 60, 90])
        assert loopmidi_output.sent == [[0x90, 60, 90]]

        loopmidi_input.fire([0x90, 61, 80])
        deadline = time.monotonic() + 1
        while not rtmidi.outputs[1].sent and time.monotonic() < deadline:
            time.sleep(0.005)
        assert rtmidi.outputs[1].sent == [[0x90, 61, 80]]
    finally:
        driver.stop()


def test_backend_configuration_persists_endpoint_names_without_runtime_indices(
    tmp_path,
):
    path = tmp_path / "midi.json"
    first_backend = FakeRtMidi(
        input_ports=["Input", "Keyboard In"],
        output_ports=["Keyboard Out", "Output"],
    )
    driver = MidiDriver(config_path=path, rtmidi_module=first_backend)
    device = MidiDevice(
        "Keyboard",
        "keyboard",
        input_name="Keyboard In",
        output_name="Keyboard Out",
        rtmidi_module=first_backend,
    )
    driver.register_device(device, channel=1)

    saved = json.loads(path.read_text(encoding="utf-8"))
    settings = saved["devices"]["keyboard"]
    assert settings["input_name"] == "Keyboard In"
    assert settings["output_name"] == "Keyboard Out"
    assert "input_port" not in settings
    assert "output_port" not in settings

    restored_backend = FakeRtMidi(
        input_ports=["Keyboard In"],
        output_ports=["Keyboard Out"],
    )
    restored = MidiDriver(config_path=path, rtmidi_module=restored_backend)
    restored_device = MidiDevice("Keyboard", "keyboard", rtmidi_module=restored_backend)
    restored.register_device(restored_device, channel=1)

    assert restored_device.input_name == "Keyboard In"
    assert restored_device.output_name == "Keyboard Out"


def test_channel_coupler_routes_only_from_destination_to_source(tmp_path):
    rtmidi = make_loopmidi_rtmidi(["A", "B"])
    driver, device_a, device_b = make_devices(rtmidi, tmp_path / "midi.json")
    driver.set_channel_couplers([("a", "b", 0)])
    driver.start()
    try:
        driver.process_device_message(device_b, [0x91, 60, 100])
        driver.process_device_message(device_a, [0x90, 62, 100])

        assert rtmidi.outputs[0].sent == [
            [0x91, 60, 100],
            [0x90, 60, 100],
        ]

        rtmidi.outputs[0].sent.clear()
        driver.process_device_message(device_b, [0xB1, 7, 90])
        assert rtmidi.outputs[0].sent == [
            [0xB1, 7, 90],
            [0xB0, 7, 90],
        ]

        rtmidi.outputs[0].sent.clear()
        driver.set_channel_couplers([("b", "a", 0)])
        driver.process_device_message(device_a, [0x90, 64, 100])
        driver.process_device_message(device_b, [0x91, 65, 100])
        assert rtmidi.outputs[0].sent == [
            [0x81, 60, 0],
            [0x80, 60, 0],
            [0x90, 62, 100],
            [0x91, 62, 100],
            [0x90, 64, 100],
            [0x91, 64, 100],
        ]
    finally:
        driver.stop()


def test_octave_coupler_routes_on_both_channels_and_pairs_note_off(tmp_path):
    rtmidi = make_loopmidi_rtmidi(["A", "B"])
    driver, _, device_b = make_devices(rtmidi, tmp_path / "midi.json")
    driver.set_channel_couplers([("a", "b", 12)])
    driver.start()
    try:
        driver.process_device_message(device_b, [0x91, 60, 100])
        driver.set_channel_couplers([])
        driver.process_device_message(device_b, [0x81, 60, 45])

        assert rtmidi.outputs[0].sent == [
            [0x91, 60, 100],
            [0x90, 72, 100],
            [0x81, 60, 0],
            [0x80, 72, 0],
        ]
    finally:
        driver.stop()


def test_same_manual_coupler_gates_keyboard_and_octave_couplers(tmp_path):
    rtmidi = make_loopmidi_rtmidi(["A"])
    driver = MidiDriver(config_path=tmp_path / "midi.json", rtmidi_module=rtmidi)
    device = MidiDevice("A", "a", rtmidi_module=rtmidi)
    driver.register_device(device, channel=1)
    driver.set_channel_couplers([])
    driver.start()
    try:
        driver.process_device_message(device, [0x90, 60, 100])
        assert rtmidi.outputs[0].sent == []

        driver.set_channel_couplers([("a", "a", 0)])
        driver.process_device_message(device, [0x90, 60, 100])
        driver.set_channel_couplers([("a", "a", 12)])
        driver.process_device_message(device, [0x90, 64, 100])

        assert rtmidi.outputs[0].sent == [
            [0x90, 60, 100],
            [0x90, 72, 100],
            [0x90, 64, 100],
            [0x90, 76, 100],
        ]
    finally:
        driver.stop()


def _sent_after(rtmidi, mark):
    return rtmidi.outputs[0].sent[mark:]


def test_engaging_coupler_sounds_notes_already_held(tmp_path):
    rtmidi = make_loopmidi_rtmidi(["A", "B"])
    driver, device_a, device_b = make_devices(rtmidi, tmp_path / "midi.json")
    driver.set_channel_couplers([("a", "a", 0)])
    driver.start()
    try:
        driver.process_device_message(device_a, [0x90, 60, 100])
        driver.set_channel_couplers([("a", "a", 0), ("b", "a", 0)])
        assert rtmidi.outputs[0].sent == [[0x90, 60, 100], [0x91, 60, 100]]
        driver.set_channel_couplers([("a", "a", 0)])
        assert rtmidi.outputs[0].sent[2:] == [[0x81, 60, 0]]
        driver.process_device_message(device_a, [0x80, 60, 0])
        assert rtmidi.outputs[0].sent[3:] == [[0x80, 60, 0]]
    finally:
        driver.stop()


def test_note_held_on_coupled_manual_survives_other_manual_release(tmp_path):
    rtmidi = make_loopmidi_rtmidi(["A", "B"])
    driver, device_a, device_b = make_devices(rtmidi, tmp_path / "midi.json")
    # manual A (ch 1) is coupled onto B (ch 2): A plays B and A.
    driver.set_channel_couplers([("b", "a", 0), ("a", "a", 0), ("b", "b", 0)])
    driver.start()
    try:
        driver.process_device_message(device_b, [0x91, 60, 100])
        driver.process_device_message(device_a, [0x90, 60, 100])
        sent = rtmidi.outputs[0].sent
        assert sent == [[0x91, 60, 100], [0x90, 60, 100]]
        driver.process_device_message(device_a, [0x80, 60, 0])
        assert rtmidi.outputs[0].sent[2:] == [[0x80, 60, 0]]
        driver.process_device_message(device_b, [0x81, 60, 0])
        assert rtmidi.outputs[0].sent[3:] == [[0x81, 60, 0]]
    finally:
        driver.stop()


def test_octave_coupler_keeps_note_held_an_octave_apart(tmp_path):
    rtmidi = make_loopmidi_rtmidi(["A"])
    driver = MidiDriver(config_path=tmp_path / "midi.json", rtmidi_module=rtmidi)
    device = MidiDevice("A", "a", rtmidi_module=rtmidi)
    driver.register_device(device, channel=1)
    driver.set_channel_couplers([("a", "a", 0), ("a", "a", 12)])
    driver.start()
    try:
        driver.process_device_message(device, [0x90, 50, 100])
        driver.process_device_message(device, [0x90, 62, 100])
        assert rtmidi.outputs[0].sent == [
            [0x90, 50, 100],
            [0x90, 62, 100],
            [0x90, 74, 100],
        ]
        driver.process_device_message(device, [0x80, 50, 0])
        assert rtmidi.outputs[0].sent[3:] == [[0x80, 50, 0]]
        driver.process_device_message(device, [0x80, 62, 0])
        assert rtmidi.outputs[0].sent[4:] == [[0x80, 62, 0], [0x80, 74, 0]]
    finally:
        driver.stop()


def test_octave_coupler_toggle_applies_to_held_notes_immediately(tmp_path):
    rtmidi = make_loopmidi_rtmidi(["A"])
    driver = MidiDriver(config_path=tmp_path / "midi.json", rtmidi_module=rtmidi)
    device = MidiDevice("A", "a", rtmidi_module=rtmidi)
    driver.register_device(device, channel=1)
    driver.start()
    try:
        driver.process_device_message(device, [0x90, 64, 100])
        driver.set_couple_up(device, True)
        assert rtmidi.outputs[0].sent == [[0x90, 64, 100], [0x90, 76, 100]]
        driver.set_couple_up(device, False)
        assert rtmidi.outputs[0].sent[2:] == [[0x80, 76, 0]]
    finally:
        driver.stop()


def _virtual_out(rtmidi):
    (out,) = rtmidi.outputs_opened_on("ORGANizer")
    return out


def test_filtered_messages_do_not_reach_the_host_or_the_note_tap(tmp_path):
    rtmidi = make_loopmidi_rtmidi(["A"])
    driver = MidiDriver(config_path=tmp_path / "midi.json", rtmidi_module=rtmidi)
    device = MidiDevice("A", "a", rtmidi_module=rtmidi)
    driver.register_device(device, channel=1)
    driver.start()
    try:
        heard = []
        driver.add_virtual_note_listener(lambda *a: heard.append(a))
        driver.set_message_filter(lambda device_id, m: m[1] == 60)
        driver.process_device_message(device, [0x90, 60, 100])
        driver.process_device_message(device, [0x90, 61, 100])
        assert [m[1] for m in _virtual_out(rtmidi).sent] == [61]
        assert [a[1] for a in heard] == [61]
    finally:
        driver.stop()


def test_filter_receives_device_id_and_physical_message(tmp_path):
    rtmidi = make_loopmidi_rtmidi(["A"])
    driver = MidiDriver(config_path=tmp_path / "midi.json", rtmidi_module=rtmidi)
    device = MidiDevice("A", "a", rtmidi_module=rtmidi)
    driver.register_device(device, channel=3)
    seen = []
    driver.set_message_filter(lambda device_id, m: seen.append((device_id, m)) or False)
    driver.process_device_message(device, [0x90, 60, 100])
    assert seen == [("a", [0x90, 60, 100])]


def test_filter_exception_counts_as_not_consumed(tmp_path):
    rtmidi = make_loopmidi_rtmidi(["A"])
    driver = MidiDriver(config_path=tmp_path / "midi.json", rtmidi_module=rtmidi)
    device = MidiDevice("A", "a", rtmidi_module=rtmidi)
    driver.register_device(device, channel=1)
    driver.start()
    try:
        def boom(device_id, message):
            raise RuntimeError("filter failed")

        driver.set_message_filter(boom)
        driver.process_device_message(device, [0x90, 60, 100])
        assert [m[1] for m in _virtual_out(rtmidi).sent] == [60]
    finally:
        driver.stop()


def test_clearing_the_filter_restores_normal_behaviour(tmp_path):
    rtmidi = make_loopmidi_rtmidi(["A"])
    driver = MidiDriver(config_path=tmp_path / "midi.json", rtmidi_module=rtmidi)
    device = MidiDevice("A", "a", rtmidi_module=rtmidi)
    driver.register_device(device, channel=1)
    driver.start()
    try:
        driver.set_message_filter(lambda device_id, m: True)
        driver.process_device_message(device, [0x90, 60, 100])
        assert _virtual_out(rtmidi).sent == []
        driver.set_message_filter(None)
        driver.process_device_message(device, [0x90, 60, 100])
        assert [m[1] for m in _virtual_out(rtmidi).sent] == [60]
    finally:
        driver.stop()


def test_consumed_message_is_not_coupled_and_router_mirror_still_runs(tmp_path):
    rtmidi = make_loopmidi_rtmidi(["A", "B"])
    driver, device_a, device_b = make_devices(rtmidi, tmp_path / "midi.json")
    driver.router.add_route(device_a, device_b)
    driver.set_midi_through(True)
    driver.set_couple_up(device_a, True)
    driver.start()
    try:
        driver.set_message_filter(lambda device_id, m: True)
        driver.process_device_message(device_a, [0x90, 60, 100])
        # Not coupled (no 72 on the host), but the route still delivers it.
        assert _virtual_out(rtmidi).sent == []
        (out_b,) = rtmidi.outputs_opened_on("B")
        assert out_b.sent == [[0x91, 60, 100]]
    finally:
        driver.stop()
