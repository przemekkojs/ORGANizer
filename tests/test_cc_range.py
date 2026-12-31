"""The CC range of a swell or Crescendo pedal."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

from midi.device import MidiDevice, MidiDeviceInfo  # noqa: E402
from organizer.models import OrganState  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.ui.dialogs.cc_calibration_dialog import CcCalibrationDialog  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402
from tests.test_console_tab import close, make_window  # noqa: E402


def device():
    return MidiDevice("Pedal", rtmidi_module=FakeRtMidi(["Pedal"]))


@pytest.mark.parametrize("raw, value", [(20, 0), (100, 127), (60, 64), (5, 0), (127, 127)])
def test_an_incoming_value_is_scaled_and_clamped(raw, value):
    pedal = device()
    pedal.cc_ranges = {11: (20, 100)}
    assert pedal.scale_input([0xB0, 11, raw]) == [0xB0, 11, value]


def test_other_messages_pass(tmp_path):
    pedal = device()
    pedal.cc_ranges = {11: (20, 100)}
    assert pedal.scale_input([0xB0, 7, 60]) == [0xB0, 7, 60]
    assert pedal.scale_input([0x90, 11, 60]) == [0x90, 11, 60]


def test_the_device_gets_its_own_range_back():
    pedal = device()
    pedal.cc_ranges = {11: (20, 100)}
    assert pedal.scale_output([0xB0, 11, 0]) == [0xB0, 11, 20]
    assert pedal.scale_output([0xB0, 11, 127]) == [0xB0, 11, 100]
    # A mirrored value comes back exactly, despite rounding.
    for value in range(128):
        raw = pedal.scale_output([0xB0, 11, value])
        assert pedal.scale_input(raw) == [0xB0, 11, value]


def test_the_range_is_stored_only_when_set(tmp_path):
    organ = OrganService(tmp_path / "organizer.json")
    swell = organ.add_controller("Swell", "Swell", "Pedal", cc=11)
    record = organ.state.to_dict()["swells"][0]
    assert "cc_min" not in record and "cc_max" not in record

    organ.update_controller("Swell", swell.object_id, cc_min=20, cc_max=100)
    again = OrganState.from_dict(organ.state.to_dict()).swells[0]
    assert (again.cc_min, again.cc_max) == (20, 100)


@pytest.mark.parametrize("low, high", [(100, 20), (50, 50), (-1, 100), (0, 128)])
def test_an_impossible_range_is_refused(tmp_path, low, high):
    organ = OrganService(tmp_path / "organizer.json")
    swell = organ.add_controller("Swell", "Swell", "Pedal", cc=11)
    with pytest.raises(ValueError):
        organ.update_controller("Swell", swell.object_id, cc_min=low, cc_max=high)
    assert (swell.cc_min, swell.cc_max) == (0, 127)


class Calibration:
    seen = None
    cancelled = False

    def cc_calibration(self):
        return self.seen

    def cancel_automatic_scan(self):
        self.cancelled = True


def test_the_dialog_accepts_only_a_wide_enough_range(tmp_path):
    window, _organ, midi = make_window(tmp_path)
    try:
        service = Calibration()
        dialog = CcCalibrationDialog("Swell", service, window)
        dialog.refresh()
        assert not dialog.ok_button.isEnabled()
        service.seen = ("Pedal", 11, 50, 60)
        dialog.refresh()
        assert not dialog.ok_button.isEnabled()
        service.seen = ("Pedal", 11, 20, 100)
        dialog.refresh()
        assert dialog.ok_button.isEnabled()
        dialog.ok_button.click()
        assert dialog.found == ("Pedal", 11, 20, 100)
        assert service.cancelled
    finally:
        close(window, midi)


def test_a_pedal_moves_its_swell_over_the_whole_range(tmp_path):
    def populate(organ):
        organ.add_controller("Swell", "Swell", "Device", cc=11)

    window, organ, midi = make_window(tmp_path, populate)
    try:
        midi._infos["Device"] = MidiDeviceInfo(
            device_id="Device", name="Device", input_name="Device", output_name=None,
            input_port=None, output_port=None)
        midi._register_assigned_devices()
        swell = organ.state.swells[0]
        organ.update_controller("Swell", swell.object_id, cc_min=20, cc_max=100)
        midi.poll_messages()  # hands the range to the device
        heard = []
        pedal = midi._devices["Device"]
        pedal.add_message_listener(heard.append)
        assert pedal.scale_input([0xB0, 11, 100]) == [0xB0, 11, 127]

        midi.start_cc_calibration()
        assert pedal.cc_ranges == {}  # a scan hears the raw values
    finally:
        midi.cancel_automatic_scan()
        close(window, midi)
