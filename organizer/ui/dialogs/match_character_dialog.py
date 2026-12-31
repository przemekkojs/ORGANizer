"""Match a synthesized stop to the character of the profile's sampled stops."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QProgressBar, QWidget,
)

from organizer.models.voice_types import voice_label
from organizer.services.character_match import CharacterMatch, Reference
from organizer.ui.dialogs.base_dialog import BaseDialog
from organizer.ui.widgets.safe_inputs import SafeSlider
from sound.fit.protocol import FitRequest
from sound.synth.presets import effective_params

MAX_REFERENCES = 3
FIT_SOURCE = "character"


def _snapshot(voice) -> tuple:
    """What a match reads of a voice; a change makes the result stale."""
    return (voice, voice.voice_type, voice.footage, voice.sample, voice.synthesized,
            voice.noise_role)


class MatchCharacterDialog(BaseDialog):
    def __init__(self, voice, organ_service, sound_service, library_root: Path,
                 parent: QWidget | None = None, match: CharacterMatch | None = None) -> None:
        super().__init__(f"Match to sample set: {voice_label(voice)}", parent)
        self.setMinimumWidth(460)
        self.voice = voice
        self._organ = organ_service
        self._sound = sound_service
        self._root = Path(library_root)
        self._read: list[tuple] = []  # snapshots taken when the match started
        self._labels = ""
        self.match = match or CharacterMatch(parent=self)
        self.match.progress.connect(self._on_progress)
        self.match.done.connect(self._on_done)
        self.match.failed.connect(self._finished)

        self.info_label = self._label("match-info")
        self.reference_list = QListWidget(self.surface)
        self.reference_list.setObjectName("match-references")
        self.strength_slider = SafeSlider(Qt.Orientation.Horizontal)
        self.strength_slider.setObjectName("match-strength")
        self.strength_slider.setRange(0, 100)
        self.strength_slider.setValue(100)
        self.strength_value = QLabel("100 %", self.surface)
        self.strength_value.setObjectName("match-strength-value")
        self.strength_value.setMinimumWidth(
            self.strength_value.fontMetrics().horizontalAdvance("100 %"))
        self.strength_slider.valueChanged.connect(
            lambda value: self.strength_value.setText(f"{value} %"))
        self.progress_bar = QProgressBar(self.surface)
        self.progress_bar.setObjectName("match-progress")
        self.report_label = self._label("match-report")
        strength = QHBoxLayout()
        strength.addWidget(QLabel("Strength", self.surface))
        strength.addWidget(self.strength_slider, 1)
        strength.addWidget(self.strength_value)
        self.content_layout.addWidget(self.info_label)
        self.content_layout.addWidget(self.reference_list)
        self.content_layout.addLayout(strength)
        self.content_layout.addWidget(self.progress_bar)
        self.content_layout.addWidget(self.report_label)
        self.progress_bar.hide()
        self.report_label.hide()

        references = [
            item for item in organ_service.state.voices.values()
            if item.sample is not None and not item.synthesized and item.noise_role is None
            and item.voice_id != voice.voice_id
        ]
        self._library = self._root.is_dir()
        if not self._library:
            self.info_label.setText(f"No library at {self._root}.")
        elif not references:
            self.info_label.setText("The instrument has no sampled stop to match.")
        else:
            self.info_label.setText(f"Choose 1 to {MAX_REFERENCES} sampled stops of the set.")
        for reference in references:
            item = QListWidgetItem(voice_label(reference))
            item.setData(Qt.ItemDataRole.UserRole, reference.voice_id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.reference_list.addItem(item)

        self.remove_button = self.add_button("Remove fit")
        self.remove_button.setObjectName("match-remove")
        self.remove_button.clicked.connect(self._remove)
        self.remove_button.setVisible(voice.fit is not None)
        self._close = self.add_button("Cancel", result=QDialog.DialogCode.Rejected)
        self.run_button = self.add_button("Match", "confirm", default=True)
        self.run_button.setObjectName("match-run")
        self.run_button.clicked.connect(self._start)
        self.reference_list.itemChanged.connect(lambda *_: self._update_buttons())
        self._update_buttons()

    def _label(self, name: str) -> QLabel:
        label = QLabel(self.surface)
        label.setObjectName(name)
        label.setWordWrap(True)
        return label

    def done(self, result: int) -> None:
        self.match.cancel()  # however the dialog closes
        super().done(result)

    def _checked(self) -> list[int]:
        items = (self.reference_list.item(row) for row in range(self.reference_list.count()))
        return [item.data(Qt.ItemDataRole.UserRole) for item in items
                if item.checkState() == Qt.CheckState.Checked]

    def _update_buttons(self) -> None:
        busy = self.match.busy
        self.reference_list.setEnabled(not busy)
        self.strength_slider.setEnabled(not busy)
        self.remove_button.setEnabled(not busy)
        self.run_button.setEnabled(
            not busy and self._library and 1 <= len(self._checked()) <= MAX_REFERENCES)

    def _reference(self, voice) -> Reference:
        params = effective_params(voice.name, voice.voice_type.value, None, voice.synth)
        request = FitRequest(str(self._root), voice.sample.rel_path, voice.voice_type.value,
                             voice.footage, int(params.get("choruses", 0)),
                             float(params.get("noise", 0.5)))
        return Reference(voice_label(voice), request, float(voice.sample.volume_db))

    def _start(self) -> None:
        voices = self._organ.state.voices
        chosen = [voices[i] for i in self._checked() if i in voices]
        if self.match.busy or not chosen:
            return
        references = [self._reference(voice) for voice in chosen]
        self._read = [_snapshot(voice) for voice in (self.voice, *chosen)]
        self._labels = ", ".join(reference.label for reference in references)
        self.report_label.hide()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.show()
        self.match.start(references, self.strength_slider.value(),
                         (self.voice.voice_type.value, self.voice.footage))
        self._update_buttons()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress_bar.setRange(0, total)
        self.progress_bar.setValue(done)

    def _finished(self, text: str) -> None:
        self.progress_bar.hide()
        self.report_label.setText(text)
        self.report_label.show()
        self._update_buttons()

    def _stale(self) -> bool:
        voices = self._organ.state.voices
        return any(
            voices.get(read[0].voice_id) is not read[0] or _snapshot(read[0])[1:] != read[1:]
            for read in self._read)

    def _on_done(self, correction, measured) -> None:
        if self._stale():
            self._finished("The stops have changed meanwhile: the result was discarded.")
            return
        try:
            self._organ.apply_voice_fit(
                self.voice.voice_id, correction, measured, FIT_SOURCE)
        except ValueError as error:
            self._finished(str(error))
            return
        self._sound.sync_structure()
        self.remove_button.show()
        self._close.setText("Close")
        self._finished(f"Matched to {self._labels}.")

    def _remove(self) -> None:
        if self._organ.state.voices.get(self.voice.voice_id) is not self.voice:
            return
        self._organ.remove_voice_fit(self.voice.voice_id)
        self._sound.sync_structure()
        self.remove_button.hide()
        self._finished("The fit was removed.")
