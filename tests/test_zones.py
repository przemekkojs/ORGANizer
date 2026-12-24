"""Input zones: which logical channels a physical note goes to."""

from midi import MidiDevice, MidiDriver
from midi.zones import InputZone, targets
from tests.fakes import FakeRtMidi


def zone(target, channel=None, low=0, high=127, transpose=0, device="a"):
    return InputZone(device, channel, low, high, transpose, target)


def make(tmp_path):
    rtmidi = FakeRtMidi(["A", "B", "ORGANizer"])
    driver = MidiDriver(config_path=tmp_path / "midi.json", rtmidi_module=rtmidi)
    a = MidiDevice("A", "a", rtmidi_module=rtmidi)
    b = MidiDevice("B", "b", rtmidi_module=rtmidi)
    driver.register_device(a, channel=1)
    driver.register_device(b, channel=4)
    driver.start()
    return rtmidi.outputs[0].sent, driver, a, b


def test_channel_picks_the_keyboard():
    zones = [zone(1, channel=1), zone(2, channel=2)]
    assert targets(zones, "a", [0x90, 60, 1]) == [(1, 60)]
    assert targets(zones, "a", [0x91, 60, 1]) == [(2, 60)]
    assert targets(zones, "a", [0x92, 60, 1]) == []
    assert targets(zones, "b", [0x90, 60, 1]) == []


def test_split_point():
    zones = [zone(1, low=0, high=59), zone(2, low=60)]
    assert targets(zones, "a", [0x90, 59, 1]) == [(1, 59)]
    assert targets(zones, "a", [0x90, 60, 1]) == [(2, 60)]


def test_overlap_layers():
    assert targets([zone(1), zone(2, transpose=12)], "a", [0x90, 60, 1]) == [
        (1, 60), (2, 72)]


def test_same_target_twice_sounds_once():
    zones = [zone(1, low=0, high=70), zone(1, low=50)]
    assert targets(zones, "a", [0x90, 60, 1]) == [(1, 60)]


def test_transpose_out_of_range_is_dropped():
    assert targets([zone(1, transpose=12)], "a", [0x90, 120, 1]) == []
    assert targets([zone(1, transpose=-12)], "a", [0x90, 5, 1]) == []


def test_zoned_notes_go_to_their_targets(tmp_path):
    sent, driver, a, _ = make(tmp_path)
    tapped = []
    driver.add_virtual_note_listener(lambda *args: tapped.append(args))
    driver.set_input_zones([zone(1, high=59), zone(2, low=60)])
    try:
        for message in ([0x95, 40, 90], [0x95, 70, 80], [0x85, 40, 0], [0x95, 70, 0]):
            driver.process_device_message(a, message)
        assert sent == [[0x90, 40, 90], [0x91, 70, 80], [0x80, 40, 0], [0x91, 70, 0]]
        assert tapped == [(1, 40, True), (2, 70, True), (1, 40, False), (2, 70, False)]
    finally:
        driver.stop()


def test_note_matching_no_zone_is_dropped(tmp_path):
    sent, driver, a, _ = make(tmp_path)
    driver.set_input_zones([zone(1, high=59)])
    try:
        driver.process_device_message(a, [0x90, 70, 90])
        driver.process_device_message(a, [0x80, 70, 0])
        assert sent == []
    finally:
        driver.stop()


def test_two_devices_on_one_target_hold_the_note(tmp_path):
    sent, driver, a, b = make(tmp_path)
    driver.set_input_zones([zone(1), zone(1, device="b")])
    try:
        driver.process_device_message(a, [0x90, 60, 90])
        driver.process_device_message(b, [0x90, 60, 90])
        driver.process_device_message(a, [0x80, 60, 0])
        assert sent == [[0x90, 60, 90]]
        driver.process_device_message(b, [0x80, 60, 0])
        assert sent[1:] == [[0x80, 60, 0]]
    finally:
        driver.stop()


def test_device_without_zones_maps_as_before(tmp_path):
    sent, driver, a, b = make(tmp_path)
    driver.set_input_zones([zone(2)])
    try:
        driver.process_device_message(b, [0x90, 60, 90])
        assert sent == [[0x93, 60, 90]]
    finally:
        driver.stop()


def test_other_messages_keep_the_device_channel(tmp_path):
    sent, driver, a, _ = make(tmp_path)
    driver.set_input_zones([zone(2, channel=3)])
    try:
        driver.process_device_message(a, [0xB6, 7, 90])
        assert sent == [[0xB0, 7, 90]]
    finally:
        driver.stop()


def test_changing_zones_releases_held_notes(tmp_path):
    sent, driver, a, _ = make(tmp_path)
    driver.set_input_zones([zone(2)])
    try:
        driver.process_device_message(a, [0x90, 60, 90])
        driver.set_input_zones([])
        assert sent[1:] == [[0x81, 60, 0], [0x90, 60, 90]]
        driver.process_device_message(a, [0x80, 60, 0])
        assert sent[3:] == [[0x80, 60, 0]]
    finally:
        driver.stop()


def test_removing_a_device_keeps_another_devices_hold(tmp_path):
    sent, driver, a, b = make(tmp_path)
    driver.set_input_zones([zone(1, device="b")])
    try:
        driver.process_device_message(b, [0x90, 60, 90])
        driver.unregister_device(a)
        driver.process_device_message(b, [0x80, 60, 0])
        assert sent == [[0x90, 60, 90], [0x80, 60, 0]]
    finally:
        driver.stop()


def test_coupler_between_two_zones_of_one_device(tmp_path):
    sent, driver, a, _ = make(tmp_path)
    driver.set_input_zones([zone(1, high=59), zone(2, low=60)])
    # Unisons on both keyboards; keyboard 1 also plays keyboard 2's keys.
    driver.set_keyboard_couplers([(1, 1, 0), (2, 2, 0), (1, 2, 0)])
    try:
        driver.process_device_message(a, [0x90, 70, 90])
        driver.process_device_message(a, [0x90, 40, 90])
        assert sent == [[0x91, 70, 90], [0x90, 70, 90], [0x90, 40, 90]]
    finally:
        driver.stop()


def test_note_off_after_coupler_change(tmp_path):
    sent, driver, a, _ = make(tmp_path)
    driver.set_input_zones([zone(1, high=59), zone(2, low=60)])
    driver.set_keyboard_couplers([(1, 1, 0), (2, 2, 0), (1, 2, 12)])
    try:
        driver.process_device_message(a, [0x90, 70, 90])
        driver.set_keyboard_couplers([(1, 1, 0), (2, 2, 0)])
        driver.process_device_message(a, [0x80, 70, 0])
        assert sent == [
            [0x91, 70, 90], [0x90, 82, 90], [0x80, 82, 0], [0x81, 70, 0]]
    finally:
        driver.stop()


def test_keyboard_without_a_unison_route_is_silent(tmp_path):
    sent, driver, a, _ = make(tmp_path)
    driver.set_input_zones([zone(1, high=59), zone(2, low=60)])
    driver.set_keyboard_couplers([(1, 1, 0)])
    try:
        driver.process_device_message(a, [0x90, 70, 90])
        assert sent == []
    finally:
        driver.stop()


def test_removing_a_device_releases_its_held_notes(tmp_path):
    sent, driver, _, b = make(tmp_path)
    driver.set_input_zones([zone(1, device="b")])
    try:
        driver.process_device_message(b, [0x90, 60, 90])
        driver.unregister_device(b)
        assert sent == [[0x90, 60, 90], [0x80, 60, 0]]
    finally:
        driver.stop()
