"""Playing aids on the Console: transposer and recording.

Mixed into MainWindow."""

from pathlib import Path

import edition
import shiboken6
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QPushButton, QWidget

from midi.couplers import MAX_TRANSPOSE
from organizer.services.midi_recording import MidiRecording
from organizer.ui.widgets.safe_inputs import SafeSpinBox

_MIDI_FILES = "MIDI files (*.mid *.midi)"


class RecordControls:
    def _playing_aids_prepare(self) -> None:
        self.console_transpose: SafeSpinBox | None = None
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
        box = SafeSpinBox()
        box.setObjectName("console-transpose")
        box.setRange(-MAX_TRANSPOSE, MAX_TRANSPOSE)
        box.setPrefix("Transpose ")
        box.setValue(self.midi_service.transpose)
        box.valueChanged.connect(self.midi_service.set_transpose)
        self.console_transpose = box
        layout.addWidget(box)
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
        if box is not None and shiboken6.isValid(box):
            box.blockSignals(True)
            box.setValue(self.midi_service.transpose)
            box.blockSignals(False)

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
        self.midi_recording.stop_playback()
        self._sync_record_buttons()
        self.midi_service.set_transpose(0)
        self._sync_transpose_box()
