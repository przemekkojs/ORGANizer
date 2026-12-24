"""Tremolo context menu and the live Parameters dialog."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QSlider  # noqa: E402

from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.ui.dialogs.tremolo_params_dialog import TremoloParamsDialog  # noqa: E402
from organizer.ui.main_window import MainWindow  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402
from tests.qt_support import dispose_window  # noqa: E402


@pytest.fixture
def env(tmp_path):
    QApplication.instance() or QApplication([])
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(
        organ, rtmidi_module=FakeRtMidi(["Device", "ORGANizer-Input", "ORGANizer-Output"]))
    organ.create_empty_profile("Trem")
    keyboard = organ.add_keyboard("Great", "Manual", "great")
    window = MainWindow(organ, midi)
    window._message_timer.stop()
    sends = []
    window.sound_service.sync_modulation = lambda: sends.append(
        (organ.state.tremolos[keyboard.object_id].rate_hz,
         organ.state.tremolos[keyboard.object_id].depth_cents))
    yield window, organ, keyboard, sends
    dispose_window(window, midi)


def _slider(dialog, name):
    return dialog.findChild(QSlider, f"tremolo-{name}")


def _texts(dialog):
    return [label.text() for label in dialog.findChildren(QLabel)]


def test_menu_offers_parameters_only_with_the_built_in_engine(env):
    window, organ, kb, _sends = env
    for mode, expected in (("off", ["Assign MIDI..."]),
                           ("synth", ["Assign MIDI...", "Parameters..."]),
                           ("sampler", ["Assign MIDI...", "Parameters..."])):
        organ.state.engine_mode = mode
        assert window._tremolo_menu_actions(kb.object_id) == expected


def test_dialog_shows_defaults_without_storing_them(env):
    window, organ, kb, sends = env
    dialog = TremoloParamsDialog(kb, organ, window.sound_service, window)
    assert dialog.windowTitle() == "Tremolo: Great"
    assert _slider(dialog, "rate").value() == 56
    assert _slider(dialog, "depth").value() == 10
    assert {"5.6 Hz", "10 ct"} <= set(_texts(dialog))
    tremolo = organ.state.tremolos[kb.object_id]
    assert (tremolo.rate_hz, tremolo.depth_cents, sends) == (None, None, [])


def test_an_imported_rate_off_the_grid_is_not_rewritten(env):
    window, organ, kb, _sends = env
    organ.set_tremolo_rate(kb.object_id, 4.33)
    dialog = TremoloParamsDialog(kb, organ, window.sound_service, window)
    assert _slider(dialog, "rate").value() == 43
    assert organ.state.tremolos[kb.object_id].rate_hz == 4.33


def test_sliders_store_only_what_was_touched_and_reset_clears_both(env):
    window, organ, kb, sends = env
    dialog = TremoloParamsDialog(kb, organ, window.sound_service, window)
    _slider(dialog, "depth").setValue(40)
    tremolo = organ.state.tremolos[kb.object_id]
    assert (tremolo.rate_hz, tremolo.depth_cents) == (None, 40.0)
    assert "40 ct" in _texts(dialog)
    _slider(dialog, "rate").setValue(70)
    assert tremolo.rate_hz == 7.0
    assert "7.0 Hz" in _texts(dialog)
    dialog.findChild(QPushButton, "tremolo-reset").click()
    assert (tremolo.rate_hz, tremolo.depth_cents) == (None, None)
    assert _slider(dialog, "rate").value() == 56
    assert _slider(dialog, "depth").value() == 10
    # Each change is heard at once, the reset included.
    assert sends == [(None, 40.0), (7.0, 40.0), (None, None)]


def test_a_second_request_reuses_the_open_dialog(env):
    window, organ, kb, _sends = env
    window._open_tremolo_params(kb.object_id)
    first = window._tremolo_dialogs[kb.object_id]
    window._open_tremolo_params(kb.object_id)
    assert window._tremolo_dialogs == {kb.object_id: first}
    first.close()
    assert window._tremolo_dialogs == {}


def test_dialog_closes_when_its_keyboard_is_removed(env):
    window, organ, kb, _sends = env
    organ.state.engine_mode = "synth"
    window._open_tremolo_params(kb.object_id)
    dialog = window._tremolo_dialogs[kb.object_id]
    organ.remove_keyboard(kb.object_id)
    _slider(dialog, "depth").setValue(40)  # before the refresh: no write, no error
    window._close_stale_tremolo_dialogs()
    assert window._tremolo_dialogs == {}
    assert not dialog.isVisible()


def test_dialog_closes_when_another_profile_is_loaded(env):
    window, organ, kb, _sends = env
    organ.save_profile()
    profile_id = organ.active_profile_id
    organ.create_empty_profile("Other")
    organ.load_profile(profile_id)
    window._render_all()
    window._open_tremolo_params(kb.object_id)
    dialog = window._tremolo_dialogs[kb.object_id]
    organ.load_profile(profile_id)  # the same keyboard id, another state
    _slider(dialog, "depth").setValue(40)
    assert organ.state.tremolos[kb.object_id].depth_cents is None
    window._render_all()
    assert window._tremolo_dialogs == {}
