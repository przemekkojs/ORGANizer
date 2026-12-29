"""The menu of a Floating Division or accessory switch, and choosing samples."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
import pytest  # noqa: E402
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QCheckBox, QListWidget, QMenu  # noqa: E402

import edition  # noqa: E402
from organizer.models import midi_control_id  # noqa: E402
from organizer.models.aux_registers import accessory_key, couple_key, stop_key  # noqa: E402
from organizer.models.sample_ref import SampleVoiceRef  # noqa: E402
from organizer.ui.dialogs import aux_sample_dialog  # noqa: E402
from organizer.ui.dialogs.aux_sample_dialog import AuxSampleDialog  # noqa: E402
from organizer.ui.panels import aux_menu  # noqa: E402
from tests.qt_support import dispose_window  # noqa: E402
from tests.sound.conftest import mini_library  # noqa: E402,F401
from tests.test_engine_panel import _make  # noqa: E402
from voicelib.percussion import PercussionStore  # noqa: E402
from voicelib.wav import write_wav24  # noqa: E402


@pytest.fixture(autouse=True)
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(tmp_path):
    made, midi, _lister = _make(tmp_path)
    made.organ_service.add_keyboard("Great", "Manual", "Device")
    yield made
    dispose_window(made, midi)


def _great(window):
    return window.organ_service.state.keyboards[0].object_id


def _sampler(window):
    window.organ_service.state.engine_mode = "sampler"


def _wav(tmp_path, name):
    path = tmp_path / name
    write_wav24(path, np.full(100, 0.5), 48000)
    return str(path)


def _actions(window, key):
    return aux_menu.aux_menu_actions(window, key)


def test_menu_items_in_synth_mode(window):
    bells = accessory_key("bells", _great(window))
    assert _actions(window, bells) == ["Assign MIDI..."]
    assert _actions(window, couple_key(_great(window))) == ["Assign MIDI..."]
    assert _actions(window, stop_key(257)) == ["Assign MIDI...", "Parameters..."]


def test_menu_items_in_sampler_mode(window):
    _sampler(window)
    bells = accessory_key("bells", _great(window))
    assert _actions(window, bells) == ["Assign MIDI...", "Samples..."]
    assert _actions(window, couple_key(_great(window))) == ["Assign MIDI..."]
    # A stop without a sample is synthesized, so it has parameters too.
    assert _actions(window, stop_key(257)) == [
        "Assign MIDI...", "Parameters...", "Sample voice..."]
    window.organ_service.set_voice_sample(257, SampleVoiceRef("lib", "a.voice"))
    assert _actions(window, stop_key(257)) == ["Assign MIDI...", "Sample voice..."]


def test_menu_items_follow_the_edition(window, monkeypatch):
    monkeypatch.setattr(edition, "VOICE_PARAMS", False)
    assert _actions(window, stop_key(257)) == ["Assign MIDI..."]
    monkeypatch.setattr(edition, "SAMPLER", False)
    _sampler(window)
    assert "Samples..." not in _actions(window, accessory_key("bells", _great(window)))


def _choose(window, monkeypatch, key, text):
    """Right-click a widget with the menu and pick ``text``."""
    widget = QCheckBox("switch")
    aux_menu.attach_aux_menu(window, widget, key)
    assert widget.contextMenuPolicy() == Qt.ContextMenuPolicy.CustomContextMenu
    seen = []

    class Picking(QMenu):  # a Shiboken method cannot be patched in place
        def exec(self, _position):
            seen.append(self.objectName())
            return next(a for a in self.actions() if a.text() == text)

    monkeypatch.setattr(aux_menu, "QMenu", Picking)
    widget.customContextMenuRequested.emit(QPoint(0, 0))
    assert seen == ["aux-menu"]


def test_the_menu_assigns_midi_to_the_switch(window, monkeypatch):
    opened = []
    monkeypatch.setattr(window, "_open_midi_assignment",
                        lambda control_id, name: opened.append((control_id, name)))
    key = accessory_key("bells", _great(window))
    _choose(window, monkeypatch, key, "Assign MIDI...")
    _choose(window, monkeypatch, stop_key(257), "Assign MIDI...")
    _choose(window, monkeypatch, couple_key(_great(window)), "Assign MIDI...")
    assert [name for _id, name in opened] == [
        "Tubular bells (Great)", "Chamade 8'", "Floating Division to Great"]
    assert opened[0][0] == midi_control_id("aux", key)


def test_the_menu_opens_the_voice_dialogs_of_a_stop(window, monkeypatch):
    _sampler(window)
    opened = []
    monkeypatch.setattr(window, "_open_synth_params", lambda v: opened.append(("params", v.voice_id)))
    monkeypatch.setattr(window, "_choose_sample_voice", lambda v: opened.append(("sample", v.voice_id)))
    _choose(window, monkeypatch, stop_key(257), "Parameters...")
    _choose(window, monkeypatch, stop_key(257), "Sample voice...")
    assert opened == [("params", 257), ("sample", 257)]


def test_the_parameters_of_a_stop_stay_open_over_a_refresh(window):
    window._open_synth_params(window.organ_service.state.voice(257))
    window._close_stale_synth_dialogs()
    assert 257 in window._synth_dialogs


def test_samples_stores_what_the_dialog_gives(window, monkeypatch):
    _sampler(window)
    monkeypatch.setattr(AuxSampleDialog, "exec", lambda self: (
        self._finish("bells-1a2b"), self.result())[1])
    _choose(window, monkeypatch, accessory_key("bells", _great(window)), "Samples...")
    assert window.organ_service.state.fixed_voices[267].percussion == "bells-1a2b"
    monkeypatch.setattr(AuxSampleDialog, "exec", lambda self: self.DialogCode.Rejected)
    _choose(window, monkeypatch, accessory_key("bells", _great(window)), "Samples...")
    assert window.organ_service.state.fixed_voices[267].percussion == "bells-1a2b"


def _dialog(tmp_path, voice_id=267, current=None, files=(), root=None):
    return AuxSampleDialog(root or tmp_path / "library", voice_id, current,
                           choose_files=lambda _parent: list(files))


def test_choosing_files_stores_a_set_id(tmp_path):
    dialog = _dialog(tmp_path, files=[_wav(tmp_path, "60.wav"), _wav(tmp_path, "c2.wav")])
    dialog.files_button.click()
    assert dialog.result() == dialog.DialogCode.Accepted
    ref = dialog.result_ref()
    assert sorted(PercussionStore(tmp_path / "library").files(ref)) == [60, 72]


def test_a_refused_file_shows_its_message_and_stores_nothing(tmp_path, monkeypatch):
    shown = []
    monkeypatch.setattr(aux_sample_dialog, "show_warning",
                        lambda _parent, _title, text: shown.append(text))
    dialog = _dialog(tmp_path, files=[_wav(tmp_path, "C4.wav")])
    dialog.files_button.click()
    assert shown and "C4.wav" in shown[0]
    assert dialog.result() != dialog.DialogCode.Accepted
    assert not (tmp_path / "library" / "percussion").exists()


def test_a_cancelled_file_choice_does_nothing(tmp_path):
    dialog = _dialog(tmp_path)
    dialog.files_button.click()
    assert dialog.result() != dialog.DialogCode.Accepted


def test_a_library_voice_can_be_chosen_or_the_sample_removed(tmp_path, mini_library):
    dialog = _dialog(tmp_path, root=mini_library.library.root)
    voices = dialog.findChild(QListWidget, "aux-sample-voices")
    assert voices.count() == len(mini_library.refs)
    assert not dialog.ok_button.isEnabled() and not dialog.remove_button.isEnabled()
    voices.setCurrentRow(0)
    dialog.ok_button.click()
    ref = dialog.result_ref()
    assert isinstance(ref, SampleVoiceRef)
    # The same voice chosen again keeps its voicing.
    voiced = SampleVoiceRef(ref.library_voice_id, ref.rel_path, -4.0)
    again = _dialog(tmp_path, current=voiced, root=mini_library.library.root)
    again.ok_button.click()
    assert again.result_ref() == voiced
    removing = _dialog(tmp_path, current=voiced, root=mini_library.library.root)
    removing.remove_button.click()
    assert removing.result() == removing.DialogCode.Accepted
    assert removing.result_ref() is None


def test_the_dialog_says_what_is_chosen(tmp_path):
    source = [_wav(tmp_path, "60.wav")]
    set_id = PercussionStore(tmp_path / "library").import_files("bells", source)
    assert "1 WAV file" in _dialog(tmp_path, current=set_id).current_label.text()
    assert "missing" in _dialog(tmp_path, current="bells-gone").current_label.text()
    assert "No sample" in _dialog(tmp_path).current_label.text()
