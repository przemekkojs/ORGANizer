"""The Crescendo always exists and needs no MIDI device."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QPushButton  # noqa: E402

from organizer.models import UNASSIGNED_DEVICE, OrganState  # noqa: E402
from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402
from tests.test_console_tab import close, make_window  # noqa: E402


def test_ensure_crescendo_creates_one_and_is_idempotent():
    state = OrganState()
    assert state.crescendo is None
    state.ensure_crescendo()
    first = state.crescendo
    assert first is not None
    assert (first.name, first.device_id, first.cc) == ("Crescendo", "", 11)
    state.ensure_crescendo()
    assert state.crescendo is first


def test_loaded_and_new_profiles_have_an_unassigned_crescendo(tmp_path):
    assert OrganState.from_dict({}).crescendo.device_id == ""
    organ = OrganService(tmp_path / "organizer.json")
    organ.create_empty_profile("P")
    assert organ.state.crescendo is not None
    assert organ.state.crescendo.device_id == ""
    crescendo_id = organ.state.crescendo.object_id
    again = OrganState.from_dict(organ.state.to_dict())
    assert again.crescendo.object_id == crescendo_id


def test_crescendo_may_be_unassigned_but_combinations_may_not(tmp_path):
    organ = OrganService(tmp_path / "organizer.json")
    organ.create_empty_profile("P")
    crescendo = organ.state.crescendo
    organ.update_controller("Crescendo", crescendo.object_id, device_id="great")
    organ.update_controller("Crescendo", crescendo.object_id, device_id=UNASSIGNED_DEVICE)
    assert organ.state.crescendo.device_id == ""
    with pytest.raises(ValueError):
        organ.add_controller("Combinations", "C", UNASSIGNED_DEVICE, 1)


def test_add_controller_crescendo_configures_the_existing_one(tmp_path):
    organ = OrganService(tmp_path / "organizer.json")
    organ.create_empty_profile("P")
    existing = organ.state.crescendo
    configured = organ.add_controller("Crescendo", "Roller", "pedal", 12)
    assert configured is existing
    assert (existing.name, existing.device_id, existing.cc) == ("Roller", "pedal", 12)


def test_the_crescendo_cannot_be_removed(tmp_path):
    organ = OrganService(tmp_path / "organizer.json")
    organ.create_empty_profile("P")
    with pytest.raises(ValueError):
        organ.remove_controller("Crescendo", organ.state.crescendo.object_id)
    assert organ.state.crescendo is not None


def test_value_of_an_unassigned_crescendo_applies_model_only(tmp_path):
    organ = OrganService(tmp_path / "organizer.json")
    organ.create_empty_profile("P")
    organ.add_keyboard("Great", "Manual", "great")
    organ.add_crescendo_stage()
    organ.set_value("Crescendo", organ.state.crescendo.object_id, 64)
    assert organ.state.crescendo.value == 64


def test_midi_service_never_sees_the_empty_crescendo_device(tmp_path):
    organ = OrganService(tmp_path / "organizer.json")
    organ.create_empty_profile("P")
    service = MidiService(organ, rtmidi_module=FakeRtMidi(["Keys"]))
    errors = []
    service.error_occurred.connect(errors.append)
    try:
        assert service._assigned_device_ids() == set()
        assert service._cc_controller_device_ids() == set()
        service._endpoints._register_assigned_devices()
        assert "" not in {d.device_id for d in service.driver.devices}
        assert errors == []
    finally:
        service.shutdown()


@pytest.fixture
def window_env(tmp_path):
    window, organ, midi = make_window(tmp_path, lambda o: o.add_keyboard("Great", "Manual", "great"))
    window.resize(1200, 800)
    window.show()
    window.tab_widget.setCurrentIndex(
        next(i for i in range(window.tab_widget.count())
             if window.tab_widget.tabText(i) == "Crescendo")
    )
    QApplication.processEvents()
    yield window, organ, midi
    close(window, midi)


def test_crescendo_tab_shows_the_whole_panel_without_add_button(window_env):
    window, organ, _ = window_env
    assert "Crescendo" not in window._add_buttons
    assert window.crescendo_matrix is not None
    device = window.findChildren(QComboBox, "controller-device")[-1]
    assert device.currentData() == ""
    assert device.itemText(device.currentIndex()) == "(no device)"
    texts = [b.text() for b in window.crescendo_section.findChildren(QPushButton)]
    assert "Remove" not in texts and "Rename" in texts
    assert [t for t in texts if t.startswith("Add Crescendo")] == []
    assert window.findChildren(QCheckBox, "controller-active")
