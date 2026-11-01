from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLineEdit,
    QSpinBox,
    QVBoxLayout,
)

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

        form = QFormLayout()
        form.addRow("Name", self.name_input)
        form.addRow("MIDI device", self.device_input)
        form.addRow("MIDI CC", self.cc_input)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

    @property
    def object_name(self) -> str:
        return self.name_input.text().strip()

    @property
    def device_id(self) -> str:
        return self.device_input.selected_device_id

    @property
    def cc(self) -> int:
        return self.cc_input.value()
