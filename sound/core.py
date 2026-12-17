"""Engine core: mirror voices, keyboards, held notes and what sounds.

Driven from one thread by ``handle(message)``; it owns no audio stream, process
or threads (the mixer's engine renders on its own). Mixer keys are
``(keyboard_id, voice_id, note)``.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from fractions import Fraction

from sound.native_mixer import NativeMixer
from sound.protocol import (
    DrawnState, FullSync, KeyboardModulation, KeyboardsChanged,
    ModulationChanged, NoteEvent, ReleaseAll, SettingsChanged, Shutdown,
    TuningChanged, VoiceAdded, VoiceChanged, VoiceRemoved,
)
from sound.tuning import EQUAL_440, Tuning
from sound.voice import Voice

DEFAULT_SAMPLE_RATE = 44100
DEFAULT_MAX_POLYPHONY = 256

Key = tuple[str, int, int]


def parse_footage(text: str | None) -> Fraction | None:
    """``"2 2/3"`` -> 8/3; missing or invalid -> ``None`` (plays as 8')."""
    if not text:
        return None
    parts = text.split()
    if not parts:
        return None
    try:
        return sum((Fraction(p) for p in parts), Fraction(0))
    except (ValueError, ZeroDivisionError):
        return None


class SoundEngineCore:
    def __init__(self, mixer_factory: Callable[[int, int], NativeMixer]):
        self._mixer_factory = mixer_factory
        self._sample_rate = DEFAULT_SAMPLE_RATE
        self._max_polyphony = DEFAULT_MAX_POLYPHONY
        self._master = 1.0
        self.tuning: Tuning = EQUAL_440
        self.mode = "synth"
        self._modulation: dict[str, KeyboardModulation] = {}
        self._mixer = self._new_mixer()
        self._voices: dict[int, Voice] = {}
        self._keyboards: dict[str, tuple[int, tuple[int, ...]]] = {}
        self._channel_kb: dict[int, str] = {}
        self._drawn: frozenset[int] = frozenset()
        self._held: dict[int, set[int]] = {}
        self._sounding: dict[Key, object] = {}
        self.shut_down = False
        self._handlers = {
            VoiceAdded: self._voice_added,
            VoiceChanged: self._voice_changed,
            VoiceRemoved: self._voice_removed,
            KeyboardsChanged: self._keyboards_changed,
            DrawnState: self._drawn_state,
            NoteEvent: self._note_event,
            SettingsChanged: self._settings_changed,
            Shutdown: self._shutdown,
            ReleaseAll: lambda _msg: self._release_all(),
            FullSync: self._full_sync,
            TuningChanged: self._tuning_changed,
            ModulationChanged: self._modulation_changed,
        }

    # -- public API -----------------------------------------------------

    def handle(self, message) -> None:
        handler = self._handlers.get(type(message))
        if handler is not None:
            handler(message)

    @property
    def active_pipes(self) -> int:
        """Slots the mixer is sounding or releasing (0 if it cannot tell)."""
        return int(getattr(self._mixer, "active_count", 0))

    # -- messages -------------------------------------------------------

    def _voice_added(self, msg: VoiceAdded) -> None:
        if msg.voice_id in self._voices:
            self._voice_changed(msg)
            return
        self._voices[msg.voice_id] = Voice(
            msg.voice_id, msg.name, msg.voice_type, parse_footage(msg.footage),
            self._sample_rate, tuning=self.tuning)
        self._sync()

    def _voice_changed(self, msg: VoiceChanged | VoiceAdded) -> None:
        voice = self._voices.get(msg.voice_id)
        if voice is None:
            self._voice_added(VoiceAdded(msg.voice_id, msg.name, msg.voice_type,
                                         msg.footage))
            return
        footage = parse_footage(msg.footage)
        if voice.voice_type == msg.voice_type and voice.footage == footage:
            voice.name = msg.name  # pipes unchanged: nothing to restart
            return
        self._drop_voice_sound(msg.voice_id)  # its pipes are rebuilt
        voice.update(name=msg.name, voice_type=msg.voice_type, footage=footage)
        self._sync()  # restarts held keys on the new pipes

    def _voice_removed(self, msg: VoiceRemoved) -> None:
        if self._voices.pop(msg.voice_id, None) is not None:
            self._drop_voice_sound(msg.voice_id)
            self._sync()

    def _keyboards_changed(self, msg: KeyboardsChanged) -> None:
        new = {kb_id: (int(ch), tuple(ids)) for kb_id, ch, ids in msg.keyboards}
        changed = {kb_id for kb_id, spec in new.items()
                   if self._keyboards.get(kb_id) != spec}
        removed = self._keyboards.keys() - new.keys()
        added = new.keys() - self._keyboards.keys()
        # Free removed keyboards' buses before any new one asks for a bus.
        for key in list(self._sounding):
            if key[0] in removed:
                self._stop(key)
        for kb_id in sorted(removed):
            self._modulation.pop(kb_id, None)
            self._mixer.release_bus(kb_id)
        self._keyboards = new
        for kb_id in new:
            if kb_id in added and kb_id in self._modulation:
                self._apply_modulation(self._modulation[kb_id])
        self._channel_kb = {ch: kb_id for kb_id, (ch, _) in new.items()}
        for channel in list(self._held):
            if channel not in self._channel_kb:
                del self._held[channel]
        self._sync(restart=lambda key: key[0] in changed)

    def _drawn_state(self, msg: DrawnState) -> None:
        self._drawn = frozenset(msg.drawn_voice_ids)
        self._sync()

    def _note_event(self, msg: NoteEvent) -> None:
        kb_id = self._channel_kb.get(msg.channel)
        if kb_id is None:
            return
        held = self._held.setdefault(msg.channel, set())
        if msg.on:
            if msg.note in held:
                return
            held.add(msg.note)
            for voice_id in self._keyboards[kb_id][1]:
                if voice_id in self._drawn and voice_id in self._voices:
                    self._start((kb_id, voice_id, msg.note))
        else:
            if msg.note not in held:
                return
            held.discard(msg.note)
            for voice_id in self._keyboards[kb_id][1]:
                self._stop((kb_id, voice_id, msg.note))

    def _settings_changed(self, msg: SettingsChanged) -> None:
        self._max_polyphony = int(msg.max_polyphony)
        self._master = float(msg.master_volume)
        if int(msg.sample_rate) == self._sample_rate:
            self._mixer.set_max_polyphony(self._max_polyphony)
            self._mixer.set_master(self._master)
            return
        self._sample_rate = int(msg.sample_rate)
        self._install_mixer()
        for voice in self._voices.values():
            voice.set_sample_rate(self._sample_rate)
        self._sync()  # restart held notes on the new mixer

    def _tuning_changed(self, msg: TuningChanged) -> None:
        tuning = Tuning(msg.a4, msg.temperament)
        if tuning == self.tuning:
            return
        self.tuning = tuning
        self._install_mixer()
        for voice in self._voices.values():
            voice.set_tuning(tuning)
        self._sync()

    def _modulation_changed(self, msg: ModulationChanged) -> None:
        old = self._modulation
        self._modulation = {m.keyboard_id: m for m in msg.keyboards}
        for kb_id in self._keyboards:
            entry = self._modulation.get(kb_id)
            if entry != old.get(kb_id):
                self._apply_modulation(
                    entry or KeyboardModulation(kb_id, None, False))

    def _shutdown(self, msg: Shutdown) -> None:
        self._release_all()
        self.shut_down = True

    def _full_sync(self, msg: FullSync) -> None:
        self._held.clear()
        self._voices.clear()
        self._keyboards = {}
        self._channel_kb = {}
        self._drawn = frozenset()
        self._modulation = {}
        self.tuning = Tuning(msg.tuning.a4, msg.tuning.temperament)
        self.mode = msg.mode
        self._install_mixer()  # frees the previous profile's sources
        for voice in msg.voices:
            self._voice_added(voice)
        self._keyboards_changed(msg.keyboards)
        self._modulation_changed(msg.modulation)
        self._drawn_state(msg.drawn)

    # -- sounding -------------------------------------------------------

    def _new_mixer(self) -> NativeMixer:
        mixer = self._mixer_factory(self._sample_rate, self._max_polyphony)
        mixer.set_master(self._master)
        return mixer

    def _install_mixer(self) -> None:
        """Replace the mixer; the caller rebuilds voices and calls ``_sync``."""
        old = self._mixer
        old.release_all()
        self._sounding.clear()
        close = getattr(old, "close", None)
        if close is not None:
            close()
        self._mixer = self._new_mixer()
        for kb_id in self._keyboards:
            if kb_id in self._modulation:
                self._apply_modulation(self._modulation[kb_id])

    def _apply_modulation(self, entry: KeyboardModulation) -> None:
        self._mixer.set_modulation(entry.keyboard_id, entry.swell, entry.tremolo)

    def _drop_voice_sound(self, voice_id: int) -> None:
        """Stop the voice's keys and free its sources."""
        for key in list(self._sounding):
            if key[1] == voice_id:
                self._stop(key)
        remove = getattr(self._mixer, "remove_sources", None)
        if remove is not None:
            remove(lambda source_key: source_key[1] == voice_id)

    def _release_all(self) -> None:
        self._mixer.release_all()
        self._sounding.clear()
        self._held.clear()

    def _desired(self) -> Iterable[Key]:
        for channel, notes in self._held.items():
            kb_id = self._channel_kb.get(channel)
            if kb_id is None:
                continue
            for voice_id in self._keyboards[kb_id][1]:
                if voice_id in self._drawn and voice_id in self._voices:
                    for note in sorted(notes):
                        yield (kb_id, voice_id, note)

    def _sync(self, restart: Callable[[Key], bool] | None = None) -> None:
        """Make what sounds match held notes x drawn voices; restart matches."""
        desired = list(dict.fromkeys(self._desired()))
        wanted = set(desired)
        for key in list(self._sounding):
            if key not in wanted or (restart is not None and restart(key)):
                self._stop(key)
        for key in desired:
            if key not in self._sounding:
                self._start(key)

    def _start(self, key: Key) -> None:
        pipe = self._voices[key[1]].pipe(key[2])
        self._mixer.note_on(key, pipe)
        self._sounding[key] = pipe

    def _stop(self, key: Key) -> None:
        if self._sounding.pop(key, None) is not None:
            self._mixer.note_off(key)
