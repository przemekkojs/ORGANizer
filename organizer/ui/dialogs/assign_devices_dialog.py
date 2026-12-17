"""After "Create from samples": give the new keyboards their MIDI devices."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtWidgets import QDialog, QFormLayout, QLabel, QWidget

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
        for keyboard in organ_service.state.keyboards:
            if is_assigned(keyboard.device_id):
                continue
            combo = DeviceComboBox()
            combo.set_devices(midi_service.device_infos, midi_service.device_status, None,
                              placeholder="(no device)")
            combo.setObjectName(f"assign-device-{keyboard.object_id}")
            self.combos[keyboard.object_id] = combo
            form.addRow(keyboard.name, combo)
        self.content_layout.addLayout(form)
        self.add_button("Assign later", "default", result=QDialog.DialogCode.Rejected)
        self.assign_button = self.add_button("Assign", "confirm", default=True)
        self.assign_button.clicked.connect(self._accept)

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
