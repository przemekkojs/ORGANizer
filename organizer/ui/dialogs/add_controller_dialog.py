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
from organizer.ui.widgets.safe_inputs import SafeSpinBox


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
        self.is_combination = title == "Combinations"
        self.setWindowTitle(f"Add {title}")
        self.setMinimumWidth(400)
        self.name_input = QLineEdit(default_name)
        self.device_input = DeviceComboBox()
        self.device_input.set_devices(
            devices, midi_service.device_status, selected_id=None
        )
        self.cc_input: QSpinBox | None = None
        self.scan_button: QPushButton | None = None
        self.scan_status: QLabel | None = None

        form = QFormLayout()
        form.addRow("Name", self.name_input)
        form.addRow("MIDI device", self.device_input)
        if not self.is_combination:
            self.cc_input = SafeSpinBox()
            self.cc_input.setRange(0, 127)
            self.cc_input.setValue(11)
            form.addRow("MIDI CC", self.cc_input)
            self.scan_button = QPushButton("Scan for MIDI CC")
            self.scan_status = QLabel("Idle")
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
        if not self.is_combination:
            layout.addLayout(scan_row)
        layout.addWidget(buttons)
        if self.scan_button is not None:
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
        if self.cc_input is None:
            raise RuntimeError("Combinations do not have a MIDI CC")
        return self.cc_input.value()

    def _scan(self) -> None:
        if not self.is_combination:
            self.midi_service.scan_for_cc()

    @Slot(str, object, object)
    def _scan_result(self, kind, info: MidiDeviceInfo, message: list[int]) -> None:
        if kind != "CC scan" or self.cc_input is None:
            return
        self.device_input.set_devices(
            self.midi_service.device_infos,
            self.midi_service.device_status,
            info.device_id,
        )
        self.cc_input.setValue(message[1])
        if self.scan_status is not None:
            self.scan_status.setText(f"Detected {info.name}")

    @Slot(bool, str)
    def _scan_state_changed(self, active: bool, kind: str) -> None:
        if kind != "CC scan" or self.scan_button is None:
            return
        self.scan_button.setEnabled(not active)
        if active and self.scan_status is not None:
            self.scan_status.setText("Waiting for matching MIDI input...")

    @Slot(str)
    def _status_changed(self, status: str) -> None:
        if not self.midi_service.scanning and self.scan_status is not None:
            self.scan_status.setText(status)

    def reject(self) -> None:
        if self.midi_service.scanning:
            self.midi_service.cancel_automatic_scan()
        super().reject()
