"""Non-blocking progress dialog shown while the sound engine starts."""

from __future__ import annotations

from PySide6.QtWidgets import QDialog, QLabel, QProgressBar, QWidget

from organizer.ui.dialogs.base_dialog import BaseDialog


class EngineStartupDialog(BaseDialog):
    """Stage text and a progress bar; busy (indeterminate) until the first
    stage arrives. ``show_error`` replaces the bar with the error text and a
    Close button. Shown with ``show()`` (modeless): never runs its own loop."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Starting sound engine", parent, modal=False)
        self.stage_label = QLabel(self.surface)
        self.stage_label.setObjectName("dialog-message")
        self.stage_label.setWordWrap(True)
        self.progress = QProgressBar(self.surface)
        self.progress.setObjectName("engine-progress")
        self.progress.setTextVisible(False)
        self.error_label = QLabel(self.surface)
        self.error_label.setObjectName("dialog-error")
        self.error_label.setWordWrap(True)
        self.content_layout.addWidget(self.stage_label)
        self.content_layout.addWidget(self.progress)
        self.content_layout.addWidget(self.error_label)
        self.close_action = self.add_button(
            "Close", "default", result=QDialog.DialogCode.Rejected, default=True
        )
        self.reset()

    def reset(self) -> None:
        """Back to the initial busy state (a new start attempt)."""
        self.setWindowTitle("Starting sound engine")
        self.title_label.setText("Starting sound engine")
        self.stage_label.setText("Starting the sound engine...")
        self.progress.setRange(0, 0)  # busy until the first stage
        self.progress.show()
        self.error_label.clear()
        self.error_label.hide()
        self.close_action.hide()

    def set_stage(self, text: str, fraction: float) -> None:
        self.stage_label.setText(text)
        self.progress.setRange(0, 100)
        self.progress.setValue(round(max(0.0, min(1.0, float(fraction))) * 100))

    def show_error(self, text: str) -> None:
        self.title_label.setText("Sound engine failed")
        self.setWindowTitle("Sound engine failed")
        self.stage_label.setText(
            "The sound engine could not start. ORGANizer continues without sound."
        )
        self.progress.setRange(0, 100)  # stop the busy animation
        self.progress.hide()
        self.error_label.setText(f"Error: {text}" if text else "Unknown error")
        self.error_label.show()
        self.close_action.show()
        self.close_action.setFocus()
