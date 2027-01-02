"""Locked instruments: the definition cannot be changed, playing still works."""
import os
from dataclasses import replace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QComboBox, QPushButton, QSlider, QWidget  # noqa: E402

from organizer.models import OrganState  # noqa: E402
from organizer.services import templates  # noqa: E402
from organizer.services.organ_components.locking import ProfileLockedError  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from tests.test_console_tab import close, make_window  # noqa: E402


def _build(organ):
    keyboard = organ.add_keyboard("Great", "Manual", "")
    voice = organ.add_voice(keyboard.object_id, "Principal")
    swell = organ.add_controller("Swell", "Swell", "")
    organ.set_keyboard_swell(keyboard.object_id, swell.object_id)
    return keyboard.object_id, voice.voice_id, swell.object_id


@pytest.fixture
def locked(tmp_path):
    organ = OrganService(tmp_path / "organizer.json")
    organ.create_empty_profile("Locked")
    ids = _build(organ)
    organ.state.locked = True
    return organ, *ids


CALLS = {
    "add_keyboard": lambda o, k, v, s: o.add_keyboard("Choir", "Manual", ""),
    "remove_keyboard": lambda o, k, v, s: o.remove_keyboard(k),
    "rename_keyboard": lambda o, k, v, s: o.rename_keyboard(k, "x"),
    "set_keyboard_position": lambda o, k, v, s: o.set_keyboard_position(k, "depth", "positiv"),
    "set_keyboard_options": lambda o, k, v, s: o.set_keyboard_options(k, no_cis=True),
    "set_manual_rank": lambda o, k, v, s: o.set_manual_rank(k, 1),
    "set_keyboard_split": lambda o, k, v, s: o.set_keyboard_split(k, enabled=True),
    "set_voice_range": lambda o, k, v, s: o.set_voice_range(k, v, "bass"),
    "set_keyboard_swell": lambda o, k, v, s: o.set_keyboard_swell(k, None),
    "set_swell_shape": lambda o, k, v, s: o.set_swell_shape(s, depth_db=20.0),
    "set_reverb": lambda o, k, v, s: o.set_reverb("none", 50, 50),
    "set_floating_enabled": lambda o, k, v, s: o.set_floating_enabled(False),
    "add_voice": lambda o, k, v, s: o.add_voice(k, "Flute"),
    "assign_voice": lambda o, k, v, s: o.assign_voice(k, v),
    "remove_voice": lambda o, k, v, s: o.remove_voice(k, v),
    "remove_voices": lambda o, k, v, s: o.remove_voices(k),
    "update_voice": lambda o, k, v, s: o.update_voice(v, name="x"),
    "set_voice_synth": lambda o, k, v, s: o.set_voice_synth(v, {}),
    "set_voice_ranks": lambda o, k, v, s: o.set_voice_ranks(v, (), False),
    "apply_voice_fit": lambda o, k, v, s: o.apply_voice_fit(v, [0.0] * 32, {}, "x"),
    "remove_voice_fit": lambda o, k, v, s: o.remove_voice_fit(v),
    "set_voice_width": lambda o, k, v, s: o.set_voice_width(v, 10),
    "auto_width": lambda o, k, v, s: o.auto_width(),
    "set_voice_sample": lambda o, k, v, s: o.set_voice_sample(v, None),
    "set_voice_noise_role": lambda o, k, v, s: o.set_voice_noise_role(v, "blower"),
    "set_voice_synthesized": lambda o, k, v, s: o.set_voice_synthesized(v, True),
    "set_accessory_sample": lambda o, k, v, s: o.set_accessory_sample("glocken", None),
    "set_tremolo_rate": lambda o, k, v, s: o.set_tremolo_rate(k, 5.0),
    "set_tremolo_depth": lambda o, k, v, s: o.set_tremolo_depth(k, 10.0),
    "import_configuration": lambda o, k, v, s: o.import_configuration("nothing.json"),
    "add_swell": lambda o, k, v, s: o.add_controller("Swell", "B", ""),
    "remove_swell": lambda o, k, v, s: o.remove_controller("Swell", s),
    "rename_swell": lambda o, k, v, s: o.update_controller("Swell", s, name="x"),
}


@pytest.mark.parametrize("name", list(CALLS))
def test_definition_changes_are_refused(locked, name):
    organ, keyboard, voice, swell = locked
    before = organ.state.to_dict()
    with pytest.raises(ProfileLockedError, match="locked and cannot be changed"):
        CALLS[name](organ, keyboard, voice, swell)
    assert organ.state.to_dict() == before


def test_playing_and_devices_still_work(locked):
    organ, keyboard, voice, swell = locked
    organ.assign_keyboard(keyboard, "device", 3)
    organ.update_controller("Swell", swell, device_id="device", cc=20)
    general = organ.create_general("G")
    organ.set_general_voice_state(general.general_id, voice, True)
    organ.set_general_active(general.general_id, True)
    organ.save_combination(1)
    organ.add_crescendo_stage()
    organ.set_tuning(415.0, "equal")
    assert organ.state.keyboards[0].device_id == "device"
    assert 1 in organ.state.combination_presets
    assert organ.state.locked


def test_locked_is_saved_and_not_carried_to_the_next_profile(tmp_path):
    organ = OrganService(tmp_path / "organizer.json")
    plain = organ.create_empty_profile("Plain")
    plan = replace(templates.load_templates()[0].plan(), locked=True)
    locked_id = organ.create_profile_from_plan("Locked", plan)
    assert organ.state.locked

    assert OrganService(tmp_path / "organizer.json").state.locked
    organ.load_profile(plain)
    assert not organ.state.locked
    organ.add_keyboard("Great", "Manual", "")
    organ.load_profile(locked_id)
    assert organ.state.locked


def test_the_key_is_written_only_when_locked():
    assert "locked" not in OrganState().to_dict()
    assert OrganState.from_dict({"locked": True}).to_dict()["locked"] is True
    assert OrganState.from_dict({"locked": "yes"}).locked is False


def test_template_reads_locked_and_shipped_ones_are_too():
    data = {"name": "T", "keyboards": [], "locked": True}
    assert templates._template(data).plan().locked
    assert all(t.plan().locked for t in templates.load_templates())


def _newest(window, kind, name):
    # Re-rendered widgets are deleted later: the newest one is the live one.
    return window.findChildren(kind, name)[-1]


@pytest.mark.parametrize("is_locked", [False, True])
def test_controls_are_disabled(tmp_path, is_locked):
    ids = []

    def populate(organ):
        ids.extend(_build(organ))
        organ.state.locked = is_locked

    window, organ, midi = make_window(tmp_path, populate)
    try:
        window._render_all()
        _keyboard, voice, _swell = ids
        assert window.findChild(QWidget, "profile-locked").isHidden() is not is_locked
        assert window._add_buttons["Organ Keyboards"].isEnabled() is not is_locked
        assert window._add_buttons["Swell"].isEnabled() is not is_locked
        for kind, name in (
                (QComboBox, "keyboard-swell"),
                (QComboBox, "keyboard-position-depth"),
                (QComboBox, "keyboard-key-low"),
                (QPushButton, "keyboard-range-scan"),
                (QSlider, f"voice-width-{voice}"),
                (QPushButton, "voices-auto-width"),
                (QSlider, "swell-depth"),
                (QComboBox, "swell-shape"),
                (QComboBox, "engine-reverb"),
                (QSlider, "engine-reverb-room")):
            assert _newest(window, kind, name).isEnabled() is not is_locked, name
        assert _newest(window, QPushButton, "keyboard-inputs").isEnabled()
    finally:
        close(window, midi)
