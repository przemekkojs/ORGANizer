"""Pick the library voice and voice it: volume, tuning, release limit, per key."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QDialog, QFormLayout, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QTableWidget,
    QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from organizer.models.sample_ref import (
    MAX_KEY_CENTS, MAX_KEY_VOLUME_DB, MAX_RELEASE_MS, MAX_SAMPLE_CENTS,
    MAX_SAMPLE_VOLUME_DB, MIN_KEY_VOLUME_DB, MIN_RELEASE_MS, MIN_SAMPLE_VOLUME_DB,
    SampleVoiceRef,
)
from organizer.ui.dialogs.base_dialog import BaseDialog
from voicelib.library import Library
from organizer.ui.widgets.safe_inputs import SafeDoubleSpinBox, SafeSlider

# MidiDriver.add_virtual_note_listener: takes a listener, returns its remover.
NoteListenerHook = Callable[[Callable[[int, int, bool], None]], Callable[[], None]]

_DEFAULT_COMPASS = (36, 96)
_DEFAULT_RELEASE_MS = 500
# A super/sub coupler reports the played key and then its shifted copies at once.
_BURST_S = 0.02
_NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
_VOLUME_COLUMN, _CENTS_COLUMN = 1, 2


def _text(ref) -> str:
    footage = f" {ref.footage}'" if ref.footage else ""
    return f"{ref.name}{footage} - {ref.import_name}"


def _key_label(note: int) -> str:
    return f"{_NOTE_NAMES[note % 12]}{note // 12 - 1} ({note})"


def _voice_id(data) -> str:
    return data.library_voice_id if isinstance(data, SampleVoiceRef) else data.voice_id


class _NoteRelay(QObject):
    """Carries a note from the MIDI input thread. The listener holds it, so it
    outlives a dialog that is destroyed while a note is being delivered."""

    played = Signal(int)


def _listen(add_listener: NoteListenerHook, relay: _NoteRelay,
            clock: Callable[[], float]) -> Callable[[], None]:
    accepted = float("-inf")

    def on_note(_channel: int, note: int, on: bool) -> None:
        # Timed here, on the MIDI thread: a busy UI must not merge two presses.
        nonlocal accepted
        if on and (now := clock()) - accepted >= _BURST_S:
            accepted = now
            relay.played.emit(note)

    return add_listener(on_note)


class _EnterSpinBox(SafeDoubleSpinBox):
    """Enter commits and selects the value; it does not press the dialog's OK."""

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        super().keyPressEvent(event)  # commits and selects, then ignores Enter
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event.accept()


class _ReleaseSlider(SafeSlider):
    """A double click returns to the default: 0 would clamp to the driest."""

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self.setValue(_DEFAULT_RELEASE_MS)
        event.accept()


