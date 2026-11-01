from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLineEdit,
    QVBoxLayout,
)

from organizer.models import Voice


class VoiceDialog(QDialog):
    def __init__(self, voice: Voice | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Voice settings")
        self.name_input = QLineEdit(voice.name if voice else "")
        message = voice.midi_message if voice else [0x90, 60, 100]
        self.message_input = QLineEdit(" ".join(f"{item:02X}" for item in message))
        self.message_input.setPlaceholderText("90 3C 64")
        form = QFormLayout()
        form.addRow("Name", self.name_input)
        form.addRow("MIDI message (hex bytes)", self.message_input)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

    def get_values(self) -> tuple[str, list[int]]:
        values = [int(value, 16) for value in self.message_input.text().split()]
        if not values or any(not 0 <= value <= 255 for value in values):
            raise ValueError("Enter one or more MIDI bytes from 00 to FF.")
        name = self.name_input.text().strip()
        if not name:
            raise ValueError("A voice name is required.")
        return name, values
