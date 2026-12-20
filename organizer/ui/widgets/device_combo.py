from collections.abc import Callable

from midi.device import MidiDeviceInfo
from organizer.ui.widgets.safe_inputs import SafeComboBox


class DeviceComboBox(SafeComboBox):
    def set_devices(
        self,
        devices: tuple[MidiDeviceInfo, ...],
        device_status: Callable[[str], str],
        selected_id: str | None,
        placeholder: str = "Select MIDI device…",
    ) -> None:
        self.blockSignals(True)
        self.clear()
        self.addItem(placeholder, "")
        found = False
        for device in sorted(devices, key=lambda item: item.name.casefold()):
            status = device_status(device.device_id)
            label = f"{device.name} — {status}"
            self.addItem(label, device.device_id)
            found = found or device.device_id == selected_id
        if selected_id and not found:
            self.addItem(f"{selected_id} — Offline (saved assignment)", selected_id)
        index = self.findData(selected_id) if selected_id else 0
        self.setCurrentIndex(max(index, 0))
        self.blockSignals(False)

    @property
    def selected_device_id(self) -> str:
        return str(self.currentData() or "")
