"""Non-blocking progress dialog shown while the engine loads samples."""

from __future__ import annotations

from PySide6.QtWidgets import QDialog, QLabel, QProgressBar, QWidget

from organizer.ui.dialogs.base_dialog import BaseDialog

_GIB = 2 ** 30


class SampleLoadDialog(BaseDialog):
    """Stage text, a progress bar, "Stop loading" and (after a failure) Close."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Loading samples", parent, modal=False)
        self.stage_label = QLabel(self.surface)
        self.stage_label.setObjectName("dialog-message")
        self.stage_label.setWordWrap(True)
        self.progress = QProgressBar(self.surface)
        self.progress.setObjectName("sample-load-progress")
        self.progress.setRange(0, 1000)
        self.progress.setFormat("%p%")
        self.progress.setTextVisible(True)
        self.error_label = QLabel(self.surface)
        self.error_label.setObjectName("dialog-error")
        self.error_label.setWordWrap(True)
        self.content_layout.addWidget(self.stage_label)
        self.content_layout.addWidget(self.progress)
        self.content_layout.addWidget(self.error_label)
        self.load_cancel_button = self.add_button("Stop loading", "default")
        self.close_action = self.add_button(
            "Close", "default", result=QDialog.DialogCode.Rejected, default=True)
        self.reset()

    def reset(self) -> None:
        self.setWindowTitle("Loading samples")
        self.title_label.setText("Loading samples")
        self.stage_label.setText("Loading samples...")
        self.progress.setValue(0)
        self.progress.show()
        self.error_label.clear()
        self.error_label.hide()
        self.load_cancel_button.show()
        self.load_cancel_button.setEnabled(True)
        self.close_action.hide()

    def set_progress(self, p) -> None:
        if p.phase == "headers":
            self.stage_label.setText("Reading voice files...")
            self._set_fraction(p.done, p.total)
        elif p.phase == "free":
            self.stage_label.setText("Freeing samples...")
            self.progress.setValue(0)
        else:
            self.stage_label.setText(
                f"Loading samples: {p.done} / {p.total} files, "
                f"{p.bytes_done / _GIB:.1f} / {p.bytes_total / _GIB:.1f} GB")
            self._set_fraction(p.bytes_done, p.bytes_total)

    def _set_fraction(self, done: int, total: int) -> None:
        """Per-mille scale: byte counts exceed the 32-bit range of QProgressBar."""
        fraction = min(1.0, done / total) if total > 0 else 0.0
        self.progress.setValue(int(fraction * 1000))

    def show_result(self, finished) -> None:
        if finished.status in ("ok", "cancelled"):
            self.done(QDialog.DialogCode.Accepted)
            return
        self.show_error_text(finished.message)

    def show_error_text(self, text: str) -> None:
        self.title_label.setText("Samples not loaded")
        self.setWindowTitle("Samples not loaded")
        self.stage_label.setText("The samples could not be loaded.")
        self.progress.hide()
        self.error_label.setText(text or "Unknown error")
        self.error_label.show()
        self.load_cancel_button.hide()
        self.close_action.show()
        self.close_action.setFocus()
