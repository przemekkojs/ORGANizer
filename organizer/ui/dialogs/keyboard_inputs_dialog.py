"""Where one keyboard is played from: one row per input."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QWidget,
)

from midi.constants import NOTE_ON, STATUS_CHANNEL_MASK, STATUS_COMMAND_MASK
from organizer.models import KeyboardInput, effective_inputs, validate_input
from organizer.ui.dialogs.base_dialog import BaseDialog
from organizer.ui.widgets.device_combo import DeviceComboBox
from organizer.ui.widgets.safe_inputs import SafeComboBox, SafeSpinBox

ANY_CHANNEL = 0
_HEADERS = ("MIDI device", "Channel", "Lowest key", "Highest key", "Transpose")
_PROMPTS = ("Press any key on the input...", "Press its lowest key...",
            "Press its highest key...")


class _Row:
    def __init__(self, dialog: "KeyboardInputsDialog", item: KeyboardInput) -> None:
        midi = dialog.midi_service
        self.device = DeviceComboBox()
        self.device.set_devices(
            midi.device_infos, midi.device_status, item.device_id or None)
        self.channel = SafeComboBox()
        self.channel.addItem("Any", ANY_CHANNEL)
        for number in range(1, 17):
            self.channel.addItem(str(number), number)
        self.channel.setCurrentIndex(item.channel or ANY_CHANNEL)
        self.low = self._spin(0, 127, item.low)
        self.high = self._spin(0, 127, item.high)
        self.transpose = self._spin(-127, 127, item.transpose)
        self.learn = QPushButton("Learn")
        self.learn.setAutoDefault(False)
        self.remove = QPushButton("Remove")
        self.remove.setAutoDefault(False)
        self.learn.clicked.connect(lambda _checked=False: dialog.toggle_learn(self))
        self.remove.clicked.connect(lambda _checked=False: dialog.remove_row(self))
        for signal in (self.device.currentIndexChanged, self.low.valueChanged,
                       self.high.valueChanged):
            signal.connect(lambda _value: dialog.validate())
        self.widgets: tuple[QWidget, ...] = (
            self.device, self.channel, self.low, self.high, self.transpose,
            self.learn, self.remove)

    @staticmethod
    def _spin(low: int, high: int, value: int) -> SafeSpinBox:
        spin = SafeSpinBox()
        spin.setRange(low, high)
        spin.setValue(value)
        return spin

    def value(self) -> KeyboardInput:
        return KeyboardInput(
            self.device.selected_device_id,
            self.channel.currentData() or None,
            self.low.value(), self.high.value(), self.transpose.value())


class KeyboardInputsDialog(BaseDialog):
    def __init__(self, keyboard, organ_service, midi_service, parent=None) -> None:
        super().__init__(f"Inputs of {keyboard.name}", parent)
        self.setObjectName("keyboard-inputs-dialog")
        self.organ_service = organ_service
        self.midi_service = midi_service
        self.rows: list[_Row] = []
        self._learning: _Row | None = None
        self._presses: list[tuple[str, int, int]] = []  # device, channel, key

        intro = QLabel(
            "A key plays this keyboard when it matches any input. Keys are "
            "numbered 0-127 (middle C is 60).", self.surface)
        intro.setWordWrap(True)
        self.content_layout.addWidget(intro)
        self._grid = QGridLayout()
        for column, title in enumerate(_HEADERS):
            self._grid.addWidget(QLabel(title, self.surface), 0, column)
        self._grid.setColumnStretch(0, 1)
        self._next_row = 1
        self.content_layout.addLayout(self._grid)
        self.status = QLabel("", self.surface)
        self.status.setObjectName("keyboard-inputs-status")
        self.status.setWordWrap(True)
        self.content_layout.addWidget(self.status)
        self.add_button_row = QPushButton("Add input", self.surface)
        self.add_button_row.setAutoDefault(False)
        self.add_button_row.clicked.connect(
            lambda _checked=False: self.add_row(KeyboardInput("")))
        holder = QHBoxLayout()
        holder.addWidget(self.add_button_row, 0, Qt.AlignmentFlag.AlignLeft)
        self.content_layout.addLayout(holder)

        self.add_button("Cancel", "cancel").clicked.connect(self.reject)
        self.ok_button = self.add_button("OK", "confirm", default=True)
        self.ok_button.clicked.connect(self.accept)

        midi_service.scan_result.connect(self._scan_result)
        midi_service.scan_state_changed.connect(self._scan_state_changed)
        for item in effective_inputs(keyboard) or [KeyboardInput("")]:
            self.add_row(item)

    def add_row(self, item: KeyboardInput) -> None:
        row = _Row(self, item)
        for column, widget in enumerate(row.widgets):
            self._grid.addWidget(widget, self._next_row, column)
        self._next_row += 1
        self.rows.append(row)
        self.validate()

    def remove_row(self, row: _Row) -> None:
        if row is self._learning:
            self._stop_learning()
        self.rows.remove(row)
        for widget in row.widgets:
            widget.hide()
            self._grid.removeWidget(widget)
            widget.deleteLater()
        self.validate()

    def result_inputs(self) -> list[KeyboardInput]:
        return [row.value() for row in self.rows]

    def validate(self) -> None:
        try:
            for row in self.rows:
                validate_input(row.value())
        except ValueError as exc:
            self.status.setText(str(exc))
            self.ok_button.setEnabled(False)
            return
        if self._learning is None:
            self.status.setText("")
        self.ok_button.setEnabled(bool(self.rows))

    # -- learn ----------------------------------------------------------

    def toggle_learn(self, row: _Row) -> None:
        learning = self._learning
        if learning is not None:
            self._stop_learning()
            if learning is row:
                return
        if not self.midi_service.scan_for_note():
            self.status.setText("Another MIDI operation is running. Try again.")
            return
        self._learning = row
        self._presses = []
        row.learn.setText("Cancel")
        self.status.setText(_PROMPTS[0])

    def _stop_learning(self) -> None:
        if self._learning is None:
            return
        self._end_learning()
        self.midi_service.cancel_automatic_scan()

    def _end_learning(self) -> None:
        self._learning.learn.setText("Learn")
        self._learning = None
        self.status.setText("")

    def _scan_result(self, kind, info, message) -> None:
        row = self._learning
        if row is None or kind != "note scan":
            return
        if message[0] & STATUS_COMMAND_MASK != NOTE_ON:
            return
        press = (info.device_id, (message[0] & STATUS_CHANNEL_MASK) + 1, message[1])
        # The range comes from the same input as the first press.
        accepted = not self._presses or press[:2] == self._presses[0][:2]
        if accepted:
            self._presses.append(press)
        if accepted and len(self._presses) == 1:
            device_id, channel, _ = press
            row.device.set_devices(
                self.midi_service.device_infos,
                self.midi_service.device_status, device_id)
            row.channel.setCurrentIndex(channel)
        if len(self._presses) < len(_PROMPTS):
            if not self.midi_service.scan_for_note():
                self._end_learning()
            else:
                self.status.setText(_PROMPTS[len(self._presses)])
        else:
            low, high = sorted(key for _, _, key in self._presses[1:])
            row.low.setValue(0)  # never above the new highest on the way
            row.high.setValue(high)
            row.low.setValue(low)
            self._end_learning()
        self.validate()
        if self._learning is not None:
            self.status.setText(_PROMPTS[len(self._presses)])

    def _scan_state_changed(self, active: bool, kind: str) -> None:
        # The scan ended without a key (cancelled elsewhere or failed). The
        # next one of a Learn is already running when a result was handled.
        if (kind == "note scan" and not active and self._learning is not None
                and not self.midi_service.scanning):
            self._end_learning()

    def done(self, code) -> None:  # noqa: N802
        self._stop_learning()
        for signal, slot in (
                (self.midi_service.scan_result, self._scan_result),
                (self.midi_service.scan_state_changed, self._scan_state_changed)):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        super().done(code)
