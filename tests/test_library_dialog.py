import json

import pytest

from organizer.models import UNASSIGNED_DEVICE
from organizer.services.library_usage import profiles_using
from organizer.services.organ_service import OrganService
from organizer.ui.dialogs import library_dialog
from organizer.ui.dialogs.library_dialog import LibraryDialog
from tests.fakes import qt_app
from tests.voicelib.builders import make_mini_set
from voicelib.importer import ImportChoices, run_import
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
    assert dialog._extra_import_actions(dialog._selected()) == []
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
