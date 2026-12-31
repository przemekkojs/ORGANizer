"""Find a pedal's CC and range: move it from end to end a few times."""
from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QLabel

from organizer.ui.dialogs.base_dialog import BaseDialog

MIN_SPAN = 20  # narrower than this is noise, not a pedal


class CcCalibrationDialog(BaseDialog):
    """``midi_service`` has a running calibration; ``found`` is
    ``(device_id, cc, low, high)`` once accepted."""

    def __init__(self, name: str, midi_service, parent=None) -> None:
        super().__init__(f"Scan: {name}", parent)
        self._midi = midi_service
        self.found: tuple[str, int, int, int] | None = None
        text = QLabel("Move the pedal a few times from minimum to maximum.")
        text.setWordWrap(True)
        self.content_layout.addWidget(text)
        self.seen_label = QLabel()
        self.seen_label.setObjectName("cc-calibration-seen")
        self.content_layout.addWidget(self.seen_label)
        self.add_button("Cancel", result=BaseDialog.DialogCode.Rejected)
        self.ok_button = self.add_button(
            "OK", role="confirm", result=BaseDialog.DialogCode.Accepted, default=True)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(100)
        self.finished.connect(self._done)
        self.refresh()

    def refresh(self) -> None:
        seen = self._midi.cc_calibration()
        wide = seen is not None and seen[3] - seen[2] >= MIN_SPAN
        self.seen_label.setText(
            "Nothing heard yet." if seen is None
            else f"CC {seen[1]}: {seen[2]} to {seen[3]}")
        self.ok_button.setEnabled(wide)
        self._seen = seen if wide else None

    def _done(self, result: int) -> None:
        self._timer.stop()
        if result == BaseDialog.DialogCode.Accepted:
            self.found = self._seen
        self._midi.cancel_automatic_scan()
