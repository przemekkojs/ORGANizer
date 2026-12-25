"""The sample library: its imports and a profile-aware delete."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import edition
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QLabel, QListWidget, QListWidgetItem, QPushButton, QTreeWidget,
    QTreeWidgetItem, QWidget)

from organizer.services.library_usage import profiles_using
from organizer.ui.dialogs.base_dialog import BaseDialog
from organizer.ui.dialogs.messages import confirm, show_error, show_message
from voicelib.library import ImportInfo, Library
from voicelib.reverbs import ReverbImportError, ReverbLibrary

if edition.library():
    from organizer.services.import_session import ImportSession
if edition.SAMPLER:  # only compass extension runs jobs from here
    from voicelib import features
    from organizer.ui.dialogs.compass_dialog import CompassDialog, CompassRow
    from organizer.ui.dialogs.import_progress_dialog import ImportProgressDialog
    from voicelib.compass.targets import is_extended, missing_real_keys

_GIB = 2 ** 30
_EXTRA_LABELS = ("Extend compass...", "Remove generated pipes")
_COLUMNS = ("Import", "Organ", "Perspective", "Created", "Voices", "Size")


def _compass() -> bool:
    """Extending a compass generates sample pipes."""
    return edition.SAMPLER and features.COMPASS_EXTENSION


class LibraryDialog(BaseDialog):
    def __init__(self, library_root: Path, profile_directory: Path,
                 parent: QWidget | None = None, *,
                 session_factory: Callable[..., ImportSession] | None = None,
                 on_voices_changed: Callable[[set[str]], None] | None = None,
                 on_reverbs_changed: Callable[[], None] | None = None) -> None:
        super().__init__("Sample library", parent)
        self._session_factory = session_factory
        self._on_voices_changed = on_voices_changed
        self._on_reverbs_changed = on_reverbs_changed
        self.setMinimumWidth(720)
        self._library = Library(Path(library_root))
        self._profile_directory = Path(profile_directory)
        self._infos: dict[str, ImportInfo] = {}
        path = QLabel(str(library_root), self.surface)
        path.setObjectName("library-path")
        self.content_layout.addWidget(path)
        # The voice part: there only when something can use a library voice.
        self.tree = None
        if edition.library():
            self.tree = QTreeWidget(self.surface)
            self.tree.setObjectName("library-imports")
            self.tree.setHeaderLabels(list(_COLUMNS))
            self.tree.setRootIsDecorated(False)
            self.content_layout.addWidget(self.tree)
        self._reverbs = ReverbLibrary(Path(library_root))
        reverb_title = QLabel("Reverbs (WAV impulses)", self.surface)
        self.content_layout.addWidget(reverb_title)
        self.reverb_list = QListWidget(self.surface)
        self.reverb_list.setObjectName("library-reverbs")
        self.reverb_list.setMaximumHeight(110)
        self.content_layout.addWidget(self.reverb_list)
        self.add_reverb_button = self.add_button("Add reverb...", "default")
        self.add_reverb_button.setObjectName("library-add-reverb")
        self.remove_reverb_button = self.add_button("Remove reverb...", "destructive")
        self.remove_reverb_button.setObjectName("library-remove-reverb")
        self.add_reverb_button.clicked.connect(self._choose_reverb_files)
        self.remove_reverb_button.clicked.connect(self._remove_reverb)
        self.reverb_list.currentItemChanged.connect(lambda *_: self._update_buttons())
        self.extra_buttons: list[QPushButton] = []
        for index in range(len(_EXTRA_LABELS) if _compass() else 0):
            button = self.add_button(_EXTRA_LABELS[index], "default")
            button.clicked.connect(lambda _=False, i=index: self._run_extra(i))
            self.extra_buttons.append(button)
        self.delete_button = None
        if edition.library():
            self.delete_button = self.add_button("Delete import...", "destructive")
            self.delete_button.clicked.connect(self._delete)
        self.open_button = self.add_button("Open folder", "default")
        self.close_action = self.add_button(
            "Close", "default", result=QDialog.DialogCode.Rejected, default=True)
        self.open_button.clicked.connect(self._open_folder)
        if self.tree is not None:
            self.tree.currentItemChanged.connect(lambda *_: self._update_buttons())
        self.reload()

    def reload(self) -> None:
        if self.tree is not None:
            self._reload_imports()
        self.reload_reverbs()
        self._update_buttons()

    def _reload_imports(self) -> None:
        self.tree.clear()
        self._infos = {}
        for info in self._library.imports():
            manifest = info.manifest
            size = sum(manifest.files.values())
            item = QTreeWidgetItem([
                manifest.name, manifest.organ, manifest.perspective or "-",
                manifest.created, str(len(manifest.voices)), f"{size / _GIB:.2f} GB"])
            item.setData(0, 256, info.folder)
            self.tree.addTopLevelItem(item)
            self._infos[info.folder] = info

    def reload_reverbs(self) -> None:
        self.reverb_list.clear()
        for reverb in self._reverbs.reverbs():
            seconds = reverb.frames / reverb.sample_rate
            rt60 = f", RT60 {reverb.meta.rt60_ms / 1000:.1f} s" if reverb.meta.rt60_ms else ""
            kind = "stereo" if reverb.channels == 2 else "mono"
            item = QListWidgetItem(f"{reverb.name}  ({seconds:.1f} s, {kind}{rt60})")
            item.setData(256, reverb.id)
            self.reverb_list.addItem(item)

    def _choose_reverb_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self, "Add reverb impulses", "", "WAV impulses (*.wav)")
        if files:
            self.add_reverb_files([Path(f) for f in files])

    def add_reverb_files(self, files: list[Path]) -> None:
        """Import WAV impulses; the ones that cannot be used are listed together."""
        problems = []
        added = 0
        for file in files:
            try:
                self._reverbs.import_wav(file)
                added += 1
            except (ReverbImportError, OSError) as error:
                problems.append(str(error))
        self.reload_reverbs()
        if added and self._on_reverbs_changed is not None:
            self._on_reverbs_changed()
        if problems:
            show_message(self, "Add reverb", "Not imported:\n" + "\n".join(problems), "warning")

    def _remove_reverb(self) -> None:
        item = self.reverb_list.currentItem()
        if item is None:
            return
        reverb_id = item.data(256)
        if not confirm(self, "Remove reverb",
                       f"Remove {item.text().split('  (')[0]} from the library? Profiles "
                       "that use it will play without reverb.",
                       destructive=True, confirm_text="Remove"):
            return
        try:
            self._reverbs.remove(reverb_id)
        except OSError as error:
            show_error(self, "Remove reverb", str(error))
        self.reload_reverbs()
        if self._on_reverbs_changed is not None:
            self._on_reverbs_changed()

    def _selected(self) -> ImportInfo | None:
        item = self.tree.currentItem() if self.tree is not None else None
        return self._infos.get(item.data(0, 256)) if item is not None else None

    def _update_buttons(self) -> None:
        if self.delete_button is not None:
            self.delete_button.setEnabled(self._selected() is not None)
        self.remove_reverb_button.setEnabled(self.reverb_list.currentItem() is not None)
        for button in self.extra_buttons:
            button.setEnabled(self._selected() is not None)

    def _extra_import_actions(self, info: ImportInfo) -> list[tuple[str, Callable[[], None]]]:
        if not _compass():
            return []
        return [(_EXTRA_LABELS[0], lambda: self._extend_compass(info)),
                (_EXTRA_LABELS[1], lambda: self._remove_generated(info))]

    def _run_extra(self, index: int) -> None:
        info = self._selected()
        if info is not None:
            self._extra_import_actions(info)[index][1]()

    def _voice_paths(self, info: ImportInfo) -> list[tuple[str, object]]:
        found = []
        for file in info.manifest.voices:
            rel_path = f"{info.folder}/{file}"
            try:
                found.append((rel_path, self._library.load_voice(rel_path)))
            except Exception:  # noqa: BLE001 - a broken voice file is skipped
                continue
        return found

    def _extend_compass(self, info: ImportInfo) -> None:
        rows = [CompassRow(rel_path, voice.name, is_extended(voice), missing_real_keys(voice))
                for rel_path, voice in self._voice_paths(info)]
        dialog = CompassDialog(rows, self)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        items = dialog.result_items() if accepted else ()
        dialog.deleteLater()
        if items:
            self._run_job(items)

    def _remove_generated(self, info: ImportInfo) -> None:
        items = tuple((rel_path, False) for rel_path, voice in self._voice_paths(info)
                      if is_extended(voice))
        if not items:
            show_message(self, "Remove generated pipes", "This import has no generated pipes.")
            return
        if not confirm(self, "Remove generated pipes",
                       f"Remove the generated pipes of {len(items)} voice(s)? The recorded "
                       "pipes stay. They can be generated again later.",
                       destructive=True, confirm_text="Remove"):
            return
        self._run_job(items)

    def _run_job(self, items: tuple[tuple[str, bool], ...]) -> None:
        session = (self._session_factory or ImportSession)(parent=self)
        try:
            progress = ImportProgressDialog(session, self, title="Compass extension")
            session.compass_job(self._library.root, items)
            progress.exec()
            outcome = progress.outcome
            progress.deleteLater()
        finally:
            session.shutdown()
            session.deleteLater()
        self.reload()
        if outcome is None or outcome[0] == "cancelled":
            return
        if outcome[0] == "failed":
            show_error(self, "Compass extension", outcome[1][1])
            return
        done = outcome[1]
        if done.changed and self._on_voices_changed is not None:
            self._on_voices_changed(set(done.changed))
        if done.notes:
            show_message(self, "Compass extension", "\n".join(done.notes), "warning")

    def _voice_ids(self, info: ImportInfo) -> set[str]:
        ids = set()
        for file in info.manifest.voices:
            try:
                ids.add(self._library.load_voice(f"{info.folder}/{file}").voice_id)
            except Exception:  # noqa: BLE001 - a broken voice file has no users
                continue
        return ids

    def _delete(self) -> None:
        info = self._selected()
        if info is None:
            return
        using = profiles_using(self._profile_directory, self._voice_ids(info))
        name = info.manifest.name
        if using:
            lines = "; ".join(f"{profile}: {', '.join(voices)}"
                              for profile, voices in using.items())
            text = (f"Delete {name}? These profiles use its voices and will be silent: "
                    f"{lines}")
        else:
            text = f"Delete {name}? No profile uses it."
        if not confirm(self, "Delete import", text, destructive=True,
                       confirm_text="Delete"):
            return
        try:
            self._library.delete_import(info.folder)
        except (OSError, ValueError) as exc:
            show_error(self, "Delete import", str(exc))
        self.reload()

    def _open_folder(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._library.root)))
