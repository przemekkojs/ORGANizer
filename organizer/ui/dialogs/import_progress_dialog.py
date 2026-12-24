"""Modal progress for the import, with Stop."""
from __future__ import annotations

from PySide6.QtWidgets import QDialog, QLabel, QProgressBar, QWidget

from organizer.ui.dialogs.base_dialog import BaseDialog

_GIB = 2 ** 30
PHASE_TEXTS = {
    "headers": "Reading sample headers",
    "copy": "Copying samples",
    "pitch": "Measuring pitch",
    "write": "Writing voice files",
    "extend": "Extending compasses",
    "list": "Reading archives",
    "extract": "Unpacking archives",
}


def phase_text(progress) -> str:
    if progress.phase == "extend" and progress.name:
        place = f" ({progress.item}/{progress.items})" if progress.items else ""
        return f"Extending Compass{place} [{progress.name}]"
    return PHASE_TEXTS.get(progress.phase, progress.phase)


def detail_text(progress) -> str:
    unit = "pipes" if progress.phase == "extend" else "files"
    text = f"{progress.done} / {progress.total} {unit}"
    if progress.bytes_total:
        text += f", {progress.bytes_done / _GIB:.1f} / {progress.bytes_total / _GIB:.1f} GB"
    return text


class ImportProgressDialog(BaseDialog):
    """Closes itself on done / cancelled / failed and keeps the outcome."""

    def __init__(self, session, parent: QWidget | None = None, *,
                 title: str = "Importing samples") -> None:
        super().__init__(title, parent)
        self._session = session
        self._stopping = False
        self.outcome: tuple[str, object] | None = None
        self.phase_label = QLabel("Starting...", self.surface)
        self.phase_label.setObjectName("import-phase")
        self.progress_bar = QProgressBar(self.surface)
        self.progress_bar.setObjectName("import-progress")
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setRange(0, 0)
        self.detail_label = QLabel("", self.surface)
        self.detail_label.setObjectName("import-detail")
        for widget in (self.phase_label, self.progress_bar, self.detail_label):
            self.content_layout.addWidget(widget)
        self.import_cancel_button = self.add_button("Stop", "default")
        self.import_cancel_button.clicked.connect(self.stop)
        session.progress.connect(self.set_progress)
        session.import_done.connect(lambda m: self._finish(("done", m.report)))
        session.compass_done.connect(lambda m: self._finish(("done", m)))
        session.preview_ready.connect(lambda m: self._finish(("done", m.summary)))
        session.cancelled.connect(lambda _rid: self._finish(("cancelled", None)))
        session.failed.connect(lambda kind, msg: self._finish(("failed", (kind, msg))))

    def set_progress(self, message) -> None:
        progress = getattr(message, "progress", message)
        if self._stopping:
            return
        self.phase_label.setText(phase_text(progress))
        self.detail_label.setText(detail_text(progress))
        if progress.bytes_total:
            # QProgressBar is 32-bit: sample sets are bigger than 2 GiB
            self.progress_bar.setRange(0, 1000)
            self.progress_bar.setValue(
                min(1000, progress.bytes_done * 1000 // progress.bytes_total))
        elif progress.total:
            self.progress_bar.setRange(0, progress.total)
            self.progress_bar.setValue(min(progress.done, progress.total))
        else:
            self.progress_bar.setRange(0, 0)

    def stop(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        self.import_cancel_button.setEnabled(False)
        self.phase_label.setText("Stopping...")
        self.progress_bar.setRange(0, 0)
        self._session.cancel()

    def reject(self) -> None:  # the title-bar button and Esc act like Stop
        if self.outcome is None:
            self.stop()
        else:
            super().reject()

    def _finish(self, outcome: tuple[str, object]) -> None:
        if self.outcome is not None:
            return
        self.outcome = outcome
        self.done(QDialog.DialogCode.Accepted)
