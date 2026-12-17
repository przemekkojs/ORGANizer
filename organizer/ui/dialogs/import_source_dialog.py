"""Pick the sample set to import: a detected folder, then one of its organs."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QLabel, QListWidget, QListWidgetItem, QWidget)

from organizer.services.import_sources import candidate_roots, normalize_root
from organizer.ui.dialogs.base_dialog import BaseDialog
from voicelib import features
from voicelib.worker_protocol import ImportSourceSpec

_BROWSE = "Browse for a folder..."
_ARCHIVES = "ZIP archives..."
_PATH_ROLE = Qt.ItemDataRole.UserRole


class ImportSourceDialog(BaseDialog):
    def __init__(self, session, settings, parent: QWidget | None = None,
                 roots: list[Path] | None = None) -> None:
        super().__init__("Choose a sample set", parent)
        self.setMinimumWidth(560)
        self._session = session
        self._settings = settings
        self._request: int | None = None
        self._root: Path | None = None
        self._result: tuple[ImportSourceSpec, str] | None = None

        intro = QLabel("Sample set folders found on this computer:", self.surface)
        intro.setObjectName("dialog-message")
        self.roots_list = QListWidget(self.surface)
        self.roots_list.setObjectName("import-source-roots")
        self.hint = QLabel(
            "RAR archives: unpack them first (for example with WinRAR or 7-Zip), "
            "then browse to the folder.", self.surface)
        self.hint.setObjectName("import-source-rar-hint")
        self.hint.setWordWrap(True)
        self.definitions = QListWidget(self.surface)
        self.definitions.setObjectName("import-source-definitions")
        self.error_label = QLabel("", self.surface)
        self.error_label.setObjectName("dialog-error")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        for widget in (intro, self.roots_list, self.hint, self.definitions,
                       self.error_label):
            self.content_layout.addWidget(widget)

        found = (roots if roots is not None
                 else candidate_roots(settings.import_source_root))
        for root in found:
            self._add_root(root)
        if features.ARCHIVES:
            self.roots_list.addItem(_ARCHIVES)
        self.roots_list.addItem(_BROWSE)

        self.cancel_button = self.add_button(
            "Cancel", "default", result=QDialog.DialogCode.Rejected)
        self.next_button = self.add_button("Next", "confirm", default=True)
        self.next_button.setEnabled(False)
        self.next_button.clicked.connect(self._accept_selection)

        self.roots_list.itemClicked.connect(self._root_clicked)
        self.definitions.currentItemChanged.connect(self._update_next)
        self.definitions.itemDoubleClicked.connect(lambda _i: self._accept_selection())
        session.source_opened.connect(self._opened)
        session.failed.connect(self._failed)
        if found:
            remembered = settings.import_source_root
            index = next((i for i, r in enumerate(found)
                          if remembered and str(r) == str(normalize_root(Path(remembered)))),
                         0)
            self.roots_list.setCurrentRow(index)
            self._choose_root(found[index])

    # -- roots ---------------------------------------------------------

    def _add_root(self, root: Path) -> QListWidgetItem:
        item = QListWidgetItem(str(root))
        item.setData(_PATH_ROLE, str(root))
        self.roots_list.insertItem(self.roots_list.count(), item)
        return item

    def _root_clicked(self, item: QListWidgetItem) -> None:
        path = item.data(_PATH_ROLE)
        if path:
            self._choose_root(Path(path))
        elif item.text() == _BROWSE:
            self._browse()

    def _pick_folder(self) -> str:
        return QFileDialog.getExistingDirectory(self, "Sample set folder")

    def _browse(self) -> None:
        chosen = self._pick_folder()
        if not chosen:
            return
        root = normalize_root(Path(chosen))
        if root is None:
            self._show_error("This folder has no OrganDefinitions folder.")
            return
        item = self._add_root(root)
        # keep "Browse" last
        for row in range(self.roots_list.count()):
            if self.roots_list.item(row).text() == _BROWSE:
                taken = self.roots_list.takeItem(row)
                self.roots_list.addItem(taken)
                break
        self.roots_list.setCurrentItem(item)
        self._choose_root(root)

    def _choose_root(self, root: Path) -> None:
        self._root = root
        self.definitions.clear()
        self.next_button.setEnabled(False)
        self.error_label.hide()
        self._request = self._session.open_source(ImportSourceSpec("installed", str(root)))
        self._settings.save_import_source_root(str(root))

    # -- replies -------------------------------------------------------

    def _opened(self, message) -> None:
        if message.request_id != self._request:
            return
        self.definitions.clear()
        for entry in message.entries:
            item = QListWidgetItem(
                f"{entry.organ} ({entry.supplier}, format {entry.version})")
            item.setData(_PATH_ROLE, str(entry.path))
            reason = None
            if entry.version == "error":
                reason = "This definition cannot be read."
            elif entry.missing_packages:
                reason = "Missing installation packages: " + ", ".join(
                    f"{i:06d} {entry.required_packages.get(i, '')}".rstrip()
                    for i in entry.missing_packages)
            if reason:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled
                              & ~Qt.ItemFlag.ItemIsSelectable)
                item.setToolTip(reason)
            self.definitions.addItem(item)
        if not message.entries:
            self._show_error("No organ definitions were found in this folder.")

    def _failed(self, kind: str, message: str) -> None:
        if kind == "source":
            self._show_error(message)

    def _show_error(self, text: str) -> None:
        self.error_label.setText(text)
        self.error_label.show()

    def _update_next(self, *_args) -> None:
        item = self.definitions.currentItem()
        self.next_button.setEnabled(
            item is not None and bool(item.flags() & Qt.ItemFlag.ItemIsEnabled))

    def _accept_selection(self) -> None:
        item = self.definitions.currentItem()
        if item is None or self._root is None or not self.next_button.isEnabled():
            return
        self._result = (ImportSourceSpec("installed", str(self._root)),
                        str(item.data(_PATH_ROLE)))
        self.accept()

    def result_spec(self) -> tuple[ImportSourceSpec, str] | None:
        return self._result

    def done(self, code) -> None:  # noqa: N802
        for signal, slot in ((self._session.source_opened, self._opened),
                             (self._session.failed, self._failed)):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        super().done(code)
