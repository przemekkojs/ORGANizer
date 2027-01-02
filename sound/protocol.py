"""Picklable messages between the app and the sound engine process."""
from __future__ import annotations

from dataclasses import dataclass

# -- app -> engine ------------------------------------------------------


@dataclass(frozen=True)
class VoiceSample:
    """The profile's sample reference, without Qt or organizer types."""
    library_voice_id: str
    rel_path: str
    volume_db: float = 0.0
    cents: float = 0.0
    release_ms: int | None = None  # None: the whole recorded release
    notes: tuple[tuple[int, float, float], ...] = ()  # (note, dB, cents) on top, sorted
    noise_role: str | None = None  # set by the engine from VoiceAdded/Changed


@dataclass(frozen=True)
class VoiceAdded:
    voice_id: int
    name: str
    voice_type: str
    footage: str | None
    sample: VoiceSample | None = None
    synth: tuple[tuple[str, float], ...] = ()
    width: int = 0  # -100..100: how far the pipes stand apart (sound.spatial)
    correction: tuple = ()  # sound.synth.fit_data.Correction; () = not fitted
    noise_role: str | None = None  # "blower" | "stop" | "key": a noise, not a pipe
    synthesized: bool = False  # sampler mode: the synth plays it
    percussion: str | None = None  # sampler mode: an accessory's set of WAV files
    ranks: tuple[tuple[str, str], ...] = ()  # a mixture's (type, footage); () = from the name
    repeats: bool | None = None  # a mixture's breaks; None = from the name


@dataclass(frozen=True)
class VoiceChanged:
    voice_id: int
    name: str
    voice_type: str
    footage: str | None
    sample: VoiceSample | None = None
    synth: tuple[tuple[str, float], ...] = ()
    width: int = 0  # -100..100: how far the pipes stand apart (sound.spatial)
    correction: tuple = ()  # sound.synth.fit_data.Correction; () = not fitted
    noise_role: str | None = None  # "blower" | "stop" | "key": a noise, not a pipe
    synthesized: bool = False  # sampler mode: the synth plays it
    percussion: str | None = None  # sampler mode: an accessory's set of WAV files
    ranks: tuple[tuple[str, str], ...] = ()  # a mixture's (type, footage); () = from the name
    repeats: bool | None = None  # a mixture's breaks; None = from the name


@dataclass(frozen=True)
class SamplerConfig:
    """App -> engine; sent before ``FullSync`` and on change."""
    library_root: str  # absolute; "" = no library
    sample_bits: int  # 16 | 24
    memory_limit_percent: int  # 10..95


@dataclass(frozen=True)
class LoadCancel:
    """App -> engine: stop the running load (user)."""


@dataclass(frozen=True)
class LoadProgress:
    """Engine -> app, at most every 0.1 s, plus once at each phase start."""
    job: int
    phase: str  # "free" | "headers" | "samples"
    done: int
    total: int
    bytes_done: int
    bytes_total: int


@dataclass(frozen=True)
class LoadFinished:
    """Engine -> app; not sent for a superseded job."""
    job: int
    status: str  # "ok" | "cancelled" | "refused" | "aborted" | "error"
    message: str  # user-facing text ("" for ok/cancelled)


@dataclass(frozen=True)
class SamplerStatus:
    """Engine -> app, after every installed job and on mode change.

    ``voices`` lists ``(voice_id, reason)`` for every sampler voice that is not
    fully playable. Reasons: loading, no-sample, missing-voice, broken-voice,
    missing-audio, partial, not-loaded.
    """
    voices: tuple[tuple[int, str], ...]
    loaded_bytes: int
    locked: bool
    lock_warning: str | None


@dataclass(frozen=True)
class VoiceRemoved:
    voice_id: int


@dataclass(frozen=True)
class KeyboardsChanged:
    """Every keyboard as ``(keyboard_id, logical channel, voice_ids)``.
    ``splits``: the split keyboards only, as ``(keyboard_id, split key,
    ((voice_id, "bass" | "discant"), ...))``; the key is the first discant note."""
    keyboards: tuple[tuple[str, int, tuple[int, ...]], ...]
    splits: tuple[tuple[str, int, tuple[tuple[int, str], ...]], ...] = ()


@dataclass(frozen=True)
class DrawnState:
    """Voices that are effectively drawn (``Voice.is_enabled``)."""
    drawn_voice_ids: frozenset[int]


@dataclass(frozen=True)
class NoteEvent:
    channel: int
    note: int
    on: bool


@dataclass(frozen=True)
class Feed:
    """The keys of a keyboard channel that play a fixed voice (``sound.section``).
    ``direct``: only the keyboard's own keys, not what couplers bring to it."""
    channel: int
    low: int = 0
    high: int = 127
    shift: int = 0
    direct: bool = False
    # Only the lowest / highest of the channel's held keys (both: either).
    bass: bool = False
    melody: bool = False


