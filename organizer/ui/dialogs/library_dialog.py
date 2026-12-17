"""The sample library: its imports and a profile-aware delete."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog, QLabel, QPushButton, QTreeWidget, QTreeWidgetItem, QWidget)

from organizer.services.library_usage import profiles_using
from organizer.ui.dialogs.base_dialog import BaseDialog
from organizer.ui.dialogs.messages import confirm, show_error
from voicelib.library import ImportInfo, Library

_GIB = 2 ** 30
_COLUMNS = ("Import", "Organ", "Perspective", "Created", "Voices", "Size")


class LibraryDialog(BaseDialog):
    def __init__(self, library_root: Path, profile_directory: Path,
                 parent: QWidget | None = None) -> None:
        super().__init__("Sample library", parent)
        self.setMinimumWidth(720)
        self._library = Library(Path(library_root))
        self._profile_directory = Path(profile_directory)
        self._infos: dict[str, ImportInfo] = {}
        path = QLabel(str(library_root), self.surface)
        path.setObjectName("library-path")
        self.content_layout.addWidget(path)
        self.tree = QTreeWidget(self.surface)
        self.tree.setObjectName("library-imports")
        self.tree.setHeaderLabels(list(_COLUMNS))
        self.tree.setRootIsDecorated(False)
        self.content_layout.addWidget(self.tree)
        self.extra_buttons: list[QPushButton] = []
        self.delete_button = self.add_button("Delete import...", "destructive")
        self.open_button = self.add_button("Open folder", "default")
        self.close_action = self.add_button(
            "Close", "default", result=QDialog.DialogCode.Rejected, default=True)
        self.delete_button.clicked.connect(self._delete)
        self.open_button.clicked.connect(self._open_folder)
        self.tree.currentItemChanged.connect(lambda *_: self._update_buttons())
        self.reload()

    def reload(self) -> None:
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
        self._update_buttons()

    def _selected(self) -> ImportInfo | None:
        item = self.tree.currentItem()
        return self._infos.get(item.data(0, 256)) if item is not None else None

    def _update_buttons(self) -> None:
        self.delete_button.setEnabled(self._selected() is not None)
        for button in self.extra_buttons:
            button.setEnabled(self._selected() is not None)

    def _extra_import_actions(self, info: ImportInfo) -> list[tuple[str, Callable[[], None]]]:
        """Plan 6 adds "Extend compass..." and "Remove generated pipes" here."""
        return []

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
