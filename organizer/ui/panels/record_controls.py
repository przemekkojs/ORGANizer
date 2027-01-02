"""Playing aids on the Console: transposer and recording.

Mixed into MainWindow."""

from pathlib import Path

import edition
import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QPushButton,
                               QWidget)

from midi.couplers import MAX_TRANSPOSE
from organizer.services.midi_recording import MidiRecording
from organizer.ui.widgets.console_toggle import ArrowButton

_MIDI_FILES = "MIDI files (*.mid *.midi)"
_BUTTON_SIDE = 30


class RecordControls:
    def _playing_aids_prepare(self) -> None:
        self.console_transpose: QWidget | None = None
        self._aids_profile_id: str | None = None
        self.midi_recording = MidiRecording(
            self.organ_service, self.midi_service, self)
        self.midi_recording.playback_ended.connect(self._sync_record_buttons)
        self.midi_recording.register_played.connect(self._register_played)
        self._record_buttons: dict[str, QPushButton] = {}

    def _register_played(self, control_id: str, enabled: bool) -> None:
        """A recorded register acts like its MIDI button."""
        self._assignment_message_received("", [], enabled, [control_id])
        self._console_refresh()

    def _console_build_aids(self) -> QWidget:
        row = QWidget()
        row.setObjectName("console-aids")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addStretch(1)
        layout.addWidget(self._build_transposer())
        self._record_buttons = {}
        actions = [
            ("console-record-midi", "Record MIDI", self._toggle_midi_recording),
            ("console-play-midi", "Play MIDI", self._toggle_midi_playback),
        ]
        if edition.sound():  # the built-in engine is what records audio
            actions.append(
                ("console-record-audio", "Record audio", self._toggle_audio_recording))
        for name, text, action in actions:
            button = QPushButton(text)
            button.setObjectName(name)
            button.setCheckable(True)
            button.clicked.connect(lambda checked=False, act=action: act())
            self._record_buttons[name] = button
            layout.addWidget(button)
        layout.addStretch(1)
        self._sync_record_buttons()
        return row

    def _build_transposer(self) -> QWidget:
        """``Transposer [<] 0 [>] [0]``."""
        box = QWidget()
        box.setObjectName("console-transpose")
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel("Transposer"))
        down = ArrowButton("arrow-left", "Transpose down")
        down.setObjectName("console-transpose-down")
        value = QLabel()
        value.setObjectName("console-transpose-value")
        value.setMinimumWidth(value.fontMetrics().horizontalAdvance("+00") + 8)
        value.setAlignment(Qt.AlignmentFlag.AlignCenter)
        up = ArrowButton("arrow-right", "Transpose up")
        up.setObjectName("console-transpose-up")
        reset = QPushButton("0")
        reset.setObjectName("console-transpose-reset")
        reset.setToolTip("No transposition")
        reset.setProperty("compact", True)  # no side padding (console.qss)
        for button in (down, up, reset):
            button.setFixedSize(_BUTTON_SIDE, _BUTTON_SIDE)
        down.clicked.connect(lambda checked=False: self._transpose_by(-1))
        up.clicked.connect(lambda checked=False: self._transpose_by(1))
        reset.clicked.connect(lambda checked=False: self._set_transpose(0))
        for widget in (down, value, up, reset):
            row.addWidget(widget)
        self.console_transpose = box
        self._transpose_parts = (down, value, up)
        self._sync_transpose_box()
        return box

    def _transpose_by(self, step: int) -> None:
        self._set_transpose(self.midi_service.transpose + step)

    def _set_transpose(self, semitones: int) -> None:
        self.midi_service.set_transpose(
            max(-MAX_TRANSPOSE, min(MAX_TRANSPOSE, semitones)))
        self._sync_transpose_box()

    def _recording_states(self) -> dict[str, bool]:
        return {
            "console-record-midi": self.midi_recording.recording,
            "console-play-midi": self.midi_recording.playing,
            "console-record-audio": self.sound_service.recording,
        }

    def _sync_record_buttons(self) -> None:
        states = self._recording_states()
        for name, button in self._record_buttons.items():
            if shiboken6.isValid(button):
                button.setChecked(states[name])

    def _toggle_midi_recording(self) -> None:
        recording = self.midi_recording
        if not recording.recording:
            recording.start_recording()
        else:
            # Asked again while saving fails; cancelling throws the take away.
            saved = False
            while not saved:
                path, _ = QFileDialog.getSaveFileName(
                    self, "Save MIDI recording", "", _MIDI_FILES)
                if path and not Path(path).suffix:
                    path += ".mid"
                saved = self._perform(
                    lambda: recording.stop_recording(path or None))
        self._sync_record_buttons()

    def _toggle_midi_playback(self) -> None:
        recording = self.midi_recording
        if recording.playing:
            recording.stop_playback()
        else:
            path, _ = QFileDialog.getOpenFileName(
                self, "Play MIDI file", "", _MIDI_FILES)
            if path:
                self._perform(lambda: recording.play(path))
        self._sync_record_buttons()

    def _sync_transpose_box(self) -> None:
        box = self.console_transpose
        if box is None or not shiboken6.isValid(box):
            return
        down, value, up = self._transpose_parts
        semitones = self.midi_service.transpose
        value.setText(f"{semitones:+d}" if semitones else "0")
        down.setEnabled(semitones > -MAX_TRANSPOSE)
        up.setEnabled(semitones < MAX_TRANSPOSE)

    def _toggle_audio_recording(self) -> None:
        sound = self.sound_service
        if sound.recording:
            sound.record_stop()
        else:
            path, _ = QFileDialog.getSaveFileName(
                self, "Record audio", "", "WAV files (*.wav)")
            if path:
                if not Path(path).suffix:
                    path += ".wav"
                sound.record_start(path)
        # Checked only once the engine says it is recording.
        self._sync_record_buttons()

    def _shutdown_playing_aids(self) -> None:
        self.midi_recording.stop_playback()
        self.midi_recording.stop_recording(None)

    def _reset_playing_aids(self) -> None:
        """Panic and another profile: nothing stays transposed or playing."""
        self._release_virtual_keys()
        self.midi_recording.stop_playback()
        self._sync_record_buttons()
        self.midi_service.set_transpose(0)
        self._sync_transpose_box()