@dataclass(frozen=True)
class SectionEntry:
    voice_id: int
    feeds: tuple[Feed, ...]  # () = off


@dataclass(frozen=True)
class SectionChanged:
    """Every switched-on fixed voice."""
    entries: tuple[SectionEntry, ...]


@dataclass(frozen=True)
class UnisonNote:
    """A note reaching a keyboard channel at unison (octave couplers left out);
    ``direct``: a key of that keyboard itself."""
    channel: int
    note: int
    on: bool
    direct: bool = False


@dataclass(frozen=True)
class SettingsChanged:
    sample_rate: int
    max_polyphony: int
    master_volume: float
    pedal_volume_db: float = 0.0
    high_note_db: float = 2.0
    treble_hz: int = 3000
    treble_cut_db: float = 6.0


@dataclass(frozen=True)
class AudioConfigChanged:
    """Reopen the audio stream with these; the core (voices, held notes,
    sources) is untouched."""
    device: str | None
    buffer_size: int
    driver: str


@dataclass(frozen=True)
class ReleaseAll:
    """Release every pipe and forget held notes (MIDI input stopped or was
    lost, so their Note Offs may never come); voices, keyboards and the drawn
    state are kept."""


@dataclass(frozen=True)
class TuningChanged:
    a4: float
    temperament: str


@dataclass(frozen=True)
class ReverbChanged:
    """The room (a bank id: ``none``, ``builtin:<size>``, ``library:<id>``) and
    the dry/room levels, each 0..100, and the stereo width of the room, 0..200
    percent (100 = as recorded)."""
    reverb_id: str
    dry: int
    room: int
    width: int = 140


@dataclass(frozen=True)
class KeyboardModulation:
    keyboard_id: str
    swell: int | None  # effective value 0..127; None = open
    tremolo: bool  # effective Tremolo.is_enabled
    tremolo_rate_hz: float | None = None  # None = the default rate
    tremolo_depth_cents: float | None = None  # None = the default depth
    swell_depth_db: float | None = None  # None = the default depth
    swell_shape: str | None = None  # None = the default shape


@dataclass(frozen=True)
class ModulationChanged:
    """Every keyboard, in ``KeyboardsChanged`` order."""
    keyboards: tuple[KeyboardModulation, ...]


@dataclass(frozen=True)
class KeyboardPlacement:
    keyboard_id: str
    lr: str  # sound.spatial.LEFT_RIGHT
    height: str  # sound.spatial.HEIGHTS
    depth: str  # sound.spatial.DEPTHS
    pedal: bool


@dataclass(frozen=True)
class PlacementChanged:
    """Every keyboard. Apart from ``KeyboardsChanged``, which restarts held keys."""
    keyboards: tuple[KeyboardPlacement, ...]


@dataclass(frozen=True)
class RecordStart:
    """Record the output into a WAV file at ``path``."""

    path: str


@dataclass(frozen=True)
class RecordStop:
    pass


@dataclass(frozen=True)
class RecordStatus:
    """Engine -> app: ``active`` with an ``error`` means parts were lost."""

    active: bool
    error: str | None = None


@dataclass(frozen=True)
class Shutdown:
    pass


@dataclass(frozen=True)
class FullSync:
    voices: tuple[VoiceAdded, ...]
    keyboards: KeyboardsChanged
    drawn: DrawnState
    tuning: TuningChanged = TuningChanged(440.0, "equal")
    modulation: ModulationChanged = ModulationChanged(())
    mode: str = "synth"
    reverb: ReverbChanged = ReverbChanged("none", 100, 0)
    placement: PlacementChanged = PlacementChanged(())
    section: tuple[SectionEntry, ...] = ()


# -- engine -> app ------------------------------------------------------


@dataclass(frozen=True)
class Stage:
    name: str
    fraction: float


@dataclass(frozen=True)
class Ready:
    pass


@dataclass(frozen=True)
class Failed:
    error: str


# StreamStatus.error of an open stream that later stopped by itself (not a
# failed open).
STREAM_STOPPED = "audio stream stopped"


@dataclass(frozen=True)
class StreamStatus:
    """Sent after every attempt to open the audio stream, and when an open
    stream stops by itself (``error == STREAM_STOPPED``)."""
    open: bool
    error: str | None
    driver: str


@dataclass(frozen=True)
class AnalysisWatch:
    """app -> engine: send `Analysis` while ``on``; ``wet`` adds the reverb."""
    on: bool
    wet: bool = False


@dataclass(frozen=True)
class Analysis:
    """engine -> app: band levels in dB (`sound.treble.band_frequencies`) and
    the output's peaks since the last one."""
    dry: tuple[float, ...]
    wet: tuple[float, ...]  # () unless asked
    left: float
    right: float


@dataclass(frozen=True)
class Stats:
    active_pipes: int
    underruns: int
    limiter_active: bool = False  # limiter_hits rose since the previous Stats
    peak: float = 0.0  # loudest output sample since the previous Stats, 0..1+ (pre-limiter)
