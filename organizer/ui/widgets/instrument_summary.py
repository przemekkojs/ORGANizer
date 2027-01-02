"""Instrument tab: what the loaded instrument is. Everything here is read-only."""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from organizer.models import is_assigned, manual_order
from organizer.models.engine_options import TEMPERAMENT_LABELS
from organizer.models.voice_types import voice_label, voice_sort_key

NOT_CONFIGURED = "Not configured"
_SOUND = {"synth": "Built-in synthesizer", "sampler": "Sampler",
          "off": "External program only"}
_NOTES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


def _note(number: int) -> str:
    return f"{_NOTES[number % 12]}{number // 12 - 1}"


def _created(value: str | None) -> str:
    try:
        return date.fromisoformat(value or "").strftime("%d.%m.%Y")
    except ValueError:
        return "—"  # saved before the date was kept


def ordered_keyboards(state) -> list:
    """The pedal first, then the manuals from the lowest."""
    pedals = [item for item in state.keyboards if item.keyboard_type == "Pedal"]
    return pedals + manual_order(state.keyboards)


def keyboard_count(state) -> str:
    pedals = sum(item.keyboard_type == "Pedal" for item in state.keyboards)
    manuals = len(state.keyboards) - pedals
    if not state.keyboards:
        return "0"
    if not pedals:
        return str(manuals)
    return f"{manuals}+{'P' if pedals == 1 else f'{pedals}P'}"


def _check_state(flags: list[bool]) -> Qt.CheckState:
    if flags and all(flags):
        return Qt.CheckState.Checked
    return (Qt.CheckState.PartiallyChecked if any(flags)
            else Qt.CheckState.Unchecked)


class InstrumentSummary(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("instrument-summary")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(8)

        self.name_label = self._label("instrument-name")
        self.name_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        font = self.name_label.font()
        font.setPointSize(18)
        font.setBold(True)
        self.name_label.setFont(font)
        layout.addWidget(self.name_label)
        self.locked_label = self._label("profile-locked", "Locked instrument")
        self.locked_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.locked_label)

        facts = QHBoxLayout()
        left = QVBoxLayout()
        self.facts_label = self._label("instrument-facts")
        left.addWidget(self.facts_label)
        left.addStretch(1)
        facts.addLayout(left)
        facts.addStretch(1)
        flags = QGridLayout()
        self._flag_labels: dict[QCheckBox, tuple[QLabel, str]] = {}
        self.floating_check = self._flag(flags, 0, "Floating Division",
                                         "instrument-floating")
        self.no_cis_check = self._flag(flags, 1, "No C#", "instrument-no-cis")
        self.short_octave_check = self._flag(flags, 2, "Short octave",
                                             "instrument-short-octave")
        flags.setRowStretch(3, 1)
        facts.addLayout(flags)
        layout.addLayout(facts)

        self.table = QTableWidget(0, 0)
        self.table.setObjectName("instrument-disposition")
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setMinimumSectionSize(110)
        layout.addWidget(self.table, 1)

        bottom = QHBoxLayout()
        self.swells_label = self._label("instrument-swells")
        self.crescendo_label = self._label("instrument-crescendo")
        self.generals_label = self._label("instrument-generals")
        for label in (self.swells_label, self.crescendo_label,
                      self.generals_label):
            label.setAlignment(Qt.AlignmentFlag.AlignTop)
            bottom.addWidget(label, 1)
        layout.addLayout(bottom)

    @staticmethod
    def _label(name: str, text: str = "") -> QLabel:
        label = QLabel(text)
        label.setObjectName(name)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        return label

    def _flag(self, grid: QGridLayout, row: int, text: str, name: str) -> QCheckBox:
        label = QLabel(text)
        grid.addWidget(label, row, 0)
        box = QCheckBox()
        box.setObjectName(name)
        box.setAccessibleName(text)
        box.setTristate(True)
        # Shows a fact: takes neither clicks nor the keyboard.
        box.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        grid.addWidget(box, row, 1)
        self._flag_labels[box] = (label, text)
        return box

    def show_instrument(self, state, name: str | None, created: str | None,
                        device_names: dict[str, str]) -> None:
        self.name_label.setText(name or "No profile loaded")
        self.locked_label.setVisible(state.locked)
        temperament = next((label for label, value in TEMPERAMENT_LABELS
                            if value == state.temperament), state.temperament)
        self.facts_label.setText("\n".join((
            f"Created: {_created(created)}",
            f"Stops: {len(state.voices)}",
            f"Keyboards: {keyboard_count(state)}",
            f"Sound: {_SOUND.get(state.engine_mode, state.engine_mode)}",
            f"Tuning: A4 = {state.tuning_a4:g} Hz, {temperament}",
        )))
        keyboards = ordered_keyboards(state)
        self.floating_check.setCheckState(_check_state([state.floating_enabled]))
        self.no_cis_check.setCheckState(
            _check_state([item.no_cis for item in keyboards]))
        self.short_octave_check.setCheckState(
            _check_state([item.short_octave for item in keyboards]))
        for box, (label, text) in self._flag_labels.items():
            partial = box.checkState() == Qt.CheckState.PartiallyChecked
            label.setText(f"{text} (some keyboards)" if partial else text)
        self._fill_table(state, keyboards, device_names)
        swells = [item.name for item in (*state.swells, *state.general_swells)]
        stages = len(state.crescendo_stages)
        self.swells_label.setText(self._block("Swell pedals", ", ".join(swells)))
        self.crescendo_label.setText(self._block(
            "Crescendo",
            f"{stages} stage{'s' if stages != 1 else ''}" if stages else ""))
        self.generals_label.setText(self._block(
            "Generals", ", ".join(item.name for item in state.generals)))

    @staticmethod
    def _block(title: str, text: str) -> str:
        return f"{title}:\n{text or NOT_CONFIGURED}"

    def _fill_table(self, state, keyboards, device_names) -> None:
        columns = []
        for keyboard in keyboards:
            voices = [state.voices[voice_id]
                      for voice_id in keyboard.voice_ids or ()
                      if voice_id in state.voices]
            columns.append(sorted(
                voices, key=lambda item: (item.anches, voice_sort_key(item))))
        self.table.clear()
        self.table.setColumnCount(len(keyboards))
        self.table.setRowCount(max((len(column) for column in columns), default=0))
        for column, keyboard in enumerate(keyboards):
            device = (device_names.get(keyboard.device_id, "Unknown device")
                      if is_assigned(keyboard.device_id) else "No device")
            lines = [keyboard.name, device]
            if keyboard.key_low is not None and keyboard.key_high is not None:
                lines.insert(1, f"{_note(keyboard.key_low)}–"
                                f"{_note(keyboard.key_high)}")
            self.table.setHorizontalHeaderItem(
                column, QTableWidgetItem("\n".join(lines)))
            for row, voice in enumerate(columns[column]):
                item = QTableWidgetItem(voice_label(voice))
                if voice.anches:  # reeds and the like, listed after the Fonds
                    font = QFont(item.font())
                    font.setItalic(True)
                    item.setFont(font)
                self.table.setItem(row, column, item)
