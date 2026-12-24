"""After "Create from samples": give the new keyboards their MIDI devices."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtWidgets import (
    QDialog, QFormLayout, QHBoxLayout, QLabel, QPushButton, QWidget)

from organizer.models import is_assigned
from organizer.ui.dialogs.base_dialog import BaseDialog
from organizer.ui.widgets.device_combo import DeviceComboBox


class AssignDevicesDialog(BaseDialog):
    def __init__(self, organ_service, midi_service,
                 assign: Callable[[object, str, int], None],
                 parent: QWidget | None = None) -> None:
        super().__init__("Assign MIDI keyboards", parent)
        self._organ = organ_service
        self._midi = midi_service
        self._assign = assign
        intro = QLabel("The new instrument is silent until its keyboards have MIDI devices.",
                       self.surface)
        intro.setObjectName("dialog-message")
        intro.setWordWrap(True)
        self.content_layout.addWidget(intro)
        form = QFormLayout()
        self.combos: dict[str, DeviceComboBox] = {}
        self.scan_buttons: dict[str, QPushButton] = {}
        self._names: dict[str, str] = {}
        self._scanning: str | None = None  # the keyboard being scanned for
        for keyboard in organ_service.state.keyboards:
            if is_assigned(keyboard.device_id):
                continue
            combo = DeviceComboBox()
            combo.set_devices(midi_service.device_infos, midi_service.device_status, None,
                              placeholder="(no device)")
            combo.setObjectName(f"assign-device-{keyboard.object_id}")
            self.combos[keyboard.object_id] = combo
            self._names[keyboard.object_id] = keyboard.name
            scan = QPushButton("Scan", self.surface)
            scan.setObjectName(f"assign-scan-{keyboard.object_id}")
            scan.setAutoDefault(False)
            scan.clicked.connect(
                lambda _checked=False, item=keyboard.object_id: self._scan(item))
            self.scan_buttons[keyboard.object_id] = scan
            row = QHBoxLayout()
            row.addWidget(combo, 1)
            row.addWidget(scan)
            form.addRow(keyboard.name, row)
        self.content_layout.addLayout(form)
        self.scan_status = QLabel("", self.surface)
        self.scan_status.setObjectName("assign-scan-status")
        self.scan_status.setWordWrap(True)
        self.content_layout.addWidget(self.scan_status)
        midi_service.device_detected.connect(self._device_detected)
        midi_service.scan_state_changed.connect(self._scan_state_changed)
        self.add_button("Assign later", "default", result=QDialog.DialogCode.Rejected)
        self.assign_button = self.add_button("Assign", "confirm", default=True)
        self.assign_button.clicked.connect(self._accept)

    def _scan(self, object_id: str) -> None:
        if self._scanning == object_id:
            self._midi.cancel_automatic_scan()
            return
        if self._midi.scanning and self._scanning is None:
            self.scan_status.setText("Another MIDI operation is running. Try again.")
            return
        self._scanning = object_id
        if not self._midi.scan_automatically():
            self._scanning = None
            self.scan_status.setText("Another MIDI operation is running. Try again.")

    def _device_detected(self, info) -> None:
        target = self._scanning
        if target is None:
            return
        for object_id, combo in self.combos.items():
            selected = info.device_id if object_id == target else combo.selected_device_id
            combo.set_devices(self._midi.device_infos, self._midi.device_status,
                              selected or None, placeholder="(no device)")
        self.scan_status.setText(f"Detected {info.name} for {self._names[target]}.")

    def _scan_state_changed(self, active: bool, kind: str) -> None:
        if kind != "automatic scan" or self._scanning is None:
            return
        for object_id, button in self.scan_buttons.items():
            mine = object_id == self._scanning
            button.setText("Cancel scan" if active and mine else "Scan")
            button.setEnabled(not active or mine)
        if active:
            self.scan_status.setText(
                f"Press a key on the keyboard for {self._names[self._scanning]}...")
        else:
            if not self.scan_status.text().startswith("Detected"):
                self.scan_status.setText("")
            self._scanning = None

    def done(self, code) -> None:  # noqa: N802
        if self._scanning is not None:
            self._scanning = None
            self._midi.cancel_automatic_scan()
        for signal, slot in (
                (self._midi.device_detected, self._device_detected),
                (self._midi.scan_state_changed, self._scan_state_changed)):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        super().done(code)

    def _accept(self) -> None:
        by_id = {k.object_id: k for k in self._organ.state.keyboards}
        for object_id, combo in self.combos.items():
            device_id = combo.selected_device_id
            keyboard = by_id.get(object_id)
            if not device_id or keyboard is None:
                continue
            try:
                channel = self._midi.suggested_channel(device_id, keyboard.object_id)
            except ValueError:
                channel = keyboard.channel
            self._assign(keyboard, device_id, channel)
        self._midi.ensure_assigned_devices()
        self.accept()
