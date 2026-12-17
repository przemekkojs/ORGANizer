from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal

from organizer.services.import_sources import (
    HAUPTWERK_ROOT_ENV, candidate_roots, is_hauptwerk_root, normalize_root)
from organizer.ui.dialogs.import_source_dialog import ImportSourceDialog
from organizer.ui.theming.settings import UiSettings
from tests.fakes import qt_app
from voicelib import features
from voicelib.source import DefinitionEntry
from voicelib.worker_protocol import ImportSourceSpec, SourceOpened


def make_root(base: Path, *parts) -> Path:
    root = base.joinpath(*parts)
    (root / "OrganDefinitions").mkdir(parents=True)
    return root


def test_normalize_accepts_root_and_parent(tmp_path):
    root = make_root(tmp_path, "HauptwerkSampleSetsAndComponents")
    assert is_hauptwerk_root(root)
    assert normalize_root(root) == root
    assert normalize_root(tmp_path) == root
    assert normalize_root(tmp_path / "nowhere") is None


def test_candidates_put_the_remembered_root_first_and_dedupe(tmp_path, monkeypatch):
    remembered = make_root(tmp_path, "mine")
    env = make_root(tmp_path, "env")
    drive = tmp_path / "drive"
    found = make_root(drive, "Hauptwerk", "HauptwerkSampleSetsAndComponents")
    monkeypatch.setenv(HAUPTWERK_ROOT_ENV, str(env))
    roots = candidate_roots(str(remembered), [str(drive)])
    assert roots == [remembered, env, found]
    assert candidate_roots(str(found), [str(drive)]) == [found, env]


def test_candidates_skip_folders_without_definitions(tmp_path, monkeypatch):
    monkeypatch.delenv(HAUPTWERK_ROOT_ENV, raising=False)
    (tmp_path / "plain").mkdir()
    assert candidate_roots(str(tmp_path / "plain"), [str(tmp_path / "empty")]) == []


class FakeSession(QObject):
    source_opened = Signal(object)
    failed = Signal(str, str)

    def __init__(self):
        super().__init__()
        self.opened = []

    def open_source(self, spec):
        self.opened.append(spec)
        return len(self.opened)


def entry(name, version="3", missing=()):
    return DefinitionEntry(Path(f"{name}.Organ_Hauptwerk_xml"), name, "1", "Sup", version,
                           {i: "pkg" for i in missing}, tuple(missing))


def dialog_for(tmp_path, **kwargs):
    qt_app()
    root = make_root(tmp_path, "HauptwerkSampleSetsAndComponents")
    settings = UiSettings(tmp_path / "ui.json")
    session = FakeSession()
    return ImportSourceDialog(session, settings, roots=[root], **kwargs), session, settings, root


def test_dialog_lists_definitions_and_disables_broken_ones(tmp_path):
    dialog, session, settings, root = dialog_for(tmp_path)
    assert session.opened == [ImportSourceSpec("installed", str(root))]
    session.source_opened.emit(SourceOpened(1, (
        entry("Good"), entry("Bad", "error"), entry("Partial", missing=(7,)))))
    items = [dialog.definitions.item(i) for i in range(3)]
    assert [bool(i.flags() & Qt.ItemFlag.ItemIsEnabled) for i in items] == [True, False, False]
    assert "000007" in items[2].toolTip()
    assert not dialog.next_button.isEnabled()
    dialog.definitions.setCurrentRow(0)
    assert dialog.next_button.isEnabled()
    dialog.next_button.click()
    spec, path = dialog.result_spec()
    assert spec == ImportSourceSpec("installed", str(root)) and path.endswith("Good.Organ_Hauptwerk_xml")
    dialog.deleteLater()


def test_dialog_ignores_a_stale_reply_and_shows_source_errors(tmp_path):
    dialog, session, _, _ = dialog_for(tmp_path)
    session.source_opened.emit(SourceOpened(99, (entry("Old"),)))
    assert dialog.definitions.count() == 0
    session.failed.emit("source", "Folder not found")
    assert dialog.error_label.text() == "Folder not found"
    dialog.deleteLater()


def test_dialog_remembers_the_chosen_root(tmp_path):
    dialog, session, settings, root = dialog_for(tmp_path)
    assert UiSettings(tmp_path / "ui.json").import_source_root == str(root)
    other = make_root(tmp_path, "other")
    dialog._pick_folder = lambda: str(other)
    dialog._browse()
    assert UiSettings(tmp_path / "ui.json").import_source_root == str(other)
    assert dialog.roots_list.item(dialog.roots_list.count() - 1).text() == "Browse for a folder..."
    dialog.deleteLater()


def test_archive_entry_hidden_until_the_feature_exists(tmp_path, monkeypatch):
    dialog, *_ = dialog_for(tmp_path)
    texts = [dialog.roots_list.item(i).text() for i in range(dialog.roots_list.count())]
    assert "ZIP archives..." not in texts
    assert dialog.hint.text().startswith("RAR archives: unpack them first")
    monkeypatch.setattr(features, "ARCHIVES", True)
    dialog2, *_ = dialog_for(tmp_path / "b")
    texts = [dialog2.roots_list.item(i).text() for i in range(dialog2.roots_list.count())]
    assert texts[-2:] == ["ZIP archives...", "Browse for a folder..."]
    dialog.deleteLater()
    dialog2.deleteLater()
