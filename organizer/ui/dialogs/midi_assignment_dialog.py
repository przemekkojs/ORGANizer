from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

from midi.device import MidiDeviceInfo
from organizer.ui.dialogs.messages import show_warning
from organizer.models import MidiControlAssignment
from organizer.models.organ_objects import default_host_confirms
from organizer.services.midi_service import MidiService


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
        self._channel = assignment.channel if assignment is not None else None
        self._note = assignment.note if assignment is not None else None
        self._clear_requested = False
        self._scanning = False
        self.setWindowTitle("MIDI Control Assignment")
        self.setMinimumWidth(420)

        self.control_label = QLabel(f"Control: {control_name}")
        self.assignment_label = QLabel()
        self.detected_label = QLabel("No MIDI note detected.")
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

        layout = QVBoxLayout(self)
        layout.addWidget(self.control_label)
        layout.addWidget(self.assignment_label)
        layout.addWidget(self.detected_label)
        layout.addWidget(self.scan_button)
        layout.addWidget(QLabel("Authorized devices:"))
        layout.addWidget(self.allow_all_devices)
        layout.addWidget(self.device_list, 1)
        layout.addWidget(self.host_confirms_checkbox)
        layout.addWidget(self.clear_button)
        layout.addWidget(buttons)
        self.device_list.setDisabled(self.allow_all_devices.isChecked())
        self._update_assignment_label()

        self.midi_service.assignment_scan_result.connect(
            self._assignment_scan_result
        )
        self.midi_service.scan_state_changed.connect(self._scan_state_changed)

    def assignment(self) -> MidiControlAssignment | None:
        if self._clear_requested:
            return None
        if self._channel is None or self._note is None:
            return None
        device_ids = None
        if not self.allow_all_devices.isChecked():
            device_ids = [
                self.device_list.item(index).data(Qt.ItemDataRole.UserRole)
                for index in range(self.device_list.count())
                if self.device_list.item(index).checkState()
                == Qt.CheckState.Checked
            ]
        return MidiControlAssignment(
            self._channel,
            self._note,
            device_ids,
            host_confirms=self.host_confirms_checkbox.isChecked(),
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

    def _update_assignment_label(self) -> None:
        if self._channel is None or self._note is None:
            self.assignment_label.setText("Current assignment: Unassigned")
        else:
            self.assignment_label.setText(
                f"Current assignment: MIDI channel {self._channel}, "
                f"note {self._note}"
            )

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
        self.detected_label.setText("Listening for a MIDI note...")

    @Slot(str, object, object)
    def _assignment_scan_result(
        self, control_id: str, info: MidiDeviceInfo, message: list[int]
    ) -> None:
        if control_id != self.control_id or len(message) < 3:
            return
        self._channel = (message[0] & 0x0F) + 1
        self._note = message[1]
        self.detected_label.setText(
            f"Detected channel {self._channel}, note {self._note} "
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
            show_warning(
                self,
                "MIDI Control Assignment",
                "Scan for a MIDI note before saving an assignment.",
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
