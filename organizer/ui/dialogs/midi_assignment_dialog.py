from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

from midi.device import MidiDeviceInfo
from midi.switches import DEFAULT_TYPE, SWITCH_TYPES, decode_bytes
from organizer.ui.dialogs.messages import show_warning
from organizer.ui.widgets.safe_inputs import SafeComboBox, SafeSpinBox
from organizer.models import MidiControlAssignment, SwitchOutput
from organizer.models.organ_objects import default_host_confirms
from organizer.services.midi_service import MidiService

_TYPE_LABELS = {
    "note": "Note on/off",
    "cc": "CC on/off",
    "nrpn": "NRPN on/off",
    "momentary-note": "Momentary: note",
    "momentary-cc": "Momentary: CC",
    "momentary-nrpn": "Momentary: NRPN",
    "momentary-program": "Momentary: program change",
    "momentary-sysex": "Momentary: constant SysEx",
    "alternating-note": "Alternating note on/off",
    "alternating-cc": "Alternating CC 127/0",
    "toggle-program": "Toggling program change (Johannus, Makin, Wyvern)",
}
# The kind of message each type listens to.
_TYPE_KINDS = {
    "note": "note",
    "cc": "cc",
    "nrpn": "nrpn",
    "momentary-note": "note",
    "momentary-cc": "cc",
    "momentary-nrpn": "nrpn",
    "momentary-program": "program",
    "momentary-sysex": "sysex",
    "alternating-note": "note",
    "alternating-cc": "cc",
    "toggle-program": "program",
}
# The type a detected message of each kind picks.
_DEFAULT_TYPES = {
    "note": "note",
    "cc": "cc",
    "nrpn": "nrpn",
    "program": "momentary-program",
    "sysex": "momentary-sysex",
}
_KIND_NAMES = {
    "note": "note",
    "cc": "CC",
    "nrpn": "NRPN",
    "program": "program change",
    "sysex": "SysEx",
}
_OUTPUTS = (
    ("Same as input", None),
    ("Note on/off", "note"),
    ("NRPN on/off", "nrpn"),
    ("None", "none"),
)
_OUTPUT_HIGHEST = {"note": 127, "nrpn": 16383}


def _describe(kind: str, channel: int | None, number: int | None, sysex: str | None) -> str:
    if kind == "sysex":
        return f"SysEx {sysex}"
    name = "program" if kind == "program" else _KIND_NAMES[kind]
    return f"channel {channel}, {name} {number}"


