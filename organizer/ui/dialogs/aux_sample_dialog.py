"""What an accessory plays in Sampler mode: a library voice or WAV files."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QLabel, QListWidget, QListWidgetItem, QWidget,
)

from organizer.models.sample_ref import SampleVoiceRef
from organizer.ui.dialogs.base_dialog import BaseDialog
from organizer.ui.dialogs.library_voice_text import library_voice_text
from organizer.ui.dialogs.messages import show_warning
from sound.section import fixed
from voicelib.library import Library
from voicelib.percussion import PercussionImportError, PercussionStore

_NAMES = ("Name each file by the key that plays it: a MIDI note number (60) or "
          "C, c, c1. A missing key takes the nearest file.")
_HINTS = {
    "zimbelstern": "One WAV file, played in a loop.",
    "grancassa": "One WAV file: a single stroke.",
    "orage": "One WAV file for each pipe, named 36, 37 and 38 (C, C#, D); "
             "each is played in a loop.",
}


def _choose_wav_files(parent: QWidget) -> list[str]:
    files, _ = QFileDialog.getOpenFileNames(parent, "WAV files", "", "WAV files (*.wav)")
    return list(files)


class AuxSampleDialog(BaseDialog):
    """Accepted: ``result_ref()`` is a library voice, a set of files or None."""

    def __init__(self, library_root: Path, voice_id: int,
                 current: SampleVoiceRef | str | None, parent: QWidget | None = None,
                 choose_files: Callable[[QWidget], list[str]] = _choose_wav_files) -> None:
        item = fixed(voice_id)
        super().__init__(f"Samples: {item.name}", parent)
        self.setMinimumWidth(460)
        self._root = Path(library_root)
        self._accessory = item.key
        self._current = current
        self._choose_files = choose_files
        self._ref: SampleVoiceRef | str | None = current

        self.current_label = self._label(self._described(current))
        self._label("A voice of the library:")
        self.voice_list = QListWidget(self.surface)
        self.voice_list.setObjectName("aux-sample-voices")
        self.voice_list.setMinimumHeight(160)
        self.content_layout.addWidget(self.voice_list)
        self._label("Or WAV files. " + _HINTS.get(self._accessory, _NAMES))
        refs = Library(self._root).voices()[0] if self._root.is_dir() else []
        for ref in sorted(refs, key=lambda r: (r.import_name.lower(), r.name.lower())):
            row = QListWidgetItem(library_voice_text(ref))
            row.setData(Qt.ItemDataRole.UserRole, ref)
            self.voice_list.addItem(row)
            if isinstance(current, SampleVoiceRef) and ref.voice_id == current.library_voice_id:
                self.voice_list.setCurrentItem(row)

        self.add_button("Cancel", "default", result=QDialog.DialogCode.Rejected)
        self.remove_button = self.add_button("Remove sample", "destructive")
        self.remove_button.setEnabled(current is not None)
        self.remove_button.clicked.connect(lambda: self._finish(None))
        self.files_button = self.add_button("WAV files...", "default")
        self.files_button.clicked.connect(self._import)
        self.ok_button = self.add_button("Use voice", "confirm", default=True)
        self.ok_button.clicked.connect(self._use_voice)
        self.ok_button.setEnabled(self.voice_list.currentItem() is not None)
        self.voice_list.currentItemChanged.connect(
            lambda now, _before: self.ok_button.setEnabled(now is not None))

    def _label(self, text: str) -> QLabel:
        label = QLabel(text, self.surface)
        label.setObjectName("dialog-message")
        label.setWordWrap(True)
        self.content_layout.addWidget(label)
        return label

    def _described(self, current) -> str:
        if current is None:
            return "No sample: it cannot sound."
        if isinstance(current, SampleVoiceRef):
            return f"Now: the library voice {current.rel_path}"
        count = len(PercussionStore(self._root).files(current))
        if not count:
            return "Now: WAV files that are missing from the library folder."
        return f"Now: {count} WAV file{'s' if count > 1 else ''}."

    def _finish(self, ref: SampleVoiceRef | str | None) -> None:
        self._ref = ref
        self.accept()

    def _use_voice(self) -> None:
        item = self.voice_list.currentItem()
        if item is None:
            return
        ref = item.data(Qt.ItemDataRole.UserRole)
        current = self._current
        if isinstance(current, SampleVoiceRef) and current.library_voice_id == ref.voice_id:
            self._finish(current)  # its volume and tuning stay
        else:
            self._finish(SampleVoiceRef(ref.voice_id, ref.rel_path))

    def _import(self) -> None:
        paths = self._choose_files(self)
        if not paths:
            return
        try:
            set_id = PercussionStore(self._root).import_files(self._accessory, paths)
        except PercussionImportError as error:
            show_warning(self, "Samples", str(error))
            return
        self._finish(set_id)

    def result_ref(self) -> SampleVoiceRef | str | None:
        return self._ref
