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
        form = QFormLayout()
        form.addRow("Name", self.name_input)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

    def get_values(self) -> str:
        name = self.name_input.text().strip()
        if not name:
            raise ValueError("A voice name is required.")
        return name
