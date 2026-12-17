"""What an import did: counts, tuning, skipped files, extension notes, profile notes."""
from __future__ import annotations

from PySide6.QtWidgets import QDialog, QLabel, QListWidget, QListWidgetItem, QWidget

from organizer.ui.dialogs.base_dialog import BaseDialog
from organizer.ui.theming.manager import current_theme_manager

_GIB = 2 ** 30


class ImportReportDialog(BaseDialog):
    def __init__(self, report, parent: QWidget | None = None, *,
                 notes: tuple[str, ...] = ()) -> None:
        super().__init__("Import finished", parent)
        self.setMinimumWidth(520)
        self.summary_label = QLabel(
            f"{len(report.voices)} voices imported into {report.folder}: "
            f"{report.copied_files} files, {report.copied_bytes / _GIB:.1f} GB.",
            self.surface)
        self.summary_label.setObjectName("import-report-summary")
        self.summary_label.setWordWrap(True)
        tuning = report.tuning
        self.tuning_label = QLabel(
            f"Source tuning: A = {tuning.a4_hz:.2f} Hz ({tuning.source})", self.surface)
        self.tuning_label.setObjectName("import-report-tuning")
        self.content_layout.addWidget(self.summary_label)
        self.content_layout.addWidget(self.tuning_label)

        manager = current_theme_manager()
        self.skipped_list = QListWidget(self.surface)
        self.skipped_list.setObjectName("import-report-skipped")
        for problem in report.skipped:
            item = QListWidgetItem(problem.message)
            item.setForeground(manager.color(
                "error" if problem.severity == "error" else "warning"))
            self.skipped_list.addItem(item)
        if report.skipped:
            self.content_layout.addWidget(
                QLabel(f"{len(report.skipped)} files were skipped:", self.surface))
            self.content_layout.addWidget(self.skipped_list)
        self.note_labels = []
        for text in (*report.extension_notes, *notes):
            label = QLabel(text, self.surface)
            label.setObjectName("import-report-note")
            label.setWordWrap(True)
            self.content_layout.addWidget(label)
            self.note_labels.append(label)
        self.add_button("Close", "confirm", result=QDialog.DialogCode.Accepted,
                        default=True)
