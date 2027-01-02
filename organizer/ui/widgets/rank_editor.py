"""The ranks of a mixture: one row of type and footage each, and the breaks."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from organizer.models.voice_types import MAX_RANKS, RANK_TYPES, clean_ranks
from organizer.ui.widgets.safe_inputs import SafeComboBox

_ADDED = ("principal", "2")


class RankEditor(QWidget):
    ranks_edited = Signal(tuple)
    repeats_edited = Signal(bool)
    reset_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("rank-editor")
        self._ranks: tuple[tuple[str, str], ...] = ()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel("Ranks"))
        self._rows = QVBoxLayout()
        layout.addLayout(self._rows)
        buttons = QHBoxLayout()
        self.add_button = QPushButton("Add rank")
        self.add_button.setObjectName("rank-add")
        self.add_button.setAutoDefault(False)
        self.add_button.clicked.connect(
            lambda _c=False: self.ranks_edited.emit((*self._ranks, _ADDED)))
        reset = QPushButton("Reset to default")
        reset.setObjectName("rank-reset")
        reset.setAutoDefault(False)
        reset.clicked.connect(lambda _c=False: self.reset_requested.emit())
        buttons.addWidget(self.add_button)
        buttons.addWidget(reset)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.repeats = QCheckBox("Breaks (repetition)")
        self.repeats.setObjectName("rank-repeats")
        self.repeats.toggled.connect(self.repeats_edited)
        layout.addWidget(self.repeats)

    def set_ranks(self, ranks, repeats: bool) -> None:
        """Show ``ranks``; emits nothing."""
        self._ranks = tuple(ranks)
        while self._rows.count():
            row = self._rows.takeAt(0).widget()
            row.hide()
            row.setParent(None)
            row.deleteLater()
        for index, (kind, footage) in enumerate(self._ranks):
            self._rows.addWidget(self._row(index, kind, footage))
        self.add_button.setEnabled(len(self._ranks) < MAX_RANKS)
        blocked = self.repeats.blockSignals(True)
        self.repeats.setChecked(repeats)
        self.repeats.blockSignals(blocked)

    def _row(self, index: int, kind: str, footage: str) -> QWidget:
        row = QWidget()
        grid = QGridLayout(row)
        grid.setContentsMargins(0, 0, 0, 0)
        combo = SafeComboBox()
        combo.setObjectName(f"rank-type-{index}")
        for value in RANK_TYPES:
            combo.addItem(value.capitalize(), value)
        combo.setCurrentIndex(combo.findData(kind))
        edit = QLineEdit(footage)
        edit.setObjectName(f"rank-footage-{index}")
        edit.setAccessibleName(f"Footage of rank {index + 1}")
        remove = QPushButton("Remove")
        remove.setObjectName(f"rank-remove-{index}")
        remove.setAutoDefault(False)
        remove.setEnabled(len(self._ranks) > 1)
        combo.currentIndexChanged.connect(
            lambda _i: self._changed(index, combo.currentData(), edit.text()))
        edit.editingFinished.connect(
            lambda: self._changed(index, combo.currentData(), edit.text()))
        remove.clicked.connect(lambda _c=False: self.ranks_edited.emit(
            self._ranks[:index] + self._ranks[index + 1:]))
        grid.addWidget(combo, 0, 0)
        grid.addWidget(edit, 0, 1)
        grid.addWidget(remove, 0, 2)
        return row

    def _changed(self, index: int, kind: str, footage: str) -> None:
        try:
            (rank,) = clean_ranks([(kind, footage)])
        except ValueError:  # not a footage: show the stored one again
            self.findChild(QLineEdit, f"rank-footage-{index}").setText(
                self._ranks[index][1])
            return
        if rank != self._ranks[index]:
            self.ranks_edited.emit(
                self._ranks[:index] + (rank,) + self._ranks[index + 1:])
