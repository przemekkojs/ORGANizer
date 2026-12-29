import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QDialog

from organizer.models import UNASSIGNED_DEVICE
from organizer.services.library_usage import profiles_using
from organizer.services.organ_service import OrganService
from organizer.ui.dialogs import library_dialog
from organizer.ui.dialogs.library_dialog import LibraryDialog
from tests.fakes import qt_app
from tests.voicelib.builders import make_mini_set
from voicelib.importer import ImportChoices, run_import
from voicelib.worker_protocol import CompassDone
from voicelib.library import Library
from voicelib.preview import build_preview
from voicelib.source import SampleSetSource
from organizer.models.sample_ref import SampleVoiceRef
from organizer.models.voice_types import VoiceType


@pytest.fixture
def imported(tmp_path):
    qt_app()
    made = make_mini_set(tmp_path / "mini")
    library = Library(tmp_path / "library")
    preview = build_preview(SampleSetSource.installed(made.root), made.definition)
    chosen = frozenset(v.stop_id for v in preview.voices if v.selected)
    report = run_import(preview, ImportChoices(chosen), library)
    return library, report


def organ_with_profile(tmp_path, ref, voice_name="Montre"):
    organ = OrganService(tmp_path / "organizer.json")
    organ.create_empty_profile("Uses it")
    keyboard = organ.add_keyboard("Great", "Manual", UNASSIGNED_DEVICE)
    voice = organ.add_voice(keyboard.object_id, voice_name, VoiceType.PRINCIPAL)
    organ.set_voice_sample(voice.voice_id, SampleVoiceRef(ref.voice_id, ref.rel_path))
    organ.save_profile()
    organ.create_empty_profile("Does not")
    organ.save_profile()
    return organ


def test_profiles_using_finds_names(tmp_path, imported):
    library, report = imported
    organ = organ_with_profile(tmp_path, report.voices[0], "Montre")
    found = profiles_using(organ.profile_store.directory, {report.voices[0].voice_id})
    assert found == {"Uses it": ["Montre"]}
    assert profiles_using(organ.profile_store.directory, {"nope"}) == {}
    (organ.profile_store.directory / "broken.json").write_text("{", encoding="utf-8")
    assert profiles_using(organ.profile_store.directory, {report.voices[0].voice_id})


def test_dialog_lists_imports(tmp_path, imported):
    library, report = imported
    dialog = LibraryDialog(library.root, tmp_path / "profiles")
    assert dialog.tree.topLevelItemCount() == 1
    item = dialog.tree.topLevelItem(0)
    assert item.text(1) == "Mini" and item.text(4) == str(len(report.voices))
    assert not dialog.delete_button.isEnabled()
    dialog.tree.setCurrentItem(item)
    assert dialog.delete_button.isEnabled()
    labels = [label for label, _ in dialog._extra_import_actions(dialog._selected())]
    assert labels == ["Extend compass...", "Remove generated pipes"]
    assert all(b.isEnabled() for b in dialog.extra_buttons)
    dialog.deleteLater()


def test_delete_warns_with_profile_names_and_deletes(tmp_path, imported, monkeypatch):
    library, report = imported
    organ = organ_with_profile(tmp_path, report.voices[0])
    texts = []
    monkeypatch.setattr(library_dialog, "confirm",
                        lambda parent, title, text, **k: texts.append(text) or True)
    dialog = LibraryDialog(library.root, organ.profile_store.directory)
    dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
    dialog.delete_button.click()
    assert "Uses it: Montre" in texts[0] and "will be silent" in texts[0]
    assert library.imports() == [] and dialog.tree.topLevelItemCount() == 0
    dialog.deleteLater()


def test_delete_without_users_says_so(tmp_path, imported, monkeypatch):
    library, _ = imported
    texts = []
    monkeypatch.setattr(library_dialog, "confirm",
                        lambda parent, title, text, **k: texts.append(text) or True)
    dialog = LibraryDialog(library.root, tmp_path / "profiles")
    dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
    dialog.delete_button.click()
    assert texts[0].endswith("No profile uses it.")
    dialog.deleteLater()


