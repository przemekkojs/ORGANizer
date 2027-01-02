"""Engine core: mirror voices, keyboards, held notes and what sounds.

Driven from one thread by ``handle(message)``; it owns no audio stream, process
or threads (the mixer's engine renders on its own). Mixer keys are
``(keyboard_id, voice_id, note)``; the fixed voices' pipes are keyed
``("floating", voice_id, pitch)`` (``sound.section_core``).
"""
from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import replace
from fractions import Fraction
from typing import TYPE_CHECKING

import edition
from sound.native_mixer import DEFAULT_GAIN, NativeMixer
from sound.protocol import (
    DrawnState, FullSync, KeyboardModulation, KeyboardsChanged, LoadCancel,
    ModulationChanged, NoteEvent, PlacementChanged, ReleaseAll, ReverbChanged, SamplerConfig,
    SamplerStatus, SectionChanged, SettingsChanged, Shutdown, TuningChanged, UnisonNote,
    VoiceAdded, VoiceChanged, VoiceRemoved, VoiceSample,
)
from sound.reverb.resolve import Resolver, default_resolver
from sound.section_core import BUS as SECTION_BUS
from sound.section_core import PLACEMENT as SECTION_PLACEMENT
from sound.section_core import Section, is_fixed, sampled_gain, sampled_note
from sound.section_core import gain as section_gain
from sound.spatial import (NEUTRAL_CUES, PEDAL_SYNTH_GAIN_DB, BusCues, Placement, bus_cues,
                           pipe_pan)
from sound.tuning import EQUAL_440, Tuning, parse_footage

if TYPE_CHECKING:  # optional parts: reached through _synth() and _sampler()
    from sound.sampler_part import SamplesLoaded
    from sound.voice import Voice

DEFAULT_SAMPLE_RATE = 44100
DEFAULT_MAX_POLYPHONY = 256
# Notes whose pipes are built ahead of the first key press, in idle time.
PREWARM_NOTES = range(36, 97)
# The note of the blower's mixer key; it follows no key of the organ.
BLOWER_NOTE = -1
# Register changes closer together than this make one stop noise.
STOP_NOISE_GAP_S = 0.150

Key = tuple[str, int, int]


def _ref(sample: VoiceSample | None) -> tuple[str, str, str | None] | None:
    """What identifies the loaded samples (the voicing does not)."""
    return None if sample is None else (
        sample.library_voice_id, sample.rel_path, sample.noise_role)


def _sample_of(msg) -> VoiceSample | None:
    return None if msg.sample is None else replace(msg.sample, noise_role=msg.noise_role)


def _synth():
    """`sound.synth_part`, or None in an edition without the synthesizer."""
    if not edition.SYNTH:
        return None
    from sound import synth_part
    return synth_part


def _sampler():
    """`sound.sampler_part`, or None in an edition without the sampler."""
    if not edition.SAMPLER:
        return None
    from sound import sampler_part
    return sampler_part


def _plays_samples(voice) -> bool:
    part = _sampler()
    return part is not None and isinstance(voice, part.SamplerVoice)


