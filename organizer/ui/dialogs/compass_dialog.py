"""Pick which voices of an import have an extended compass (generated pipes)."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QLabel, QTableWidget, QTableWidgetItem, QWidget

from organizer.ui.dialogs.base_dialog import BaseDialog


@dataclass(frozen=True)
class CompassRow:
    rel_path: str
    name: str
    extended: bool  # generated pipes exist now
    missing: tuple[int, ...]  # keys an extension adds (empty: nothing to add)


class CompassDialog(BaseDialog):
    def __init__(self, rows: list[CompassRow], parent: QWidget | None = None) -> None:
        super().__init__("Extend compass", parent)
        self.setMinimumWidth(520)
        self._rows = list(rows)
        note = QLabel("Checked voices get their missing top keys made from the octave "
                      "below. Unchecking removes the generated pipes.", self.surface)
        note.setWordWrap(True)
        self.content_layout.addWidget(note)
        self.table = QTableWidget(len(self._rows), 2, self.surface)
        self.table.setObjectName("compass-voices")
        self.table.setHorizontalHeaderLabels(["Voice", "Adds"])
        self.table.verticalHeader().setVisible(False)
        for index, row in enumerate(self._rows):
            box = QTableWidgetItem(row.name)
            enabled = bool(row.missing)
            flags = Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
            box.setFlags(flags if enabled else Qt.ItemFlag.NoItemFlags)
            box.setCheckState(Qt.CheckState.Checked if row.extended
                              else Qt.CheckState.Unchecked)
            if not enabled:
                box.setToolTip("Nothing to add: the voice reaches the top.")
            self.table.setItem(index, 0, box)
            adds = (f"keys {row.missing[0]}-{row.missing[-1]}" if row.missing else "-")
            item = QTableWidgetItem(adds)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.table.setItem(index, 1, item)
        self.table.resizeColumnsToContents()
        self.content_layout.addWidget(self.table)
        self.ok_button = self.add_button("OK", "confirm", result=QDialog.DialogCode.Accepted,
                                         default=True)
        self.add_button("Cancel", "default", result=QDialog.DialogCode.Rejected)

    def result_items(self) -> tuple[tuple[str, bool], ...]:
        """(rel_path, True = extend, False = remove) for the voices that changed."""
        items = []
        for index, row in enumerate(self._rows):
            checked = self.table.item(index, 0).checkState() == Qt.CheckState.Checked
            if row.missing and checked != row.extended:
                items.append((row.rel_path, checked))
        return tuple(items)