class MidiAssignmentDialog(QDialog):
    def __init__(
        self,
        control_id: str,
        control_name: str,
        assignment: MidiControlAssignment | None,
        midi_service: MidiService,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.control_id = control_id
        self._host_confirms = (
            assignment.host_confirms
            if assignment is not None
            else default_host_confirms(control_id)
        )
        self.control_name = control_name
        self.midi_service = midi_service
        # The detected or stored input as (kind, channel, number, sysex), and
        # the note a non-default type sends to the host as (channel, note).
        self._input: tuple | None = None
        self._host_note: tuple[int, int] | None = None
        switch_type, output = DEFAULT_TYPE, None
        if assignment is not None:
            switch_type, output = assignment.type, assignment.output
            if assignment.has_host_note:
                self._host_note = (assignment.channel, assignment.note)
            if switch_type != DEFAULT_TYPE:
                self._input = (
                    _TYPE_KINDS[switch_type],
                    assignment.input_channel,
                    assignment.number,
                    assignment.sysex,
                )
            elif self._host_note is not None:
                self._input = ("note", *self._host_note, None)
        # The "None" output as stored, so saving does not rewrite it.
        self._silent_output = (
            output
            if output is not None and output.kind == "none"
            else SwitchOutput("none")
        )
        self._clear_requested = False
        self._scanning = False
        self.setWindowTitle("MIDI Control Assignment")
        self.setMinimumWidth(420)

        self.control_label = QLabel(f"Control: {control_name}")
        self.assignment_label = QLabel()
        self.assignment_label.setWordWrap(True)
        self.detected_label = QLabel("No MIDI message detected.")
        self.detected_label.setWordWrap(True)
        self.type_combo = SafeComboBox()
        self.type_combo.setObjectName("midi-assignment-type")
        for type_id in SWITCH_TYPES:
            self.type_combo.addItem(_TYPE_LABELS[type_id], type_id)
        self.type_combo.setCurrentIndex(SWITCH_TYPES.index(switch_type))
        self.host_note_label = QLabel()
        self.host_note_label.setObjectName("midi-host-note")
        self.output_combo = SafeComboBox()
        self.output_combo.setObjectName("midi-assignment-output")
        for label, kind in _OUTPUTS:
            self.output_combo.addItem(label, kind)
        self.output_channel = SafeSpinBox()
        self.output_channel.setObjectName("midi-output-channel")
        self.output_channel.setRange(1, 16)
        self.output_number = SafeSpinBox()
        self.output_number.setObjectName("midi-output-number")
        self.output_number.setRange(0, _OUTPUT_HIGHEST["nrpn"])
        if output is not None:
            self.output_combo.setCurrentIndex(
                self.output_combo.findData(output.kind)
            )
            self.output_channel.setValue(output.channel)
            self.output_number.setValue(output.number)
        self.allow_all_devices = QCheckBox(
            "Allow all connected MIDI input devices"
        )
        self.allow_all_devices.setChecked(
            assignment is None or assignment.device_ids is None
        )
        self.host_confirms_checkbox = QCheckBox("Receive host confirmation")
        self.host_confirms_checkbox.setChecked(self._host_confirms)
        self.device_list = QListWidget()
        self._populate_devices(assignment.device_ids if assignment else None)

        self.scan_button = QPushButton("Scan")
        self.scan_button.clicked.connect(self._start_scan)
        self.clear_button = QPushButton("Clear assignment")
        self.clear_button.clicked.connect(self._clear_assignment)
        self.allow_all_devices.toggled.connect(self.device_list.setDisabled)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._save_assignment)
        buttons.rejected.connect(self.reject)

        self.output_channel_label = QLabel("Output channel:")
        self.output_number_label = QLabel("Output number:")
        form = QFormLayout()
        form.addRow("Message type:", self.type_combo)
        form.addRow("Output:", self.output_combo)
        form.addRow(self.output_channel_label, self.output_channel)
        form.addRow(self.output_number_label, self.output_number)

        layout = QVBoxLayout(self)
        layout.addWidget(self.control_label)
        layout.addWidget(self.assignment_label)
        layout.addWidget(self.detected_label)
        layout.addWidget(self.scan_button)
        layout.addLayout(form)
        layout.addWidget(self.host_note_label)
        layout.addWidget(QLabel("Authorized devices:"))
        layout.addWidget(self.allow_all_devices)
        layout.addWidget(self.device_list, 1)
        layout.addWidget(self.host_confirms_checkbox)
        layout.addWidget(self.clear_button)
        layout.addWidget(buttons)
        self.device_list.setDisabled(self.allow_all_devices.isChecked())
        self.type_combo.currentIndexChanged.connect(self._update_type_widgets)
        self.output_combo.currentIndexChanged.connect(
            self._update_output_widgets
        )
        self._update_type_widgets()
        self._update_output_widgets()
        self._update_assignment_label(assignment)

        self.midi_service.assignment_scan_result.connect(
            self._assignment_scan_result
        )
        self.midi_service.scan_state_changed.connect(self._scan_state_changed)

    def assignment(self) -> MidiControlAssignment | None:
        if self._clear_requested:
            return None
        switch_type = self.type_combo.currentData()
        kind = _TYPE_KINDS[switch_type]
        detected = self._input
        if detected is not None and detected[0] != kind:
            detected = None
        fields: dict = {"type": switch_type}
        if switch_type == DEFAULT_TYPE:
            # The note is the input; without one, the host note becomes it.
            note = detected[1:3] if detected else self._host_note
            if note is None:
                return None
        else:
            if detected is None:
                return None
            note = self._host_note or (None, None)
            _, channel, number, sysex = detected
            fields.update(input_channel=channel, number=number, sysex=sysex)
        output = self.output_combo.currentData()
        if output is not None:
            fields["output"] = (
                SwitchOutput(
                    output,
                    self.output_channel.value(),
                    self.output_number.value(),
                )
                if output in _OUTPUT_HIGHEST
                else self._silent_output
            )
        device_ids = None
        if not self.allow_all_devices.isChecked():
            device_ids = [
                self.device_list.item(index).data(Qt.ItemDataRole.UserRole)
                for index in range(self.device_list.count())
                if self.device_list.item(index).checkState()
                == Qt.CheckState.Checked
            ]
        return MidiControlAssignment(
            *note,
            device_ids,
            host_confirms=self.host_confirms_checkbox.isChecked(),
            **fields,
        )

    def _populate_devices(self, authorized_ids: list[str] | None) -> None:
        known_ids: set[str] = set()
        for info in self.midi_service.device_infos:
            self._add_device(info.device_id, info.name, authorized_ids)
            known_ids.add(info.device_id)
        for device_id in authorized_ids or []:
            if device_id not in known_ids:
                self._add_device(device_id, device_id, authorized_ids)

    def _add_device(
        self,
        device_id: str,
        name: str,
        authorized_ids: list[str] | None,
    ) -> None:
        item = QListWidgetItem(f"{name} ({device_id})", self.device_list)
        item.setData(Qt.ItemDataRole.UserRole, device_id)
        item.setFlags(
            item.flags()
            | Qt.ItemFlag.ItemIsUserCheckable
            | Qt.ItemFlag.ItemIsEnabled
        )
        item.setCheckState(
            Qt.CheckState.Checked
            if authorized_ids is not None and device_id in authorized_ids
            else Qt.CheckState.Unchecked
        )

    def _update_assignment_label(
        self, assignment: MidiControlAssignment | None
    ) -> None:
        """What is stored now; detection and edits do not change it."""
        if assignment is None or self._input is None:
            text = "Unassigned"
        elif assignment.type == DEFAULT_TYPE:
            text = f"MIDI channel {assignment.channel}, note {assignment.note}"
        else:
            text = f"MIDI {_describe(*self._input)}"
        self.assignment_label.setText(f"Current assignment: {text}")

    @Slot()
    def _update_type_widgets(self) -> None:
        typed = self.type_combo.currentData() != DEFAULT_TYPE
        self.host_confirms_checkbox.setEnabled(not typed)
        self.host_note_label.setVisible(typed and self._host_note is not None)
        if self._host_note is not None:
            channel, note = self._host_note
            self.host_note_label.setText(
                f"Host note: channel {channel}, note {note}"
            )

    @Slot()
    def _update_output_widgets(self) -> None:
        kind = self.output_combo.currentData()
        shown = kind in _OUTPUT_HIGHEST
        if shown:
            self.output_number.setMaximum(_OUTPUT_HIGHEST[kind])
        for widget in (
            self.output_channel_label,
            self.output_channel,
            self.output_number_label,
            self.output_number,
        ):
            widget.setVisible(shown)

    @Slot()
    def _start_scan(self) -> None:
        if not self.midi_service.scan_for_control_assignment(
            self.control_id
        ):
            self.detected_label.setText(
                "Could not start scanning. Another MIDI operation may be active."
            )
            return
        self._scanning = True
        self.detected_label.setText("Listening for a MIDI message...")

    @Slot(str, object, object)
    def _assignment_scan_result(
        self, control_id: str, info: MidiDeviceInfo, message: list[int]
    ) -> None:
        if control_id != self.control_id:
            return
        event = decode_bytes(message)
        if event is None:
            return
        kind = "note" if event.kind.startswith("note_") else event.kind
        if kind == "sysex":
            self._input = (kind, None, None, event.sysex)
        else:
            self._input = (kind, event.channel, event.number, None)
        # The behaviour is kept when it listens to the same kind of message.
        if _TYPE_KINDS[self.type_combo.currentData()] != kind:
            self.type_combo.setCurrentIndex(
                SWITCH_TYPES.index(_DEFAULT_TYPES[kind])
            )
        if (
            self.type_combo.currentData() == DEFAULT_TYPE
            and self._host_note is not None
        ):
            # A note assignment got a new note: that is its host note now.
            self._host_note = (event.channel, event.number)
        self._update_type_widgets()
        self.detected_label.setText(
            f"Detected {_describe(*self._input)} "
            f"from {info.name}. Save to confirm."
        )
        if not any(
            self.device_list.item(index).data(Qt.ItemDataRole.UserRole)
            == info.device_id
            for index in range(self.device_list.count())
        ):
            self._add_device(info.device_id, info.name, [])
        if not self.allow_all_devices.isChecked():
            self._set_device_authorized(info.device_id, True)

    def _set_device_authorized(self, device_id: str, authorized: bool) -> None:
        for index in range(self.device_list.count()):
            item = self.device_list.item(index)
            if item.data(Qt.ItemDataRole.UserRole) == device_id:
                item.setCheckState(
                    Qt.CheckState.Checked
                    if authorized
                    else Qt.CheckState.Unchecked
                )
                return

    @Slot(bool, str)
    def _scan_state_changed(self, active: bool, kind: str) -> None:
        if kind == "control assignment scan":
            self._scanning = active
            self.scan_button.setEnabled(not active)

    def _save_assignment(self) -> None:
        assignment = self.assignment()
        if assignment is None:
            name = _KIND_NAMES[_TYPE_KINDS[self.type_combo.currentData()]]
            show_warning(
                self,
                "MIDI Control Assignment",
                f"Scan for a MIDI {name} message before saving an assignment.",
            )
            return
        if assignment.device_ids == []:
            show_warning(
                self,
                "MIDI Control Assignment",
                "Select at least one authorized MIDI input device.",
            )
            return
        self.accept()

    def _clear_assignment(self) -> None:
        self._clear_requested = True
        self.accept()

    def done(self, result: int) -> None:
        if self._scanning:
            self.midi_service.cancel_automatic_scan()
        for signal, slot in (
            (self.midi_service.assignment_scan_result,
             self._assignment_scan_result),
            (self.midi_service.scan_state_changed, self._scan_state_changed),
        ):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        super().done(result)
