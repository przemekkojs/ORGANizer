"""Pick the library voice, volume and cents of a Sampler-mode register."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDoubleSpinBox, QFormLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QWidget,
)

from organizer.models.sample_ref import (
    MAX_SAMPLE_CENTS, MAX_SAMPLE_VOLUME_DB, MIN_SAMPLE_VOLUME_DB, SampleVoiceRef,
)
from organizer.ui.dialogs.base_dialog import BaseDialog
from voicelib.library import Library
from organizer.ui.widgets.safe_inputs import SafeDoubleSpinBox


def _text(ref) -> str:
    footage = f" {ref.footage}'" if ref.footage else ""
    return f"{ref.name}{footage} - {ref.import_name}"


class SampleVoiceDialog(BaseDialog):
    def __init__(self, library_root: Path, current: SampleVoiceRef | None,
                 parent: QWidget | None = None) -> None:
        super().__init__("Sample voice", parent)
        self.setMinimumWidth(460)
        self.info_label = QLabel(self.surface)
        self.info_label.setObjectName("dialog-message")
        self.info_label.setWordWrap(True)
        self.filter_input = QLineEdit(self.surface)
        self.filter_input.setObjectName("sample-voice-filter")
        self.filter_input.setPlaceholderText("Filter by name or import")
        self.voice_list = QListWidget(self.surface)
        self.voice_list.setObjectName("sample-voice-list")
        self.volume = SafeDoubleSpinBox(self.surface)
        self.volume.setObjectName("sample-voice-volume")
        self.volume.setRange(MIN_SAMPLE_VOLUME_DB, MAX_SAMPLE_VOLUME_DB)
        self.volume.setSingleStep(0.5)
        self.volume.setSuffix(" dB")
        self.cents = SafeDoubleSpinBox(self.surface)
        self.cents.setObjectName("sample-voice-cents")
        self.cents.setRange(-MAX_SAMPLE_CENTS, MAX_SAMPLE_CENTS)
        self.cents.setSingleStep(1.0)
        self.cents.setSuffix(" cents")
        form = QFormLayout()
        form.addRow("Volume", self.volume)
        form.addRow("Tuning", self.cents)
        self.content_layout.addWidget(self.info_label)
        self.content_layout.addWidget(self.filter_input)
        self.content_layout.addWidget(self.voice_list)
        self.content_layout.addLayout(form)

        none = QListWidgetItem("(none)")
        none.setData(Qt.ItemDataRole.UserRole, None)
        self.voice_list.addItem(none)
        refs = []
        self.info_label.hide()
        root = Path(library_root)
        if not root.is_dir():
            self.info_label.setText(f"No library at {root}.")
            self.info_label.show()
        else:
            refs = sorted(Library(root).voices()[0],
                          key=lambda r: (r.import_name.lower(), r.name.lower()))
        selected = none
        for ref in refs:
            item = QListWidgetItem(_text(ref))
            item.setData(Qt.ItemDataRole.UserRole, ref)
            self.voice_list.addItem(item)
            if current and (ref.voice_id == current.library_voice_id
                            or (selected is none and ref.rel_path == current.rel_path)):
                selected = item
        if current is not None:
            self.volume.setValue(current.volume_db)
            self.cents.setValue(current.cents)
            if selected is none:
                missing = QListWidgetItem(f"(missing) {current.rel_path}")
                missing.setData(Qt.ItemDataRole.UserRole, current)
                self.voice_list.insertItem(1, missing)
                selected = missing
        self.voice_list.setCurrentItem(selected)
        self.filter_input.textChanged.connect(self._filter)
        self.add_button("Cancel", "default", result=QDialog.DialogCode.Rejected)
        self.add_button("OK", "confirm", result=QDialog.DialogCode.Accepted, default=True)

    def _filter(self, text: str) -> None:
        needle = text.strip().lower()
        for row in range(self.voice_list.count()):
            item = self.voice_list.item(row)
            data = item.data(Qt.ItemDataRole.UserRole)
            if data is None or not needle:
                item.setHidden(False)
                continue
            if isinstance(data, SampleVoiceRef):
                hay = data.rel_path.lower()
            else:
                hay = f"{data.name} {data.import_name}".lower()
            item.setHidden(needle not in hay)

    def result_ref(self) -> SampleVoiceRef | None:
        item = self.voice_list.currentItem()
        data = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        if data is None:
            return None
        voice_id = data.library_voice_id if isinstance(data, SampleVoiceRef) else data.voice_id
        rel_path = data.rel_path
        return SampleVoiceRef(voice_id, rel_path, float(self.volume.value()),
                              float(self.cents.value()))
