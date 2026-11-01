from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)
from PySide6.QtCore import Slot

from midi.device import MidiDeviceInfo
from organizer.services.midi_service import MidiService
from organizer.ui.widgets.device_combo import DeviceComboBox


class AddControllerDialog(QDialog):
    def __init__(
        self,
        title: str,
        midi_service: MidiService,
        devices: tuple[MidiDeviceInfo, ...],
        *,
        default_name: str,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.midi_service = midi_service
        self.message_kind = "note" if title == "Combinations" else "cc"
        self.setWindowTitle(f"Add {title}")
        self.setMinimumWidth(400)
        self.name_input = QLineEdit(default_name)
        self.device_input = DeviceComboBox()
        self.device_input.set_devices(
            devices, midi_service.device_status, selected_id=None
        )
        self.cc_input = QSpinBox()
        self.cc_input.setRange(0, 127)
        self.cc_input.setValue(11)
        self.note_input = QSpinBox()
        self.note_input.setRange(0, 127)
        self.note_input.setValue(60)
        self.scan_button = QPushButton(
            "Scan for MIDI Note"
            if self.message_kind == "note"
            else "Scan for MIDI CC"
        )
        self.scan_status = QLabel("Idle")

        form = QFormLayout()
        form.addRow("Name", self.name_input)
        form.addRow("MIDI device", self.device_input)
        if self.message_kind == "note":
            form.addRow("MIDI note", self.note_input)
        else:
            form.addRow("MIDI CC", self.cc_input)
        scan_row = QHBoxLayout()
        scan_row.addWidget(self.scan_button)
        scan_row.addWidget(self.scan_status, 1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addLayout(scan_row)
        layout.addWidget(buttons)
        self.scan_button.clicked.connect(self._scan)
        midi_service.scan_result.connect(self._scan_result)
        midi_service.scan_state_changed.connect(self._scan_state_changed)
        midi_service.status_changed.connect(self._status_changed)

    @property
    def object_name(self) -> str:
        return self.name_input.text().strip()

    @property
    def device_id(self) -> str:
        return self.device_input.selected_device_id

    @property
    def cc(self) -> int:
        return self.cc_input.value()

    @property
    def note(self) -> int:
        return self.note_input.value()

    def _scan(self) -> None:
        if self.message_kind == "note":
            self.midi_service.scan_for_note()
        else:
            self.midi_service.scan_for_cc()

    @Slot(str, object, object)
    def _scan_result(self, kind, info: MidiDeviceInfo, message: list[int]) -> None:
        expected = "note scan" if self.message_kind == "note" else "CC scan"
        if kind != expected:
            return
        self.device_input.set_devices(
            self.midi_service.device_infos,
            self.midi_service.device_status,
            info.device_id,
        )
        if self.message_kind == "note":
            self.note_input.setValue(message[1])
        else:
            self.cc_input.setValue(message[1])
        self.scan_status.setText(f"Detected {info.name}")

    @Slot(bool, str)
    def _scan_state_changed(self, active: bool, kind: str) -> None:
        expected = "note scan" if self.message_kind == "note" else "CC scan"
        if kind != expected:
            return
        self.scan_button.setEnabled(not active)
        if active:
            self.scan_status.setText("Waiting for matching MIDI input...")

    @Slot(str)
    def _status_changed(self, status: str) -> None:
        if not self.midi_service.scanning:
            self.scan_status.setText(status)

    def reject(self) -> None:
        if self.midi_service.scanning:
            self.midi_service.cancel_automatic_scan()
        super().reject()
