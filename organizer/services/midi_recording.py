"""MIDI recording and playback of what is played on the organ: keyboard
messages as sent to the virtual output, registers as protocol notes, and the
unison notes of the Floating Division and accessories."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal

from midi.constants import (
    NOTE_OFF,
    NOTE_ON,
    RESERVED_LOGICAL_CHANNELS,
    STATUS_CHANNEL_MASK,
    STATUS_COMMAND_MASK,
    VOICE_LOGICAL_CHANNELS,
)
from midi.recorder import UNISON_EVENT, Player, Recorder, load
from organizer.models import EDGE_COUPLER_LOGICAL_CHANNEL, midi_control_id
from organizer.models.aux_registers import (
    ALL_KEYBOARDS, FLOATING_BASS, FLOATING_MELODY, accessory_key, couple_key, stop_key)
from sound.section import ACCESSORIES, STOPS

# Tremolos have no protocol note: in a take they follow the bass and melody
# couplers on their channel, one note per keyboard slot.
_TREMOLO_NOTE = 72
# The section's switches follow them: the stops, then per keyboard slot its
# coupler and the accessories its kind offers (at most 6, so all stay below 128).
_STOP_NOTE = 78
_KEYBOARD_NOTE = _STOP_NOTE + len(STOPS)
_NOTES_PER_KEYBOARD = 6
_ALL_NOTE = _KEYBOARD_NOTE + 6 * _NOTES_PER_KEYBOARD  # after the sixth slot
# A keyboard's own keys share the unison event, told apart by its value.
_DIRECT_ON, _DIRECT_OFF = 126, 1


def _aux_notes(state: Any) -> dict[str, int]:
    """Aux register key -> its note on the edge coupler channel."""
    notes = {stop_key(stop.voice_id): _STOP_NOTE + index
             for index, stop in enumerate(STOPS)}
    for keyboard in state.keyboards:
        pedal = keyboard.keyboard_type == "Pedal"
        keys = [couple_key(keyboard.object_id)] + [
            accessory_key(item.key, keyboard.object_id) for item in ACCESSORIES
            if (item.pedal if pedal else item.manuals)]
        first = _KEYBOARD_NOTE + keyboard.coupler_slot * _NOTES_PER_KEYBOARD
        notes.update({key: first + index for index, key in enumerate(keys)})
    notes[couple_key(ALL_KEYBOARDS)] = _ALL_NOTE
    notes[FLOATING_BASS] = _ALL_NOTE + 1
    notes[FLOATING_MELODY] = _ALL_NOTE + 2
    return notes


class MidiRecording(QObject):
    """Owned by the window; ``capture_registers`` runs on its poll timer."""

    playback_ended = Signal()
    register_played = Signal(str, bool)  # control id, on: the window applies it
    _register_message = Signal(object)

    def __init__(self, organ: Any, midi: Any, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._organ = organ
        self._midi = midi
        self.clock: Callable[[], float] = time.monotonic
        self._recorder: Recorder | None = None
        self._registers: dict[tuple[int, int], bool] = {}
        self._remove_listeners: tuple[Callable[[], None], ...] = ()
        self._player: Player | None = None
        self._lock = threading.Lock()  # the player, shared with its thread
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._register_message.connect(self._apply_register)

    # -- recording -----------------------------------------------------------

    @property
    def recording(self) -> bool:
        return self._recorder is not None and self._recorder.recording

    def start_recording(self) -> None:
        self._recorder = recorder = Recorder(lambda: self.clock())
        recorder.start()
        self._registers = {}
        self.capture_registers()  # the registration the take starts with

        def key(message: list[int]) -> None:
            # A keyboard's own aftertouch would read as a unison note.
            if message[0] & STATUS_COMMAND_MASK != UNISON_EVENT:
                recorder.feed(message)

        def unison(channel: int, note: int, on: bool) -> None:
            recorder.feed(
                [UNISON_EVENT | (channel - 1), note, 127 if on else 0])

        def direct(channel: int, note: int, on: bool) -> None:
            recorder.feed([UNISON_EVENT | (channel - 1), note,
                           _DIRECT_ON if on else _DIRECT_OFF])

        driver = self._midi.driver
        self._remove_listeners = (
            driver.add_direct_note_listener(direct),
            driver.add_keyboard_message_listener(key),
            driver.add_unison_note_listener(unison))

    def capture_registers(self) -> None:
        """Record every register that changed since the last call."""
        if not self.recording:
            return
        for (channel, note), on in self._register_states().items():
            if self._registers.get((channel, note)) == on:
                continue
            self._registers[channel, note] = on
            command = NOTE_ON if on else NOTE_OFF
            self._recorder.feed([command | (channel - 1), note, 127 if on else 0])

    def stop_recording(self, path: str | Path | None) -> None:
        """Save the take to ``path``; None throws it away. A take that cannot
        be saved (OSError) stays for another try."""
        if self._recorder is None:
            return
        self.capture_registers()
        self._recorder.stop()
        for remove in self._remove_listeners:
            remove()
        self._remove_listeners = ()
        if path is not None:
            self._recorder.save(path)
        self._recorder = None

    def _register_states(self) -> dict[tuple[int, int], bool]:
        state = self._organ.state
        states = {
            (voice.midi_channel, voice.midi_note): voice.is_enabled
            for voice in state.voices.values()
        }
        for coupler in state.couplers:
            states[coupler.midi_channel, coupler.midi_note] = coupler.is_enabled
        for keyboard in state.keyboards:
            tremolo = state.tremolos.get(keyboard.object_id)
            states[EDGE_COUPLER_LOGICAL_CHANNEL,
                   _TREMOLO_NOTE + keyboard.coupler_slot] = bool(
                tremolo and tremolo.is_enabled)
        for key, note in _aux_notes(state).items():
            register = state.aux.get(key)
            states[EDGE_COUPLER_LOGICAL_CHANNEL, note] = bool(
                register and register.is_enabled)
        return states

    # -- playback ------------------------------------------------------------

    @property
    def playing(self) -> bool:
        return self._player is not None

    def play(self, path: str | Path) -> None:
        events = load(path)  # ValueError / OSError: nothing changes
        self.stop_playback()
        if not events:
            self.playback_ended.emit()
            return
        player = Player(self.play_message, lambda: self.clock())
        with self._lock:
            self._player = player
            player.start(events)
        self._wake.clear()
        self._thread = threading.Thread(
            target=self._run, args=(player,), name="midi-playback", daemon=True)
        self._thread.start()

    def stop_playback(self) -> None:
        with self._lock:
            player, self._player = self._player, None
            if player is not None:
                player.stop()
        self._wake.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(1.0)

    def _run(self, player: Player) -> None:
        while True:
            with self._lock:
                if self._player is not player:
                    return
                delay = player.tick()
                if delay is None:
                    self._player = None
                    break
            self._wake.wait(delay)
        self.playback_ended.emit()

    def play_message(self, message: list[int]) -> None:
        """Keys go out as they were recorded (already coupled and transposed);
        registers are applied like a user's; unison notes stay inside."""
        channel = (message[0] & STATUS_CHANNEL_MASK) + 1
        if message[0] & STATUS_COMMAND_MASK == UNISON_EVENT:
            if message[2] in (0, 127):
                self._midi.driver.play_unison_note(
                    channel, message[1], message[2] == 127)
            elif message[2] in (_DIRECT_ON, _DIRECT_OFF):
                self._midi.driver.play_direct_note(
                    channel, message[1], message[2] == _DIRECT_ON)
        elif channel not in RESERVED_LOGICAL_CHANNELS:
            self._midi.driver.play_keyboard_message(message)
        elif message[0] & STATUS_COMMAND_MASK in (NOTE_ON, NOTE_OFF):
            self._register_message.emit(list(message))

    def _apply_register(self, message: list[int]) -> None:
        """UI thread."""
        channel = (message[0] & STATUS_CHANNEL_MASK) + 1
        note = message[1]
        on = message[0] & STATUS_COMMAND_MASK == NOTE_ON and message[2] > 0
        control_id = self._control_of(channel, note)
        if control_id is not None:  # else: no such register here
            self.register_played.emit(control_id, on)

    def _control_of(self, channel: int, note: int) -> str | None:
        state = self._organ.state
        if channel in VOICE_LOGICAL_CHANNELS:
            voice_id = (channel - VOICE_LOGICAL_CHANNELS[0]) * 128 + note
            if voice_id in state.voices:
                return midi_control_id("voice", voice_id)
            return None
        for coupler in state.couplers:
            if (coupler.midi_channel, coupler.midi_note) == (channel, note):
                return midi_control_id("coupler", *coupler.key)
        if channel == EDGE_COUPLER_LOGICAL_CHANNEL:
            for keyboard in state.keyboards:
                if _TREMOLO_NOTE + keyboard.coupler_slot == note:
                    return midi_control_id("tremolo", keyboard.object_id)
            for key, aux_note in _aux_notes(state).items():
                if aux_note == note:
                    return midi_control_id("aux", key)
        return None