class SoundEngineCore:
    def __init__(self, mixer_factory: Callable[[int, int], NativeMixer],
                 clock: Callable[[], float] = time.monotonic,
                 voice_factory: Callable[..., Voice] | None = None,
                 sampler=None, report: Callable[[object], None] | None = None,
                 reverb_resolver: Resolver | None = None):
        self._mixer_factory = mixer_factory
        self._clock = clock
        synth = _synth()
        self._voice_factory = voice_factory or (synth.make_voice if synth else None)
        self._prewarm: deque[tuple[int, int]] = deque()
        self._prepared: set[tuple[int, int]] = set()
        self._sampler = sampler
        self._report = report or (lambda _msg: None)
        # Sampler mode (see flush_pending): refs are kept in every mode.
        self._samples: dict[int, VoiceSample | None] = {}
        self._config = SamplerConfig("", 16, 75)
        self._job_counter = 0
        self._job_id = 0  # the job whose result is accepted (0 = none)
        self._job_refs: dict[int, tuple[str, str]] = {}
        self._pending_job = False
        self._loading = False
        self._bank_used = False
        self._reasons: dict[int, str] = {}
        self._synthesized: set[int] = set()  # played by the synth in sampler mode too
        self._percussion: dict[int, str] = {}  # voice id -> the set of WAV files
        self._sample_rate = DEFAULT_SAMPLE_RATE
        self._max_polyphony = DEFAULT_MAX_POLYPHONY
        self._master = 1.0
        self._pedal_db = 0.0
        self._treble = (3000.0, 0.0)     # centre, cut; off until told
        self._high_note_db: float | None = None     # None: never told
        self.tuning: Tuning = EQUAL_440
        self.mode = "synth"
        self._modulation: dict[str, KeyboardModulation] = {}
        self._width: dict[int, int] = {}  # by voice id
        self._placement: dict[str, Placement] = {}  # by keyboard id
        self._reverb = ReverbChanged("none", 100, 0)
        self._reverb_resolver = reverb_resolver
        self._reverb_cache: tuple[tuple[str, int, str], object] | None = None
        self._reverb_loaded: tuple[str, int, str] | None = None  # in the engine now
        self._mix_sent = (1.0, 0.0)  # the engine's default
        self._width_sent = 1.0  # the engine's default
        self._mixer = self._new_mixer()
        self._voices: dict[int, Voice] = {}
        self._keyboards: dict[str, tuple[int, tuple[int, ...]]] = {}
        self._channel_kb: dict[int, str] = {}
        self._splits: dict[str, tuple[int, dict[int, str]]] = {}  # by keyboard
        self._drawn: frozenset[int] = frozenset()
        self._noise: dict[int, str] = {}  # voice id -> role, for noise voices
        self._stop_noise_at: dict[int, float] = {}
        self._stop_noises = 0  # numbers the mixer keys of the one shots
        self._held: dict[int, set[int]] = {}
        self._section = Section()
        self._section_placed = False  # its bus cues are in the current mixer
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
            ReleaseAll: self._release_all_message,
            FullSync: self._full_sync,
            TuningChanged: self._tuning_changed,
            ReverbChanged: self._reverb_changed,
            ModulationChanged: self._modulation_changed,
            PlacementChanged: self._placement_changed,
            SamplerConfig: self._sampler_config,
            LoadCancel: self._load_cancel,
            SectionChanged: self._section_changed,
            UnisonNote: self._unison_note,
        }
        sampler_part = _sampler()
        if sampler_part is not None:
            self._handlers[sampler_part.SamplesLoaded] = self._samples_loaded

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
        self._take_role(msg)
        self._samples[msg.voice_id] = _sample_of(msg)
        self._width[msg.voice_id] = msg.width
        if msg.synthesized:
            self._synthesized.add(msg.voice_id)
        else:
            self._synthesized.discard(msg.voice_id)
        if msg.percussion:
            self._percussion[msg.voice_id] = msg.percussion
        else:
            self._percussion.pop(msg.voice_id, None)
        if not self._mode_present():
            pass  # an edition without this mode: the voice stays silent
        elif self._sampled(msg.voice_id) and msg.percussion:
            self._voices[msg.voice_id] = self._percussion_voice(msg.voice_id, msg.name)
            self._pending_job = True  # the status says whether the set was read
        elif self._sampled(msg.voice_id):
            self._voices[msg.voice_id] = _sampler().SilentVoice(msg.voice_id, msg.name)
            if msg.sample is not None:
                self._pending_job = True
        elif self._voice_factory is None:  # synthesized, without a synthesizer
            self._voices[msg.voice_id] = _sampler().SilentVoice(msg.voice_id, msg.name)
        else:
            voice = self._voices[msg.voice_id] = self._voice_factory(
                msg.voice_id, msg.name, msg.voice_type, parse_footage(msg.footage),
                self._sample_rate, tuning=self.tuning, synth=dict(msg.synth),
                **({"correction": msg.correction} if msg.correction else {}))
            if hasattr(voice, "set_ranks"):  # not a percussion voice
                voice.set_ranks(msg.name, msg.ranks, msg.repeats)
            self._send_block(voice, glide=False)
        self._sync()
        self._requeue_prewarm()

    def _voice_changed(self, msg: VoiceChanged | VoiceAdded) -> None:
        voice = self._voices.get(msg.voice_id)
        if voice is None:
            self._voice_added(VoiceAdded(msg.voice_id, msg.name, msg.voice_type,
                                         msg.footage, msg.sample, msg.synth, msg.width,
                                         msg.correction, msg.noise_role, msg.synthesized,
                                         msg.percussion, msg.ranks, msg.repeats))
            return
        if self.mode == "sampler" and msg.percussion != self._percussion.get(msg.voice_id):
            self._drop_voice_sound(msg.voice_id)  # another source altogether
            del self._voices[msg.voice_id]
            self._pending_job = True
            self._voice_added(VoiceAdded(
                msg.voice_id, msg.name, msg.voice_type, msg.footage, msg.sample,
                msg.synth, msg.width, msg.correction, msg.noise_role, msg.synthesized,
                msg.percussion, msg.ranks, msg.repeats))
            return
        if msg.synthesized != (msg.voice_id in self._synthesized):
            if self.mode == "sampler":  # another kind of voice: build it anew
                self._drop_voice_sound(msg.voice_id)
                del self._voices[msg.voice_id]
                if msg.sample is not None:
                    self._pending_job = True  # its samples are freed or loaded
                self._voice_added(VoiceAdded(
                    msg.voice_id, msg.name, msg.voice_type, msg.footage, msg.sample,
                    msg.synth, msg.width, msg.correction, msg.noise_role, msg.synthesized,
                    ranks=msg.ranks, repeats=msg.repeats))
                return
            self._synthesized ^= {msg.voice_id}
        if msg.width != self._width.get(msg.voice_id, 0):
            self._width[msg.voice_id] = msg.width
            self._repan(lambda key: key[1] == msg.voice_id)
        old_sample = self._samples.get(msg.voice_id)
        self._samples[msg.voice_id] = _sample_of(msg)
        role_changed = self._take_role(msg)
        if role_changed:
            self._drop_voice_sound(msg.voice_id)
        if self._sampled(msg.voice_id):
            self._sampler_voice_changed(voice, msg, old_sample)
            if role_changed:
                self._sync()
            return
        if role_changed:
            self._sync()
        if not hasattr(voice, "synth"):  # silent: no synthesizer in this edition
            voice.name = msg.name
            return
        footage = parse_footage(msg.footage)
        synth = dict(msg.synth)
        correction = msg.correction or None
        if voice.voice_type != msg.voice_type or voice.footage != footage:
            self._drop_voice_sound(msg.voice_id)  # its pipes are rebuilt
            voice.set_synth(synth)
            voice.set_correction(correction)
            voice.update(name=msg.name, voice_type=msg.voice_type, footage=footage)
            voice.set_ranks(msg.name, msg.ranks, msg.repeats)
            self._send_block(voice, glide=False)
            self._sync()  # restarts held keys on the new pipes
            self._requeue_prewarm()
            return
        reranked = voice.set_ranks(msg.name, msg.ranks, msg.repeats)
        refitted = voice.set_correction(correction)
        if synth == voice.synth and not refitted and not reranked:
            return
        if voice.set_synth(synth) or refitted or reranked:  # new pipes
            self._drop_voice_sound(msg.voice_id)
            self._send_block(voice, glide=False)
            self._sync()
            self._requeue_prewarm()
        else:  # live: heard on held notes, nothing restarts
            self._send_block(voice, glide=True)

    def _mode_present(self) -> bool:
        """Whether this edition can play in the current mode."""
        return {"sampler": edition.SAMPLER, "synth": edition.SYNTH}.get(self.mode, True)

    def _sampled(self, voice_id: int) -> bool:
        """Whether the voice plays samples (not the synth)."""
        return self.mode == "sampler" and voice_id not in self._synthesized

    def _take_role(self, msg) -> bool:
        """Remember the voice's noise role; whether it changed."""
        old = self._noise.pop(msg.voice_id, None)
        if msg.noise_role:
            self._noise[msg.voice_id] = msg.noise_role
        return old != msg.noise_role

    def _send_block(self, voice, glide: bool) -> None:
        if not hasattr(voice, "synth"):  # sampler voices have no live block
            return
        self._mixer.set_param_block(
            voice.voice_id, _synth().live_block(voice.voice_type, voice.synth), glide)

    def _sampler_voice_changed(self, voice, msg, old_sample) -> None:
        voice.name = msg.name
        new = self._samples[msg.voice_id]
        if _ref(old_sample) != _ref(new):
            self._drop_voice_sound(msg.voice_id)
            self._voices[msg.voice_id] = _sampler().SilentVoice(msg.voice_id, msg.name)
            self._pending_job = True  # also when cleared: the bank frees its samples
            self._sync()
        elif new is not None and _plays_samples(voice) and new != voice.sample:
            old = voice.sample
            if (new.volume_db, new.cents, new.notes) != (old.volume_db, old.cents, old.notes):
                self._drop_voice_sound(msg.voice_id)
                voice.set_adjust(new)
                self._sync()
            else:  # release limit only: nothing restarts
                voice.set_adjust(new)
                for key in self._sounding:
                    if key[1] == msg.voice_id:
                        self._sounding[key] = self._pipe(key)
                        self._mixer.set_release_limit(key, float(new.release_ms or 0))

    def _voice_removed(self, msg: VoiceRemoved) -> None:
        self._width.pop(msg.voice_id, None)
        self._noise.pop(msg.voice_id, None)
        self._synthesized.discard(msg.voice_id)
        self._percussion.pop(msg.voice_id, None)
        if self._voices.pop(msg.voice_id, None) is not None:
            if self._samples.pop(msg.voice_id, None) is not None and self.mode == "sampler":
                self._pending_job = True
            self._drop_voice_sound(msg.voice_id)
            self._sync()
            self._requeue_prewarm()
        else:
            self._samples.pop(msg.voice_id, None)

    def _keyboards_changed(self, msg: KeyboardsChanged) -> None:
        new = {kb_id: (int(ch), tuple(ids)) for kb_id, ch, ids in msg.keyboards}
        changed = {kb_id for kb_id, spec in new.items()
                   if self._keyboards.get(kb_id) != spec}
        splits = {kb_id: (int(key), dict(ranges))
                  for kb_id, key, ranges in msg.splits}
        changed |= {kb_id for kb_id in new
                    if self._splits.get(kb_id) != splits.get(kb_id)}
        self._splits = splits
        removed = self._keyboards.keys() - new.keys()
        added = new.keys() - self._keyboards.keys()
        # Free removed keyboards' buses before any new one asks for a bus.
        for key in list(self._sounding):
            if key[0] in removed:
                self._stop(key)
        for kb_id in sorted(removed):
            self._modulation.pop(kb_id, None)
            # Its placement may still name it the pedal, where Orage plays.
            self._placement.pop(kb_id, None)
            self._mixer.release_bus(kb_id)
        gone = set(self._channel_kb) - {ch for ch, _ids in new.values()}
        for channel in gone:
            self._section.forget_channel(channel)
        self._keyboards = new
        for kb_id in new:
            if kb_id in added and kb_id in self._modulation:
                self._apply_modulation(self._modulation[kb_id])
            if kb_id in added and kb_id in self._placement:
                self._mixer.set_placement(kb_id, self._cues(kb_id))
        self._channel_kb = {ch: kb_id for kb_id, (ch, _) in new.items()}
        for channel in list(self._held):
            if channel not in self._channel_kb:
                del self._held[channel]
        self._sync(restart=lambda key: key[0] in changed)
        self._requeue_prewarm()

    def _drawn_state(self, msg: DrawnState) -> None:
        old = self._drawn
        self._set_drawn(msg)
        changed = {vid for vid in old ^ self._drawn
                   if vid in self._voices and vid not in self._noise}
        if changed:
            self._stop_noise(min(changed), released=not changed & self._drawn)

    def _set_drawn(self, msg: DrawnState) -> None:
        self._drawn = frozenset(msg.drawn_voice_ids)
        self._sync()
        self._requeue_prewarm()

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
                if (voice_id in self._drawn and voice_id in self._voices
                        and voice_id not in self._noise
                        and self._plays_note(kb_id, voice_id, msg.note)):
                    self._start((kb_id, voice_id, msg.note))
            self._key_noise(kb_id, msg.note, released=False)
        else:
            if msg.note not in held:
                return
            held.discard(msg.note)
            for voice_id in self._keyboards[kb_id][1]:
                self._stop((kb_id, voice_id, msg.note))
            self._key_noise(kb_id, msg.note, released=True)

    def _settings_changed(self, msg: SettingsChanged) -> None:
        self._max_polyphony = int(msg.max_polyphony)
        self._master = float(msg.master_volume)
        self._set_pedal_volume(float(msg.pedal_volume_db))
        self._treble = (float(msg.treble_hz), float(msg.treble_cut_db))
        rebalanced = self._set_high_notes(float(msg.high_note_db))
        if int(msg.sample_rate) == self._sample_rate and not rebalanced:
            self._mixer.set_max_polyphony(self._max_polyphony)
            self._mixer.set_master(self._master)
            self._apply_treble(self._mixer)
            return
        self._sample_rate = int(msg.sample_rate)
        self._install_mixer()
        for voice in self._voices.values():
            voice.set_sample_rate(self._sample_rate)
            if rebalanced:
                voice.set_tuning(self.tuning)       # drops the cached pipes
        self._sync()  # restart held notes on the new mixer
        self._requeue_prewarm()

    def _set_high_notes(self, db: float) -> bool:
        """True when the synth's pipes have to be built anew."""
        if not edition.SYNTH:
            return False
        from sound.synth import balance
        before = balance.DEFAULT_HIGH_NOTE_DB if self._high_note_db is None else self._high_note_db
        self._high_note_db = db
        balance.set_high_note_db(db)
        return db != before

    def _apply_treble(self, mixer) -> None:
        """Recordings are never cut: the shelf is the synthesizer's."""
        hz, cut = self._treble
        mixer.set_treble(hz, 0.0 if self.mode == "sampler" else cut)

    def _tuning_changed(self, msg: TuningChanged) -> None:
        tuning = Tuning(msg.a4, msg.temperament)
        if tuning == self.tuning:
            return
        self.tuning = tuning
        self._install_mixer()
        for voice in self._voices.values():
            voice.set_tuning(tuning)
        self._sync()
        self._requeue_prewarm()

    def _reverb_changed(self, msg: ReverbChanged) -> None:
        self._reverb = msg
        self._apply_reverb(self._mixer)

    def _impulse(self, reverb_id: str):
        """The room's impulse at the current rate (cached), or ``None``."""
        key = (reverb_id, self._sample_rate, self._config.library_root)
        if self._reverb_cache is not None and self._reverb_cache[0] == key:
            return self._reverb_cache[1]
        try:
            if self._reverb_resolver is not None:
                impulse = self._reverb_resolver(reverb_id, self._sample_rate)
            else:
                impulse = default_resolver(reverb_id, self._sample_rate,
                                           self._config.library_root)
        except Exception:  # noqa: BLE001 - an unreadable room means no reverb
            impulse = None
        self._reverb_cache = (key, impulse)
        return impulse

    def _apply_reverb(self, mixer) -> None:
        """Send the room and levels, each only when it changed: they live in
        the engine, which outlives a replaced mixer (a new sample rate changes
        the impulse key, so the room is rebuilt at the new rate)."""
        reverb = self._reverb
        impulse = None if reverb.reverb_id == "none" else self._impulse(reverb.reverb_id)
        key = None if impulse is None else (reverb.reverb_id, self._sample_rate,
                                            self._config.library_root)
        if key != self._reverb_loaded:
            if impulse is None:
                mixer.clear_reverb()
            else:
                mixer.set_reverb(*impulse)
            self._reverb_loaded = key
        mix = (max(0, min(100, reverb.dry)) / 100.0, max(0, min(100, reverb.room)) / 100.0)
        if mix != self._mix_sent:
            mixer.set_mix(*mix)
            self._mix_sent = mix
        width = max(0, min(200, reverb.width)) / 100.0
        if width != self._width_sent:
            mixer.set_reverb_width(width)
            self._width_sent = width

    def _modulation_changed(self, msg: ModulationChanged) -> None:
        old = self._modulation
        shaken = {kb_id for kb_id in self._keyboards if self._shaken(kb_id)}
        self._modulation = {m.keyboard_id: m for m in msg.keyboards}
        flipped = {kb_id for kb_id in self._keyboards
                   if self._shaken(kb_id) != (kb_id in shaken)}
        for kb_id in self._keyboards:
            entry = self._modulation.get(kb_id)
            if entry != old.get(kb_id):
                self._apply_modulation(
                    entry or KeyboardModulation(kb_id, None, False))
        if flipped:  # voices with a recorded tremulant change what they play
            self._sync(restart=lambda key: key[0] in flipped and self._has_tremmed(key))

    def _shaken(self, keyboard_id: str) -> bool:
        entry = self._modulation.get(keyboard_id)
        return entry is not None and entry.tremolo

    def _has_tremmed(self, key: Key) -> bool:
        voice = self._voices.get(key[1])
        return _plays_samples(voice) and voice.has_tremmed(key[2])

    # -- placement ------------------------------------------------------

    def _placement_changed(self, msg: PlacementChanged) -> None:
        old = self._placement
        self._placement = {p.keyboard_id: Placement(p.lr, p.height, p.depth, p.pedal)
                           for p in msg.keyboards}
        changed = {kb_id for kb_id in self._keyboards
                   if self._placement.get(kb_id) != old.get(kb_id)}
        for kb_id in self._keyboards:
            if kb_id in changed:
                self._mixer.set_placement(kb_id, self._cues(kb_id))
        self._repan(lambda key: key[0] in changed)
        self._sync_section()  # the pedal's bus may be another one now

    def _cues(self, keyboard_id: str) -> BusCues:
        if keyboard_id == SECTION_BUS:
            return bus_cues(SECTION_PLACEMENT)
        placement = self._placement.get(keyboard_id)
        if placement is None:
            return NEUTRAL_CUES
        cues = bus_cues(placement)
        if placement.pedal and self._pedal_db:
            cues = replace(cues, gain=cues.gain * 10.0 ** (self._pedal_db / 20.0))
        return cues

    def _set_pedal_volume(self, db: float) -> None:
        if db == self._pedal_db:
            return
        self._pedal_db = db
        for kb_id in self._keyboards:
            placement = self._placement.get(kb_id)
            if placement is not None and placement.pedal:
                self._mixer.set_placement(kb_id, self._cues(kb_id))

    def _pan(self, key: Key) -> float:
        note = key[2] if key[2] >= 0 else 60  # the blower stands in the middle
        return pipe_pan(note, self._width.get(key[1], 0), self._cues(key[0]).pan_offset)

    def _repan(self, matches: Callable[[Key], bool]) -> None:
        """Move the sounding keys that match; nothing restarts."""
        for key in self._sounding:
            if matches(key):
                self._mixer.set_pan(key, self._pan(key))

    def _shutdown(self, msg: Shutdown) -> None:
        self._release_all()
        self.shut_down = True

    def _full_sync(self, msg: FullSync) -> None:
        self._held.clear()
        self._voices.clear()
        self._samples.clear()
        self._reasons = {}
        self._synthesized = set()
        self._percussion = {}
        self._job_refs = {}
        self._job_id = 0  # a result of an earlier job belongs to another profile
        self._loading = False
        self._pending_job = False
        self._keyboards = {}
        self._channel_kb = {}
        self._splits = {}
        self._drawn = frozenset()
        self._noise = {}
        self._stop_noise_at = {}
        self._modulation = {}
        self._width = {}
        self._placement = {}
        self._section = Section()
        self.tuning = Tuning(msg.tuning.a4, msg.tuning.temperament)
        self.mode = msg.mode
        self._reverb = msg.reverb
        self._install_mixer()  # frees the previous profile's sources
        if self.mode == "sampler":
            self._pending_job = True
        elif self._bank_used:
            self._pending_job = True  # leaving sampler mode: free the bank
        for voice in msg.voices:
            self._voice_added(voice)
        self._placement_changed(msg.placement)  # before any note starts
        self._keyboards_changed(msg.keyboards)
        self._modulation_changed(msg.modulation)
        self._set_drawn(msg.drawn)  # not a register change: no stop noise
        self._section_changed(SectionChanged(msg.section))

    # -- floating division and accessories -------------------------------
        self._apply_treble(self._mixer)

    def _section_changed(self, msg: SectionChanged) -> None:
        self._section.set_entries(msg.entries)
        self._sync_section()
        self._requeue_prewarm()

    def _unison_note(self, msg: UnisonNote) -> None:
        self._section.note(msg)
        self._sync_section()

    def _section_keys(self) -> Iterable[Key]:
        return self._section.keys(self._voices, self._placement)

    def _sync_section(self) -> None:
        """``_sync`` for the fixed voices only (they follow no keyboard)."""
        desired = list(self._section_keys())
        for key in [k for k in self._sounding if is_fixed(k[1]) and k not in desired]:
            self._stop(key)
        for key in desired:
            if key not in self._sounding:
                self._start(key)

    # -- sampler --------------------------------------------------------

    def _sampler_config(self, msg: SamplerConfig) -> None:
        old, self._config = self._config, msg
        if old.library_root != msg.library_root and self._reverb.reverb_id.startswith("library:"):
            self._apply_reverb(self._mixer)  # another folder: the room may differ
        if self.mode == "sampler" and (old.library_root, old.sample_bits) != (
                msg.library_root, msg.sample_bits):
            self._pending_job = True
            if old.library_root != msg.library_root:
                self._reload_percussion()

    def _percussion_voice(self, voice_id: int, name: str):
        return _sampler().make_percussion(
            voice_id, name, self._percussion[voice_id], self._config.library_root)

    def _reload_percussion(self) -> None:
        for voice_id in self._percussion:
            voice = self._voices.get(voice_id)
            if voice is None or not self._sampled(voice_id):
                continue
            self._drop_voice_sound(voice_id)
            self._voices[voice_id] = self._percussion_voice(voice_id, voice.name)
        self._sync()
        self._requeue_prewarm()

    def _load_cancel(self, _msg: LoadCancel) -> None:
        if self._sampler is not None:
            self._sampler.cancel()

    def flush_pending(self) -> None:
        """Submit the wanted sample set if it changed (call when the inbox is idle)."""
        if not self._pending_job or self._sampler is None or not edition.SAMPLER:
            return
        self._pending_job = False
        self._job_counter += 1
        LoadJob = _sampler().LoadJob
        if self.mode != "sampler":
            self._job_id = self._job_counter
            self._bank_used = False
            self._sampler.submit(LoadJob(self._job_id, {}, self._config))
            self._report(SamplerStatus((), 0, True, None))
            return
        self._job_id = self._job_counter
        wanted = {vid: sample for vid, sample in self._samples.items()
                  if sample is not None and vid in self._voices and self._sampled(vid)}
        self._job_refs = {vid: _ref(sample) for vid, sample in wanted.items()}
        self._loading = True
        self._bank_used = True
        self._sampler.submit(LoadJob(self._job_id, wanted, self._config))
        self._report(self._status())

    def _status(self, loaded: SamplesLoaded | None = None) -> SamplerStatus:
        voices = []
        for vid in sorted(self._voices):
            voice = self._voices[vid]
            if vid in self._synthesized:
                continue
            if vid in self._percussion:
                if _sampler() is not None and isinstance(voice, _sampler().SilentVoice):
                    voices.append((vid, "missing-audio"))
                elif getattr(voice, "partial", False):
                    voices.append((vid, "partial"))
            elif self._samples.get(vid) is None:
                if not is_fixed(vid):  # an accessory with none is simply not there
                    voices.append((vid, "no-sample"))
            elif _plays_samples(voice):
                if vid in self._reasons:
                    voices.append((vid, self._reasons[vid]))
            elif self._loading:
                voices.append((vid, "loading"))
            else:
                voices.append((vid, self._reasons.get(vid, "not-loaded")))
        if loaded is None:
            return SamplerStatus(tuple(voices), 0, True, None)
        return SamplerStatus(tuple(voices), loaded.loaded_bytes, loaded.locked,
                             loaded.lock_warning)

    def _samples_loaded(self, msg: SamplesLoaded) -> None:
        if msg.job_id != self._job_id:
            return
        self._loading = False
        if self.mode != "sampler":
            return
        self._reasons = dict(msg.reasons)
        for vid, voice in list(self._voices.items()):
            if vid in self._synthesized or vid in self._percussion:
                continue
            sample = self._samples.get(vid)
            loaded = msg.voices.get(vid)
            if (sample is not None and loaded is not None
                    and self._job_refs.get(vid) == _ref(sample)):
                if (_plays_samples(voice) and voice.loaded == loaded
                        and voice.sample == sample):
                    continue
                self._drop_voice_sound(vid)
                self._voices[vid] = _sampler().make_voice(vid, voice.name, loaded, sample,
                                                 self._sample_rate, self.tuning)
            elif not isinstance(voice, _sampler().SilentVoice):
                self._drop_voice_sound(vid)
                self._voices[vid] = _sampler().SilentVoice(vid, voice.name)
        self._sync()
        self._report(self._status(msg))

    # -- sounding -------------------------------------------------------

    def _new_mixer(self) -> NativeMixer:
        mixer = self._mixer_factory(self._sample_rate, self._max_polyphony)
        mixer.set_master(self._master)
        self._apply_treble(mixer)
        self._apply_reverb(mixer)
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
        self._section_placed = False
        self._prepared.clear()
        for kb_id in self._keyboards:
            if kb_id in self._modulation:
                self._apply_modulation(self._modulation[kb_id])
            if kb_id in self._placement:
                self._mixer.set_placement(kb_id, self._cues(kb_id))
        self._resend_blocks()

    def _resend_blocks(self) -> None:
        for voice in self._voices.values():
            self._send_block(voice, glide=False)

    def _apply_modulation(self, entry: KeyboardModulation) -> None:
        self._mixer.set_modulation(entry.keyboard_id, entry.swell, entry.tremolo,
                                   tremolo_rate_hz=entry.tremolo_rate_hz,
                                   tremolo_depth_cents=entry.tremolo_depth_cents,
                                   swell_depth_db=entry.swell_depth_db,
                                   swell_shape=entry.swell_shape)

    def _drop_voice_sound(self, voice_id: int) -> None:
        """Stop the voice's keys and free its sources."""
        for key in list(self._sounding):
            if key[1] == voice_id:
                self._stop(key)
        remove = getattr(self._mixer, "remove_sources", None)
        if remove is not None:
            remove(lambda source_key: source_key[1] == voice_id)
        self._prepared = {item for item in self._prepared if item[0] != voice_id}

    # -- idle-time prewarm ------------------------------------------------

    def _on_a_keyboard(self, voice_id: int) -> bool:
        return any(voice_id in ids for _ch, ids in self._keyboards.values())

    def _requeue_prewarm(self) -> None:
        """Pipes still to build: drawn voices on a keyboard, in voice order."""
        self._prewarm = deque(
            (voice_id, note)
            for voice_id in sorted(self._drawn)
            if hasattr(self._voices.get(voice_id), "synth")
            and voice_id not in self._noise
            and self._on_a_keyboard(voice_id)
            for note in PREWARM_NOTES
            if (voice_id, note) not in self._prepared)
        self._prewarm.extend(
            (voice_id, note)
            for voice_id in self._section.switched_on()
            if self._prewarmable(self._voices.get(voice_id))
            for note in self._section.reachable(voice_id, PREWARM_NOTES)
            if (voice_id, note) not in self._prepared)

    @staticmethod
    def _prewarmable(voice) -> bool:
        """A voice that builds its pipes (sample voices have theirs loaded)."""
        return voice is not None and hasattr(voice, "pipe") and not _plays_samples(voice)

    def idle(self, budget_s: float) -> bool:
        """Build and upload queued pipes until the queue is empty or the budget
        has passed (checked after each pipe). Returns whether work remains."""
        start = self._clock()
        while self._prewarm:
            voice_id, note = self._prewarm.popleft()
            voice = self._voices.get(voice_id)
            wanted = (self._section.is_on(voice_id) if is_fixed(voice_id)
                      else voice_id in self._drawn)
            if not wanted or not self._prewarmable(voice):
                continue
            self._mixer.prepare(voice.pipe(note))
            self._prepared.add((voice_id, note))
            if self._clock() - start >= budget_s:
                break
        return bool(self._prewarm)

    def _release_all_message(self, _msg: ReleaseAll) -> None:
        self._release_all()
        self._sync()  # the blower follows the registers, not the keys

    def _release_all(self) -> None:
        self._mixer.release_all()
        self._sounding.clear()
        self._held.clear()
        self._section.release_all()

    def _desired(self) -> Iterable[Key]:
        for channel, notes in self._held.items():
            kb_id = self._channel_kb.get(channel)
            if kb_id is None:
                continue
            for voice_id in self._keyboards[kb_id][1]:
                if (voice_id in self._drawn and voice_id in self._voices
                        and voice_id not in self._noise):
                    for note in sorted(notes):
                        if self._plays_note(kb_id, voice_id, note):
                            yield (kb_id, voice_id, note)
        for voice_id, role in self._noise.items():
            if role != "blower" or voice_id not in self._drawn:
                continue
            kb_id = self._keyboard_of(voice_id)
            if kb_id is not None and _plays_samples(self._voices.get(voice_id)):
                yield (kb_id, voice_id, BLOWER_NOTE)
        yield from self._section_keys()

    def _plays_note(self, keyboard_id: str, voice_id: int, note: int) -> bool:
        """Whether a voice of a split keyboard reaches this note."""
        split = self._splits.get(keyboard_id)
        if split is None:
            return True
        key, ranges = split
        part = ranges.get(voice_id)
        if part == "bass":
            return note < key
        return part != "discant" or note >= key

    # -- noises -----------------------------------------------------------

    def _keyboard_of(self, voice_id: int) -> str | None:
        return next((kb_id for kb_id, (_ch, ids) in self._keyboards.items()
                     if voice_id in ids), None)

    def _one_shot(self, key: Key, note: int, released: bool) -> None:
        """Start a noise that ends by itself; ``key`` only names it in the mixer."""
        voice = self._voices.get(key[1])
        if not _plays_samples(voice):
            return
        pipe = voice.noise(note, released)
        if not pipe.audible:
            return
        pan = pipe_pan(note, self._width.get(key[1], 0), self._cues(key[0]).pan_offset)
        self._mixer.note_on(key, pipe, pipe.mixer_gain, pan=pan)

    def _key_noise(self, keyboard_id: str, note: int, released: bool) -> None:
        for voice_id in self._keyboards[keyboard_id][1]:
            if self._noise.get(voice_id) == "key" and voice_id in self._drawn:
                # Its own key, so letting go does not cut the press short.
                self._one_shot((keyboard_id, voice_id, note + 128 if released else note),
                               note, released)

    def _stop_noise(self, changed_voice: int, released: bool) -> None:
        now = self._clock()
        for voice_id, role in self._noise.items():
            voice = self._voices.get(voice_id)
            kb_id = self._keyboard_of(voice_id)
            if (role != "stop" or voice_id not in self._drawn or kb_id is None
                    or not _plays_samples(voice) or not voice.noise_keys
                    or now - self._stop_noise_at.get(voice_id, -1e9) < STOP_NOISE_GAP_S):
                continue
            self._stop_noise_at[voice_id] = now
            self._stop_noises += 1
            keys = voice.noise_keys
            self._one_shot((kb_id, voice_id, -(2 + self._stop_noises % 16)),
                           keys[changed_voice % len(keys)], released)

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

    def _pipe(self, key: Key):
        voice = self._voices[key[1]]
        if _plays_samples(voice):
            if key[2] == BLOWER_NOTE:
                return voice.noise(0, False)
            return voice.pipe(sampled_note(key[1], key[2], voice.loaded.keys),
                              self._shaken(key[0]))
        return voice.pipe(key[2])

    def _start(self, key: Key) -> None:
        pipe = self._pipe(key)
        if key[0] == SECTION_BUS and not self._section_placed:
            self._mixer.set_placement(SECTION_BUS, self._cues(SECTION_BUS))
            self._section_placed = True
        gain = getattr(pipe, "mixer_gain", None)
        if gain is None:
            # The section's levels were tuned by ear: no pedal boost on top.
            gain = (DEFAULT_GAIN * section_gain(key[1]) if is_fixed(key[1])
                    else self._pipe_gain(key[0], pipe))
        elif _plays_samples(self._voices[key[1]]):
            gain *= sampled_gain(key[1])
        self._mixer.note_on(key, pipe, gain, pan=self._pan(key))
        self._sounding[key] = pipe

    def _pipe_gain(self, keyboard_id: str, pipe) -> float:
        """A sample brings its own gain; a synth pipe is louder on the pedal."""
        gain = getattr(pipe, "mixer_gain", None)
        if gain is not None:
            return gain
        placement = self._placement.get(keyboard_id)
        if placement is None or not placement.pedal:
            return DEFAULT_GAIN
        return DEFAULT_GAIN * 10.0 ** (PEDAL_SYNTH_GAIN_DB / 20.0)

    def _stop(self, key: Key) -> None:
        if self._sounding.pop(key, None) is not None:
            self._mixer.note_off(key)