def test_delete_cancelled_keeps_the_import(tmp_path, imported, monkeypatch):
    library, _ = imported
    monkeypatch.setattr(library_dialog, "confirm", lambda *a, **k: False)
    dialog = LibraryDialog(library.root, tmp_path / "profiles")
    dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
    dialog.delete_button.click()
    assert len(library.imports()) == 1
    dialog.deleteLater()


class FakeJobSession(QObject):
    progress = Signal(object)
    import_done = Signal(object)
    preview_ready = Signal(object)
    compass_done = Signal(object)
    cancelled = Signal(int)
    failed = Signal(str, str)

    def __init__(self, parent=None, jobs=None, changed=("test:1:none",)):
        super().__init__(parent)
        self.jobs = jobs if jobs is not None else []
        self.changed = changed

    def compass_job(self, root, items):
        self.jobs.append((root, items))
        QTimer.singleShot(0, lambda: self.compass_done.emit(
            CompassDone(1, (), tuple(self.changed))))
        return 1

    def shutdown(self):
        pass


@pytest.fixture
def compass_library(tmp_path):
    from tests.voicelib.compass_lib import make_voice_library
    from voicelib.compass.extend import extend_voice

    qt_app()
    library = make_voice_library(tmp_path / "lib", keys=range(66, 90), seconds=1.2)
    return library, extend_voice


def test_remove_generated_asks_and_sends_a_job(tmp_path, compass_library, monkeypatch):
    library, extend_voice = compass_library
    asked, jobs, changed, shown = [], [], [], []
    monkeypatch.setattr(library_dialog, "show_message",
                        lambda parent, title, text, *a, **k: shown.append(text))
    monkeypatch.setattr(library_dialog, "confirm",
                        lambda parent, title, text, **k: asked.append(text) or True)
    dialog = LibraryDialog(
        library.root, tmp_path / "profiles",
        session_factory=lambda parent=None: FakeJobSession(parent, jobs),
        on_voices_changed=changed.append)
    dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
    dialog.extra_buttons[1].click()  # nothing generated yet: a message, no job
    assert jobs == [] and asked == [] and shown == ["This import has no generated pipes."]
    extend_voice(library, "imp/principal.voice")
    dialog.extra_buttons[1].click()
    assert "1 voice" in asked[0]
    assert jobs[0][1] == (("imp/principal.voice", False),)
    assert changed == [{"test:1:none"}]
    dialog.deleteLater()


def test_remove_generated_declined_sends_nothing(tmp_path, compass_library, monkeypatch):
    library, extend_voice = compass_library
    extend_voice(library, "imp/principal.voice")
    jobs = []
    monkeypatch.setattr(library_dialog, "confirm", lambda *a, **k: False)
    dialog = LibraryDialog(library.root, tmp_path / "profiles",
                           session_factory=lambda parent=None: FakeJobSession(parent, jobs))
    dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
    dialog.extra_buttons[1].click()
    assert jobs == []
    dialog.deleteLater()


def test_extend_compass_sends_a_job(tmp_path, compass_library, monkeypatch):
    library, _ = compass_library
    jobs = []
    def pick(self):
        self.table.item(0, 0).setCheckState(Qt.CheckState.Checked)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(library_dialog.CompassDialog, "exec", pick)
    dialog = LibraryDialog(library.root, tmp_path / "profiles",
                           session_factory=lambda parent=None: FakeJobSession(parent, jobs))
    dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
    dialog.extra_buttons[0].click()
    assert jobs[0][1] == (("imp/principal.voice", True),)
    dialog.deleteLater()


