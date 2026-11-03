from PySide6.QtCore import Slot
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from midi import MidiDeviceInfo, MidiEndpointInfo
from organizer.services.midi_service import MidiService


class MidiDevicesDialog(QDialog):
    def __init__(self, midi_service: MidiService, parent=None) -> None:
        super().__init__(parent)
        self.midi_service = midi_service
        self.setWindowTitle("MIDI Device Endpoints")
        self.setMinimumSize(720, 420)
        self._statuses: dict[str, tuple[QLabel, QLabel]] = {}
        self._endpoint_controls: dict[str, tuple[QComboBox, QComboBox, QPushButton]] = {}
        self._echo_toggles: dict[str, QCheckBox] = {}

        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("Logical device name")
        add_button = QPushButton("Add Device")
        add_button.clicked.connect(self._add_device)
        add_row = QHBoxLayout()
        add_row.addWidget(self.name_input, 1)
        add_row.addWidget(add_button)

        self.device_list = QWidget()
        self.device_layout = QVBoxLayout(self.device_list)
        self.device_layout.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.device_list)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout = QVBoxLayout(self)
        layout.addLayout(add_row)
        layout.addWidget(scroll, 1)
        layout.addWidget(buttons)
        midi_service.devices_changed.connect(self._refresh_statuses)
        self._render_devices()

    def _render_devices(self) -> None:
        while self.device_layout.count():
            item = self.device_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._statuses.clear()
        self._endpoint_controls.clear()
        self._echo_toggles.clear()

        for info in self.midi_service.device_infos:
            row = QFormLayout()
            input_combo = self._endpoint_combo(
                self.midi_service.input_endpoints,
                info.input_id,
                info.input_name,
            )
            output_combo = self._endpoint_combo(
                self.midi_service.output_endpoints,
                info.output_id,
                info.output_name,
            )
            input_status = QLabel()
            output_status = QLabel()
            self._set_status_labels(info.device_id, input_status, output_status)
            input_row = QHBoxLayout()
            input_row.addWidget(input_combo, 1)
            input_row.addWidget(input_status)
            input_connected = self.midi_service.is_input_connected(info.device_id)
            input_registered = self.midi_service.is_registered(info.device_id)
            input_button = QPushButton(
                "Disconnect"
                if input_connected
                else "Reconnect"
                if input_registered
                else "Connect"
            )
            input_button.setEnabled(
                info.input_name is not None
                and input_registered
            )
            input_button.setProperty("endpoint_device_id", info.device_id)
            input_button.setProperty("endpoint_direction", "input")
            input_button.clicked.connect(self._endpoint_button_clicked)
            input_row.addWidget(input_button)
            output_row = QHBoxLayout()
            output_row.addWidget(output_combo, 1)
            output_row.addWidget(output_status)
            output_connected = self.midi_service.is_output_connected(info.device_id)
            output_registered = self.midi_service.is_registered(info.device_id)
            output_button = QPushButton(
                "Disconnect"
                if output_connected
                else "Reconnect"
                if output_registered
                else "Connect"
            )
            output_button.setEnabled(
                info.output_name is not None
                and output_registered
            )
            output_button.setProperty("endpoint_device_id", info.device_id)
            output_button.setProperty("endpoint_direction", "output")
            output_button.clicked.connect(self._endpoint_button_clicked)
            output_row.addWidget(output_button)
            row.addRow(f"{info.name} — Input Port", input_row)
            row.addRow("Output Port", output_row)
            apply_button = QPushButton("Apply Endpoint Assignments")
            apply_button.setProperty("endpoint_device_id", info.device_id)
            apply_button.clicked.connect(self._apply_button_clicked)
            row.addRow("", apply_button)
            echoes = QCheckBox("Echoes MIDI back (confirms changes)")
            echoes.setToolTip(
                "Tick only if this device sends back every message it "
                "receives. Changes then wait for its echo; otherwise they "
                "are sent to it without confirmation."
            )
            echoes.setChecked(
                self.midi_service.organ_service.device_echoes(info.device_id)
            )
            echoes.toggled.connect(
                lambda checked, device_id=info.device_id: self._set_echoes(
                    device_id, checked
                )
            )
            row.addRow("", echoes)
            self._echo_toggles[info.device_id] = echoes
            group = QWidget()
            group.setLayout(row)
            self.device_layout.addWidget(group)
            self._statuses[info.device_id] = (input_status, output_status)
            self._endpoint_controls[info.device_id] = (
                input_combo,
                output_combo,
                apply_button,
            )

        if not self.midi_service.device_infos:
            self.device_layout.addWidget(
                QLabel("No MIDI device profiles yet. Add one or rescan MIDI.")
            )
        self.device_layout.addStretch(1)

    def _set_echoes(self, device_id: str, echoes: bool) -> None:
        try:
            self.midi_service.organ_service.set_device_echoes(device_id, echoes)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "ORGANizer", str(exc))
            return
        self.midi_service.refresh_engine_routes()

    @staticmethod
    def _endpoint_combo(
        endpoints: tuple[MidiEndpointInfo, ...],
        selected_id: str | None,
        selected_name: str | None,
    ) -> QComboBox:
        combo = QComboBox()
        combo.addItem("Not configured", None)
        selected_index = 0
        for endpoint in endpoints:
            display_name = endpoint.name
            if sum(item.name == endpoint.name for item in endpoints) > 1:
                display_name = f"{endpoint.name} ({endpoint.stable_id})"
            combo.addItem(display_name, endpoint.stable_id)
            if endpoint.stable_id == selected_id or (
                selected_id is None and endpoint.name == selected_name
            ):
                selected_index = combo.count() - 1
        combo.setCurrentIndex(selected_index)
        return combo

    def _apply_endpoints(
        self,
        info: MidiDeviceInfo,
        input_combo: QComboBox,
        output_combo: QComboBox,
        apply_button: QPushButton,
    ) -> None:
        input_combo.setEnabled(False)
        output_combo.setEnabled(False)
        apply_button.setEnabled(False)
        self.midi_service.configure_device_endpoints(
            info.device_id,
            input_combo.currentData(),
            output_combo.currentData(),
        )

    def _toggle_endpoint(self, device_id: str, direction: str) -> None:
        connected = (
            self.midi_service.is_input_connected(device_id)
            if direction == "input"
            else self.midi_service.is_output_connected(device_id)
        )
        if connected:
            self.midi_service.disconnect_endpoint(device_id, direction)
        else:
            self.midi_service.reconnect_endpoint(device_id, direction)

    @Slot(bool)
    def _endpoint_button_clicked(self, checked: bool) -> None:
        del checked
        button = self.sender()
        if button is not None:
            self._toggle_endpoint(
                button.property("endpoint_device_id"),
                button.property("endpoint_direction"),
            )

    @Slot(bool)
    def _apply_button_clicked(self, checked: bool) -> None:
        del checked
        button = self.sender()
        if not isinstance(button, QPushButton):
            return
        device_id = button.property("endpoint_device_id")
        controls = self._endpoint_controls.get(device_id)
        info = next(
            (
                item
                for item in self.midi_service.device_infos
                if item.device_id == device_id
            ),
            None,
        )
        if controls is not None and info is not None:
            self._apply_endpoints(info, controls[0], controls[1], button)

    @Slot()
    def _add_device(self) -> None:
        try:
            self.midi_service.add_device_profile(self.name_input.text())
        except ValueError as exc:
            QMessageBox.warning(self, "MIDI Device", str(exc))
            self.name_input.setFocus()
            return
        self.name_input.clear()
        self._render_devices()

    @Slot()
    def _refresh_statuses(self) -> None:
        for controls in self._endpoint_controls.values():
            for control in controls:
                control.setEnabled(True)
        for device_id, (input_label, output_label) in self._statuses.items():
            input_status, output_status = self.midi_service.endpoint_status(
                device_id
            )
            input_label.setText(input_status)
            output_label.setText(output_status)
            info = next(
                (
                    item
                    for item in self.midi_service.device_infos
                    if item.device_id == device_id
                ),
                None,
            )
            if info is not None:
                for button in self.findChildren(QPushButton):
                    if button.property("endpoint_device_id") != device_id:
                        continue
                    direction = button.property("endpoint_direction")
                    if direction not in {"input", "output"}:
                        continue
                    connected = (
                        self.midi_service.is_input_connected(device_id)
                        if direction == "input"
                        else self.midi_service.is_output_connected(device_id)
                    )
                    registered = self.midi_service.is_registered(device_id)
                    button.setText(
                        "Disconnect"
                        if connected
                        else "Reconnect"
                        if registered
                        else "Connect"
                    )
                    button.setEnabled(
                        (info.input_name if direction == "input" else info.output_name)
                        is not None
                        and registered
                    )

    def _set_status_labels(
        self, device_id: str, input_label: QLabel, output_label: QLabel
    ) -> None:
        input_status, output_status = self.midi_service.endpoint_status(device_id)
        input_label.setText(input_status)
        output_label.setText(output_status)
