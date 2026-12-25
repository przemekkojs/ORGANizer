"""Fit a synth voice to a voice of the library."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QProgressBar, QWidget,
)

from organizer.models.voice_types import voice_label
from organizer.services.fit_session import FitSession
from organizer.ui.dialogs.base_dialog import BaseDialog
from organizer.ui.dialogs.library_voice_text import library_voice_text
from sound.fit.protocol import FitRequest, FitResult
from sound.synth.presets import effective_params
from voicelib.library import Library

_NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
_SKIPPED_SHOWN = 5


def _notes(keys) -> str:
    return ", ".join(f"{_NOTE_NAMES[k % 12]}{k // 12 - 1}" for k in keys)


def _report(result: FitResult, source: str) -> str:
    lines = [f"Fitted to {source}.", f"Registers with recordings: {_notes(result.measured_knots)}."]
    if result.filled_knots:
        lines.append(f"Filled from neighbouring registers: {_notes(result.filled_knots)}.")
    if result.limited:
        lines.append(f"Values cut at the correction limit: {result.limited}.")
    if result.skipped:
        lines.append(f"Recordings left out: {len(result.skipped)}.")
        lines.extend(result.skipped[:_SKIPPED_SHOWN])
    return "\n".join(lines)


class FitDialog(BaseDialog):
    def __init__(self, voice, organ_service, sound_service, library_root: Path,
                 parent: QWidget | None = None, session: FitSession | None = None) -> None:
        super().__init__(f"Fit: {voice_label(voice)}", parent)
        self.setMinimumWidth(460)
        self.voice = voice
        self._organ = organ_service
        self._sound = sound_service
        self._root = Path(library_root)
        self._request: FitRequest | None = None
        self._source = ""
        self.session = session or FitSession(parent=self)
        self.session.progress.connect(self._on_progress)
        self.session.done.connect(self._on_done)
        self.session.failed.connect(self._on_failed)

        self.info_label = self._label("fit-info")
        self.filter_input = QLineEdit(self.surface)
        self.filter_input.setObjectName("fit-voice-filter")
        self.filter_input.setPlaceholderText("Filter by name or import")
        self.voice_list = QListWidget(self.surface)
        self.voice_list.setObjectName("fit-voice-list")
        self.progress_bar = QProgressBar(self.surface)
        self.progress_bar.setObjectName("fit-progress")
        self.report_label = self._label("fit-report")
        for widget in (self.info_label, self.filter_input, self.voice_list,
                       self.progress_bar, self.report_label):
            self.content_layout.addWidget(widget)
        self.progress_bar.hide()
        self.report_label.hide()

        refs = []
        if not self._root.is_dir():
            self.info_label.setText(f"No library at {self._root}.")
        else:
            refs = sorted(Library(self._root).voices()[0],
                          key=lambda r: (r.import_name.lower(), r.name.lower()))
            self.info_label.setText("" if refs else "The library has no voices.")
        self.info_label.setVisible(bool(self.info_label.text()))
        for ref in refs:
            item = QListWidgetItem(library_voice_text(ref))
            item.setData(Qt.ItemDataRole.UserRole, ref)
            self.voice_list.addItem(item)

        self.remove_button = self.add_button("Remove fit")
        self.remove_button.setObjectName("fit-remove")
        self.remove_button.clicked.connect(self._remove)
        self.remove_button.setVisible(voice.fit is not None)
        self._close = self.add_button("Cancel", result=QDialog.DialogCode.Rejected)
        self.run_button = self.add_button("Fit", "confirm", default=True)
        self.run_button.setObjectName("fit-run")
        self.run_button.clicked.connect(self._start)
        self.filter_input.textChanged.connect(self._filter)
        self.voice_list.currentItemChanged.connect(lambda *_: self._update_buttons())
        self._update_buttons()

    def _label(self, name: str) -> QLabel:
        label = QLabel(self.surface)
        label.setObjectName(name)
        label.setWordWrap(True)
        return label

    def close_button_text(self) -> str:
        return self._close.text()

    def done(self, result: int) -> None:
        self.session.cancel()  # however the dialog closes
        super().done(result)

    def _filter(self, text: str) -> None:
        needle = text.strip().lower()
        for row in range(self.voice_list.count()):
            item = self.voice_list.item(row)
            ref = item.data(Qt.ItemDataRole.UserRole)
            item.setHidden(needle not in f"{ref.name} {ref.import_name}".lower())

    def _update_buttons(self) -> None:
        busy = self.session.busy
        self.voice_list.setEnabled(not busy)
        self.filter_input.setEnabled(not busy)
        self.remove_button.setEnabled(not busy)
        self.run_button.setEnabled(not busy and self.voice_list.currentItem() is not None)

    def _show(self, text: str) -> None:
        self.report_label.setText(text)
        self.report_label.show()

    def _start(self) -> None:
        item = self.voice_list.currentItem()
        if item is None or self.session.busy:
            return
        ref = item.data(Qt.ItemDataRole.UserRole)
        voice = self.voice
        params = effective_params(voice.name, voice.voice_type.value, None, voice.synth)
        self._source = ref.name
        self._request = FitRequest(str(self._root), ref.rel_path, voice.voice_type.value,
                                   voice.footage, int(params.get("choruses", 0)),
                                   float(params.get("noise", 0.5)))
        self.report_label.hide()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.show()
        self.session.start(self._request)
        self._update_buttons()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress_bar.setRange(0, total)
        self.progress_bar.setValue(done)

    def _finished(self, text: str) -> None:
        self.progress_bar.hide()
        self._show(text)
        self._update_buttons()

    def _on_failed(self, message: str) -> None:
        self._finished(message)

    def _on_done(self, result: FitResult) -> None:
        voice = self._organ.state.voices.get(self.voice.voice_id)
        if voice is not self.voice or voice.voice_type.value != self._request.voice_type:
            self._finished("The voice has changed meanwhile: the result was discarded.")
            return
        try:
            self._organ.apply_voice_fit(
                voice.voice_id, result.correction,
                {"volume_db": result.volume_db, "noise": result.noise, "attack": result.attack},
                self._source)
        except ValueError as error:
            self._finished(str(error))
            return
        self._sound.sync_structure()
        self.remove_button.show()
        self._close.setText("Close")
        self._finished(_report(result, self._source))

    def _remove(self) -> None:
        if self._organ.state.voices.get(self.voice.voice_id) is not self.voice:
            return
        self._organ.remove_voice_fit(self.voice.voice_id)
        self._sound.sync_structure()
        self.remove_button.hide()
        self._show("The fit was removed.")