class SampleVoiceDialog(BaseDialog):
    def __init__(self, library_root: Path, current: SampleVoiceRef | None,
                 parent: QWidget | None = None,
                 note_listener: NoteListenerHook | None = None,
                 clock: Callable[[], float] = time.perf_counter) -> None:
        super().__init__("Sample voice", parent)
        self.setMinimumWidth(460)
        self._root = Path(library_root)
        # Per library voice id: {note: (dB, cents)}. Per-key offsets belong to
        # the pipes of one library voice, so another voice starts without them.
        self._offsets: dict[str, dict[int, tuple[float, float]]] = {}
        self._notes: list[int] = []  # the note of each table row
        self._remove_listener: Callable[[], None] | None = None

        self.tabs = QTabWidget(self.surface)
        self.tabs.setObjectName("sample-voice-tabs")
        self.tabs.addTab(self._voice_page(), "Voice")
        self.tabs.addTab(self._keys_page(), "Keys")
        self.content_layout.addWidget(self.tabs)

        none = QListWidgetItem("(none)")
        none.setData(Qt.ItemDataRole.UserRole, None)
        self.voice_list.addItem(none)
        refs = []
        self.info_label.hide()
        if not self._root.is_dir():
            self.info_label.setText(f"No library at {self._root}.")
            self.info_label.show()
        else:
            refs = sorted(Library(self._root).voices()[0],
                          key=lambda r: (r.import_name.lower(), r.name.lower()))
        selected = none
        for ref in refs:
            item = QListWidgetItem(_text(ref))
            item.setData(Qt.ItemDataRole.UserRole, ref)
            self.voice_list.addItem(item)
            if current and (ref.voice_id == current.library_voice_id
                            or (selected is none and ref.rel_path == current.rel_path)):
                selected = item
        if current is not None:
            self.volume.setValue(current.volume_db)
            self.cents.setValue(current.cents)
            if current.release_ms is not None:
                self.release_limited.setChecked(True)
                self.release_slider.setValue(current.release_ms)
            if selected is none:
                missing = QListWidgetItem(f"(missing) {current.rel_path}")
                missing.setData(Qt.ItemDataRole.UserRole, current)
                self.voice_list.insertItem(1, missing)
                selected = missing
            # Under the id of the preselected voice: it may have been found by
            # its path after the library gave it a new id.
            self._offsets[_voice_id(selected.data(Qt.ItemDataRole.UserRole))] = {
                note: (volume_db, cents) for note, volume_db, cents in current.notes}
        self._show_release()
        self.voice_list.currentItemChanged.connect(lambda *_: self._fill_keys())
        self.voice_list.setCurrentItem(selected)
        self._fill_keys()
        self.filter_input.textChanged.connect(self._filter)
        self.add_button("Cancel", "default", result=QDialog.DialogCode.Rejected)
        self.add_button("OK", "confirm", result=QDialog.DialogCode.Accepted, default=True)

        self.finished.connect(lambda _result: self.stop_listening())
        if note_listener is not None:
            self._relay = _NoteRelay()
            self._relay.played.connect(self._note_played, Qt.ConnectionType.QueuedConnection)
            self._remove_listener = _listen(note_listener, self._relay, clock)

    # ---- pages ------------------------------------------------------------
    def _voice_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.info_label = QLabel(page)
        self.info_label.setObjectName("dialog-message")
        self.info_label.setWordWrap(True)
        self.filter_input = QLineEdit(page)
        self.filter_input.setObjectName("sample-voice-filter")
        self.filter_input.setPlaceholderText("Filter by name or import")
        self.voice_list = QListWidget(page)
        self.voice_list.setObjectName("sample-voice-list")
        self.voice_list.setMinimumHeight(120)
        self.volume = _EnterSpinBox(page)
        self.volume.setObjectName("sample-voice-volume")
        self.volume.setRange(MIN_SAMPLE_VOLUME_DB, MAX_SAMPLE_VOLUME_DB)
        self.volume.setSingleStep(0.5)
        self.volume.setSuffix(" dB")
        self.cents = _EnterSpinBox(page)
        self.cents.setObjectName("sample-voice-cents")
        self.cents.setRange(-MAX_SAMPLE_CENTS, MAX_SAMPLE_CENTS)
        self.cents.setSingleStep(1.0)
        self.cents.setSuffix(" cents")

        self.release_limited = QCheckBox("Limit release", page)
        self.release_limited.setObjectName("sample-release-limited")
        self.release_slider = _ReleaseSlider(Qt.Orientation.Horizontal, page)
        self.release_slider.setObjectName("sample-release-ms")
        self.release_slider.setRange(MIN_RELEASE_MS, MAX_RELEASE_MS)
        self.release_slider.setSingleStep(10)
        self.release_slider.setPageStep(100)
        self.release_slider.setValue(_DEFAULT_RELEASE_MS)
        tip = ("After a key is released, the recorded release fades out so that it "
               "ends within this time. Samples without a recorded release are not "
               "shortened.")
        self.release_limited.setToolTip(tip)
        self.release_slider.setToolTip(tip)
        self.release_value = QLabel(page)
        self.release_value.setObjectName("sample-release-value")
        self.release_value.setMinimumWidth(
            self.release_value.fontMetrics().horizontalAdvance(f"{MAX_RELEASE_MS} ms") + 8)
        self.release_value.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.release_limited.toggled.connect(lambda _on: self._show_release())
        self.release_slider.valueChanged.connect(lambda _value: self._show_release())
        release = QHBoxLayout()
        release.addWidget(self.release_limited)
        release.addWidget(self.release_slider, 1)
        release.addWidget(self.release_value)

        form = QFormLayout()
        form.addRow("Volume", self.volume)
        form.addRow("Tuning", self.cents)
        form.addRow("Release", release)
        layout.addWidget(self.info_label)
        layout.addWidget(self.filter_input)
        layout.addWidget(self.voice_list)
        layout.addLayout(form)
        return page

    def _keys_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        hint = QLabel("Added to the volume and tuning of the voice. Press a key on a "
                      "keyboard to select its row.", page)
        hint.setObjectName("dialog-description")
        hint.setWordWrap(True)
        self.keys_table = QTableWidget(0, 3, page)
        self.keys_table.setObjectName("sample-voice-keys")
        self.keys_table.setHorizontalHeaderLabels(["Key", "Volume", "Tuning"])
        self.keys_table.verticalHeader().setVisible(False)
        self.keys_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch)
        self.keys_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.keys_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.keys_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.keys_table.setMinimumHeight(160)
        layout.addWidget(hint)
        layout.addWidget(self.keys_table)
        self.tabs.currentChanged.connect(lambda _index: self._scroll_to_selection())
        return page

    # ---- release ----------------------------------------------------------
    def _show_release(self) -> None:
        limited = self.release_limited.isChecked()
        self.release_slider.setEnabled(limited)
        self.release_value.setText(
            f"{self.release_slider.value()} ms" if limited else "Full")

    # ---- keys -------------------------------------------------------------
    def _current_data(self):
        item = self.voice_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def _voice_keys(self, data) -> set[int]:
        """The keys of the library voice: its compass and any pipe beyond it
        (a compass extension adds pipes without changing the compass)."""
        default = set(range(_DEFAULT_COMPASS[0], _DEFAULT_COMPASS[1] + 1))
        if data is None:
            return default
        try:
            voice = Library(self._root).load_voice(data.rel_path)
        except ValueError:  # missing or broken (VoiceFormatError)
            return default
        low, high = voice.compass
        keys = set(range(max(low, 0), min(high, 127) + 1))
        keys.update(key.key for key in voice.keys if 0 <= key.key <= 127)
        return keys or default

    def _fill_keys(self) -> None:
        data = self._current_data()
        stored = self._offsets.setdefault(_voice_id(data), {}) if data is not None else {}
        notes = sorted(self._voice_keys(data) | set(stored))
        table = self.keys_table
        table.setEnabled(data is not None)
        voice_id = _voice_id(data) if data is not None else None
        self._notes = notes
        table.clearContents()
        table.setRowCount(len(notes))
        for row, note in enumerate(notes):
            label = QTableWidgetItem(_key_label(note))
            label.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            table.setItem(row, 0, label)
            volume_db, cents = stored.get(note, (0.0, 0.0))
            volume = self._key_spin("sample-key-volume", MIN_KEY_VOLUME_DB,
                                    MAX_KEY_VOLUME_DB, 0.5, " dB", volume_db)
            tuning = self._key_spin("sample-key-cents", -MAX_KEY_CENTS,
                                    MAX_KEY_CENTS, 1.0, " cents", cents)
            table.setCellWidget(row, _VOLUME_COLUMN, volume)
            table.setCellWidget(row, _CENTS_COLUMN, tuning)
            # Only an edit writes back, so an untouched value is kept exactly.
            volume.valueChanged.connect(
                lambda value, v=voice_id, n=note: self._set_offset(v, n, 0, value))
            tuning.valueChanged.connect(
                lambda value, v=voice_id, n=note: self._set_offset(v, n, 1, value))
        if notes:
            table.verticalHeader().setDefaultSectionSize(
                table.cellWidget(0, _VOLUME_COLUMN).sizeHint().height() + 2)

    def _key_spin(self, name: str, low: float, high: float, step: float,
                  suffix: str, value: float) -> SafeDoubleSpinBox:
        spin = _EnterSpinBox()
        spin.setObjectName(name)
        spin.setRange(low, high)
        spin.setSingleStep(step)
        spin.setSuffix(suffix)
        spin.setValue(value)
        return spin

    def _set_offset(self, voice_id: str | None, note: int, index: int,
                    value: float) -> None:
        if voice_id is None:
            return
        offsets = self._offsets.setdefault(voice_id, {})
        pair = list(offsets.get(note, (0.0, 0.0)))
        pair[index] = float(value)
        offsets[note] = (pair[0], pair[1])

    def key_notes(self) -> list[int]:
        return list(self._notes)

    def select_key(self, note: int) -> None:
        """Select the row of a note; a note without a row is ignored."""
        if note not in self._notes:
            return
        row = self._notes.index(note)
        focused = QApplication.focusWidget()
        column = next((c for r in range(self.keys_table.rowCount())
                       for c in (_VOLUME_COLUMN, _CENTS_COLUMN)
                       if focused is not None
                       and self.keys_table.cellWidget(r, c) is focused), None)
        self.keys_table.selectRow(row)
        self._scroll_to_selection()
        if column is not None:  # typing must not go to the previous key
            spin = self.keys_table.cellWidget(row, column)
            spin.setFocus()
            spin.selectAll()

    def _scroll_to_selection(self) -> None:
        rows = self.keys_table.selectionModel().selectedRows()
        if rows:
            self.keys_table.scrollToItem(self.keys_table.item(rows[0].row(), 0))

    # ---- notes ------------------------------------------------------------
    def _note_played(self, note: int) -> None:
        if self._remove_listener is not None:  # queued before the close: dropped
            self.select_key(note)

    def stop_listening(self) -> None:
        if self._remove_listener is not None:
            self._remove_listener()
            self._remove_listener = None

    # ---- voice list -------------------------------------------------------
    def _filter(self, text: str) -> None:
        needle = text.strip().lower()
        for row in range(self.voice_list.count()):
            item = self.voice_list.item(row)
            data = item.data(Qt.ItemDataRole.UserRole)
            if data is None or not needle:
                item.setHidden(False)
                continue
            if isinstance(data, SampleVoiceRef):
                hay = data.rel_path.lower()
            else:
                hay = f"{data.name} {data.import_name}".lower()
            item.setHidden(needle not in hay)

    def result_noise_role(self) -> str | None:
        """The noise role of the picked library voice (None for a pipe voice)."""
        return getattr(self._current_data(), "noise_role", None)

    def result_ref(self) -> SampleVoiceRef | None:
        data = self._current_data()
        if data is None:
            return None
        voice_id = _voice_id(data)
        release_ms = (self.release_slider.value()
                      if self.release_limited.isChecked() else None)
        notes = tuple((note, volume_db, cents) for note, (volume_db, cents)
                      in sorted(self._offsets.get(voice_id, {}).items())
                      if volume_db or cents)
        return SampleVoiceRef(voice_id, data.rel_path, float(self.volume.value()),
                              float(self.cents.value()), release_ms, notes)