def test_changed_voice_in_active_profile_reloads_samples(tmp_path, monkeypatch):
    from tests.test_import_flow import main_window as make_window  # noqa: F401

    qt_app()
    from PySide6.QtWidgets import QApplication
    from organizer.services.midi_service import MidiService
    from organizer.ui.main_window import MainWindow
    from organizer.ui.theming.settings import UiSettings
    from tests.fakes import FakeRtMidi
    from tests.qt_support import dispose_window

    organ = organ_with_profile(tmp_path, SimpleNamespace(voice_id="test:1:none",
                                                      rel_path="imp/principal.voice"))
    midi = MidiService(organ, rtmidi_module=FakeRtMidi(["Keys"]))
    window = MainWindow(organ, midi, ui_settings=UiSettings(tmp_path / "ui.json"))
    try:
        calls = []
        monkeypatch.setattr(window.sound_service, "reload_samples", lambda: calls.append(1))
        organ.load_profile(next(p["profile_id"] for p in organ.profile_store.list_profiles()
                                if p["name"] == "Uses it"))
        window._library_voices_changed({"other"})
        assert calls == []
        window._library_voices_changed({"test:1:none"})
        assert calls == [1]
    finally:
        dispose_window(window, midi)


# -- reverbs ---------------------------------------------------------------

def _wav(path, frames=4800, rate=48000):
    import numpy as np
    from tests.voicelib.builders import write_wav
    return write_wav(path, (np.arange(frames) % 11 / 30.0).tolist(), sample_rate=rate)


def _dialog(tmp_path, **kw):
    qt_app()
    return LibraryDialog(tmp_path / "lib", tmp_path / "profiles", **kw)


def test_reverb_list_add_remove_and_callbacks(tmp_path, monkeypatch):
    changed = []
    dialog = _dialog(tmp_path, on_reverbs_changed=lambda: changed.append(1))
    assert dialog.reverb_list.count() == 0
    assert not dialog.remove_reverb_button.isEnabled()
    dialog.add_reverb_files([_wav(tmp_path / "Hall.wav"), _wav(tmp_path / "Crypt.wav", rate=44100)])
    assert [dialog.reverb_list.item(i).text().split("  (")[0]
            for i in range(dialog.reverb_list.count())] == ["Crypt", "Hall"]
    assert changed == [1]
    dialog.reverb_list.setCurrentRow(0)
    assert dialog.remove_reverb_button.isEnabled()
    monkeypatch.setattr(library_dialog, "confirm", lambda *a, **k: True)
    dialog.remove_reverb_button.click()
    assert dialog.reverb_list.count() == 1 and changed == [1, 1]
    dialog.deleteLater()


def test_unusable_impulses_are_reported_and_the_rest_imported(tmp_path, monkeypatch):
    shown = []
    monkeypatch.setattr(library_dialog, "show_message", lambda *a, **k: shown.append(a))
    changed = []
    dialog = _dialog(tmp_path, on_reverbs_changed=lambda: changed.append(1))
    junk = tmp_path / "junk.wav"
    junk.write_bytes(b"nope")
    dialog.add_reverb_files([junk, _wav(tmp_path / "Hall.wav")])
    assert dialog.reverb_list.count() == 1 and changed == [1]
    assert shown and "junk.wav" in shown[0][2]
    dialog.deleteLater()


def test_declining_the_removal_keeps_the_reverb(tmp_path, monkeypatch):
    dialog = _dialog(tmp_path)
    dialog.add_reverb_files([_wav(tmp_path / "Hall.wav")])
    dialog.reverb_list.setCurrentRow(0)
    monkeypatch.setattr(library_dialog, "confirm", lambda *a, **k: False)
    dialog.remove_reverb_button.click()
    assert dialog.reverb_list.count() == 1
    dialog.deleteLater()


def test_profiles_using_finds_the_samples_of_the_section(tmp_path, imported):
    library, report = imported
    organ = organ_with_profile(tmp_path, report.voices[0], "Montre")
    found_voice = report.voices[0]
    ref = SampleVoiceRef(found_voice.voice_id, found_voice.rel_path)
    organ.load_profile(next(p["profile_id"] for p in organ.profile_store.list_profiles()
                            if p["name"] == "Uses it"))
    organ.set_accessory_sample("celesta", ref)
    organ.set_voice_sample(257, ref)
    organ.save_profile()
    found = profiles_using(organ.profile_store.directory, {found_voice.voice_id})
    assert sorted(found["Uses it"]) == ["Celesta", "Chamade", "Montre"]
