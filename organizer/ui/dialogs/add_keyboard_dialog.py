from PySide6.QtCore import Slot
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from midi.device import MidiDeviceInfo
from organizer.services.midi_service import MidiService
from organizer.ui.widgets.device_combo import DeviceComboBox
from organizer.ui.widgets.safe_inputs import SafeComboBox


class AddKeyboardDialog(QDialog):
    def __init__(
        self,
        midi_service: MidiService,
        devices: tuple[MidiDeviceInfo, ...],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.midi_service = midi_service
        self.setWindowTitle("Add Keyboard")
        self.setMinimumWidth(420)

        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("e.g. Great")
        self.type_input = SafeComboBox()
        self.type_input.addItems(["Manual", "Pedal"])
        self.device_input = DeviceComboBox()
        self.status_label = QLabel("Idle")
        self.scan_button = QPushButton("Scan Automatically")

        form = QFormLayout()
        form.addRow("Name", self.name_input)
        form.addRow("Keyboard type", self.type_input)
        form.addRow("MIDI device", self.device_input)
        scan_row = QHBoxLayout()
        scan_row.addWidget(self.scan_button)
        scan_row.addWidget(self.status_label, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Add Keyboard")

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addLayout(scan_row)
        layout.addWidget(buttons)

        self.device_input.set_devices(
            devices, midi_service.device_status, selected_id=None
        )
        self.scan_button.clicked.connect(midi_service.scan_automatically)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        midi_service.device_detected.connect(self._device_detected)
        midi_service.scan_state_changed.connect(self._scan_state_changed)
        midi_service.status_changed.connect(self._status_changed)

    @property
    def keyboard_name(self) -> str:
        return self.name_input.text().strip()

    @property
    def keyboard_type(self) -> str:
        return self.type_input.currentText()

    @property
    def device_id(self) -> str:
        return self.device_input.selected_device_id

    @Slot(object)
    def _device_detected(self, info: MidiDeviceInfo) -> None:
        self.device_input.set_devices(
            self.midi_service.device_infos,
            self.midi_service.is_connected,
            info.device_id,
        )
        self.status_label.setText(f"Detected {info.name}")

    @Slot(bool, str)
    def _scan_state_changed(self, active: bool, kind: str) -> None:
        if kind != "automatic scan":
            return
        self.scan_button.setEnabled(not active)
        if active:
            self.status_label.setText("Waiting for the first MIDI message...")

    @Slot(str)
    def _status_changed(self, status: str) -> None:
        if not self.midi_service.scanning:
            self.status_label.setText(status)

    def reject(self) -> None:
        if self.midi_service.scanning:
            self.midi_service.cancel_automatic_scan()
        super().reject()
