from collections.abc import Callable

from PySide6.QtWidgets import (
    QCheckBox,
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

from organizer.models import VOICE_TYPE_LABELS, Voice, VoiceType
from organizer.models.voice_types import normalize_footage
from organizer.ui.widgets.safe_inputs import SafeComboBox


class VoiceDialog(QDialog):
    def __init__(self, voice: Voice | None = None, parent=None,
                 fit_action: Callable[[], None] | None = None,
                 fit_status: Callable[[], str] | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Voice settings")
        self.name_input = QLineEdit(voice.name if voice else "")
        self.name_input.setObjectName("voice-name")
        self.type_input = SafeComboBox()
        self.type_input.setObjectName("voice-type")
        for voice_type in VoiceType:
            self.type_input.addItem(VOICE_TYPE_LABELS[voice_type], voice_type)
        current = voice.voice_type if voice else VoiceType.PRINCIPAL
        self.type_input.setCurrentIndex(self.type_input.findData(current))
        self.footage_input = QLineEdit(voice.footage or "" if voice else "")
        self.footage_input.setObjectName("voice-footage")
        self.footage_input.setPlaceholderText("e.g. 8 or 2 2/3")
        self.anches_input = QCheckBox("Anches")
        self.anches_input.setObjectName("voice-anches")
        self.anches_input.setChecked(bool(voice.anches) if voice else False)
        form = QFormLayout()
        form.addRow("Name", self.name_input)
        form.addRow("Type", self.type_input)
        form.addRow("Footage", self.footage_input)
        form.addRow("", self.anches_input)
        if voice is not None and fit_action is not None:
            self._add_fit_row(form, voice, fit_action, fit_status)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

    def _add_fit_row(self, form: QFormLayout, voice: Voice, fit_action, fit_status) -> None:
        button = QPushButton("Fit...")
        button.setObjectName("voice-fit")
        button.setAutoDefault(False)
        status = QLabel(fit_status() if fit_status else "")
        status.setObjectName("voice-fit-status")

        def run() -> None:
            fit_action()
            status.setText(fit_status() if fit_status else "")

        button.clicked.connect(run)
        # The fit is relative to the saved type's sound.
        self.type_input.currentIndexChanged.connect(
            lambda _index: button.setEnabled(
                VoiceType(self.type_input.currentData()) == voice.voice_type))
        row = QHBoxLayout()
        row.addWidget(button)
        row.addWidget(status, 1)
        form.addRow("Timbre", row)

    def get_values(self) -> tuple[str, VoiceType, str | None, bool]:
        name = self.name_input.text().strip()
        if not name:
            raise ValueError("A voice name is required.")
        footage = normalize_footage(self.footage_input.text())
        return (
            name,
            VoiceType(self.type_input.currentData()),
            footage,
            self.anches_input.isChecked(),
        )
