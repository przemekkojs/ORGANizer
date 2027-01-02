import logging
import json
import uuid
from organizer.models.harmonizer_settings import HarmonizerSettings, read_harmonizer
from dataclasses import dataclass, field
from typing import Any

from midi.constants import COMBINATION_LOGICAL_CHANNEL, COUPLER_LOGICAL_CHANNEL
from midi.switches import (DEFAULT_TYPE, NRPN_LSB_CC, NRPN_MSB_CC, SWITCH_TYPES,
                           SYSEX_END, SYSEX_START)
import edition
from organizer.models.aux_registers import AuxRegister, keys_for
from organizer.models.engine_options import (
    DEFAULT_ENGINE_MODE,
    DEFAULT_REVERB_DRY,
    DEFAULT_REVERB_ID,
    DEFAULT_REVERB_ROOM,
    DEFAULT_REVERB_WIDTH,
    DEFAULT_TEMPERAMENT,
    DEFAULT_TUNING_A4,
    read_engine_mode,
    read_level, read_width,
    read_reverb_id,
    read_temperament,
    read_tuning_a4,
)
from organizer.models.keyboard_inputs import (
    KeyboardInput, input_to_dict, read_inputs,
)
from organizer.models.sample_ref import SampleVoiceRef, read_sample_ref, read_noise_role
from organizer.models.synth_data import clean_overrides
from organizer.models.synth_fit import VoiceFit, read_voice_fit
from organizer.models.voice_types import read_ranks, VoiceType
from sound.expression import DEFAULT_SWELL_DEPTH_DB, DEFAULT_SWELL_SHAPE
from sound.section import ACCESSORIES, STOPS
from sound.spatial import (DEPTHS, HEIGHTS, LEFT_RIGHT, MAX_WIDTH, Placement,
                           default_height)

logger = logging.getLogger(__name__)

MAX_ORGAN_KEYBOARDS = 6
# A keyboard or swell created from samples has no MIDI device yet.
UNASSIGNED_DEVICE = ""
TREMOLO_RATE_RANGE = (0.5, 15.0)
TREMOLO_DEPTH_RANGE = (1.0, 100.0)  # cents, peak deviation each way


def is_assigned(device_id: str) -> bool:
    return bool(device_id) and device_id != UNASSIGNED_DEVICE
MAX_COMBINATIONS = 10000
COUPLER_NOTES_PER_DESTINATION = 21
EDGE_COUPLER_LOGICAL_CHANNEL = COMBINATION_LOGICAL_CHANNEL
_COUPLER_SHIFT_NOTE_OFFSETS = {0: 0, 12: 1, -12: 2}


_POSITION_VALUES = (("position_lr", LEFT_RIGHT), ("position_height", HEIGHTS),
                    ("position_depth", DEPTHS))


def _read_key_options(item: dict) -> dict:
    """Stored keyboard options; anything invalid is the default."""
    low, high = (
        value if isinstance(value, int) and not isinstance(value, bool)
        and 0 <= value <= 127 else None
        for value in (item.get("key_low"), item.get("key_high"))
    )
    if low is not None and high is not None and low > high:
        low, high = high, low
    short_octave = item.get("short_octave") is True
    no_cis = item.get("no_cis") is True and not short_octave
    inverted = (item.get("inverted") is True and not short_octave
                and not no_cis and low is not None and high is not None)
    return {"key_low": low, "key_high": high, "short_octave": short_octave,
            "no_cis": no_cis, "inverted": inverted}


DEFAULT_SPLIT_KEY = 61  # cis1
VOICE_RANGES = ("bass", "discant")  # no entry: the voice plays every key


def clamp_split_key(key: int, low: int | None, high: int | None) -> int:
    """The split key (first discant note) kept inside the keyboard's compass."""
    return max(0 if low is None else low, min(127 if high is None else high, key))


def _read_split(item: dict, options: dict, voice_ids: list[int] | None) -> dict:
    """Stored split keyboard settings; anything invalid is the default."""
    enabled = item.get("split_enabled") is True
    key = item.get("split_key")
    if not isinstance(key, int) or isinstance(key, bool) or not 0 <= key <= 127:
        key = DEFAULT_SPLIT_KEY if enabled else None
    if key is not None:
        key = clamp_split_key(key, options["key_low"], options["key_high"])
    stored = item.get("voice_ranges")
    stored = stored if isinstance(stored, dict) else {}
    ranges = {voice_id: stored[str(voice_id)] for voice_id in voice_ids or []
              if stored.get(str(voice_id)) in VOICE_RANGES}
    return {"split_enabled": enabled, "split_key": key, "voice_ranges": ranges}


def _width(value: object) -> int:
    """A stored width, clamped; anything else is 0."""
    if not isinstance(value, int) or isinstance(value, bool):
        return 0
    return max(-MAX_WIDTH, min(MAX_WIDTH, value))


@dataclass
class OrganKeyboard:
    object_id: str
    name: str
    keyboard_type: str
    device_id: str
    channel: int
    voice_ids: list[int] | None = None
    coupler_slot: int = 0
    reed_off: bool = False
    mixture_off: bool = False
    # Optional swell shown in this keyboard's Console header (persisted).
    swell_id: str | None = None
    # Where the keyboard stands (sound.spatial); None = the default of its type.
    position_lr: str | None = None
    position_height: str | None = None
    position_depth: str | None = None
    # Place in the manual hierarchy, 1 = lowest (models.manual_order).
    manual_rank: int | None = None
    # Historical options of the keyboard's own keys (midi.keyboard_options).
    key_low: int | None = None
    key_high: int | None = None
    short_octave: bool = False
    no_cis: bool = False
    inverted: bool = False
    # Split keyboard: split_key is the first discant note; voice_ranges holds
    # "bass" / "discant" per voice (built-in engine only).
    split_enabled: bool = False
    split_key: int | None = None
    voice_ranges: dict[int, str] = field(default_factory=dict)
    # {1..5: ticked voice ids}; the active number is runtime only.
    registrations: dict[int, list[int]] = field(default_factory=dict)
    registration: int | None = field(default=None, compare=False)
    # Empty = the one plain input ``device_id``; else the first is on it.
    inputs: list[KeyboardInput] = field(default_factory=list)
    # Runtime only (never persisted): group switches, ON = group sounds.
    anches_on: bool = field(default=True, compare=False)
    sostenuto_on: bool = field(default=False, compare=False)  # runtime only
    fonds_on: bool = field(default=True, compare=False)
    # Runtime only: OFF silences the couplers heard when playing this keyboard.
    couplers_on: bool = field(default=True, compare=False)
    octaves_on: bool = field(default=True, compare=False)

    def placement(self) -> Placement:
        pedal = self.keyboard_type == "Pedal"
        return Placement(self.position_lr or "center",
                         self.position_height or default_height(pedal),
                         self.position_depth or "middle", pedal)


@dataclass
class ControllerObject:
    object_id: str
    name: str
    device_id: str
    cc: int = 11
    # The pedal's own range of CC values, stretched to 0..127.
    cc_min: int = 0
    cc_max: int = 127
    value: int = 0
    active: bool = True
    inverted: bool = False
    host_confirms: bool = False
    # Swells only: attenuation when closed and the curve to open (sound.expression).
    swell_depth_db: float = DEFAULT_SWELL_DEPTH_DB
    swell_shape: str = DEFAULT_SWELL_SHAPE
    # Runtime only: until set, the pedal position is unknown.
    value_received: bool = field(default=False, repr=False, compare=False)


SWITCH_OUTPUT_KINDS = ("note", "nrpn", "none")
_CC_SWITCH_TYPES = ("cc", "momentary-cc", "alternating-cc")
_NRPN_SWITCH_TYPES = ("nrpn", "momentary-nrpn")


def _in_range(value: Any, low: int, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def _is_sysex(value: Any) -> bool:
    """One constant SysEx message as ``SwitchEvent.sysex`` spells it."""
    if not isinstance(value, str):
        return False
    try:
        data = bytes.fromhex(value)
    except ValueError:
        return False
    return (
        len(data) >= 2
        and data.hex(" ") == value
        and data[0] == SYSEX_START
        and data[-1] == SYSEX_END
        and all(byte < 0x80 for byte in data[1:-1])
    )


@dataclass
class SwitchOutput:
    """What is sent to MIDI OUT instead of "same as input"."""

    kind: str  # "note" | "nrpn" | "none"
    channel: int = 1
    number: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "channel": self.channel, "number": self.number}

    def validate(self) -> None:
        if (
            self.kind not in SWITCH_OUTPUT_KINDS
            or not _in_range(self.channel, 1, 16)
            or not _in_range(self.number, 0, 16383 if self.kind == "nrpn" else 127)
        ):
            raise ValueError("Invalid MIDI output")


@dataclass
class MidiControlAssignment:
    # "note" type: the input. Other types: the optional host note.
    channel: int | None
    note: int | None
    device_ids: list[str] | None = None
    host_confirms: bool = False
    type: str = DEFAULT_TYPE
    # The input of the other types: channel and number, or the SysEx bytes.
    input_channel: int | None = None
    number: int | None = None
    sysex: str | None = None
    output: SwitchOutput | None = None  # None = same as input

    @property
    def is_plain(self) -> bool:
        return self.type == DEFAULT_TYPE and self.output is None

    @property
    def has_host_note(self) -> bool:
        return self.channel is not None and self.note is not None

    def validate(self) -> None:
        """Field rules of one assignment; collisions are the service's job."""
        if self.type not in SWITCH_TYPES:
            raise ValueError("Unknown MIDI message type")
        no_note = self.channel is None and self.note is None
        note_ok = _in_range(self.channel, 1, 16) and _in_range(self.note, 0, 127)
        if not note_ok and (self.type == DEFAULT_TYPE or not no_note):
            raise ValueError("Invalid MIDI control assignment")

        if self.type == DEFAULT_TYPE:
            valid = (self.input_channel, self.number, self.sysex) == (None,) * 3
        elif self.type == "momentary-sysex":
            valid = (
                self.input_channel is None
                and self.number is None
                and _is_sysex(self.sysex)
            )
        else:
            highest = 16383 if self.type in _NRPN_SWITCH_TYPES else 127
            valid = (
                self.sysex is None
                and _in_range(self.input_channel, 1, 16)
                and _in_range(self.number, 0, highest)
            )
        if not valid:
            raise ValueError("Invalid MIDI control assignment")
        if self.type in _CC_SWITCH_TYPES and self.number in (NRPN_MSB_CC, NRPN_LSB_CC):
            raise ValueError(f"MIDI CC {self.number} is reserved for NRPN")
        if self.output is not None:
            self.output.validate()

    def to_dict(self) -> dict[str, Any]:
        result = {
            "channel": self.channel,
            "note": self.note,
            "device_ids": self.device_ids,
            "host_confirms": self.host_confirms,
        }
        if self.type != DEFAULT_TYPE:
            result["type"] = self.type
        for key in ("input_channel", "number", "sysex"):
            if getattr(self, key) is not None:
                result[key] = getattr(self, key)
        if self.output is not None:
            result["output"] = self.output.to_dict()
        return result


@dataclass
class GeneralSwellObject(ControllerObject):
    swell_ids: list[str] = field(default_factory=list)


@dataclass
class Voice:
    voice_id: int
    name: str
    enabled: bool = False
    legacy_midi_message: object | None = None
    crescendo_enabled: bool = False
    # Runtime: the keyboard registration (1-5) overriding this voice.
    registration_enabled: bool | None = field(default=None, repr=False, compare=False)
    general_enabled: bool | None = field(default=None, repr=False, compare=False)
    voice_type: VoiceType = VoiceType.PRINCIPAL
    footage: str | None = None
    anches: bool = False
    # Synth parameters set by hand (sound.synth.params); the rest follow the name preset.
    synth: dict[str, float] = field(default_factory=dict)
    # Runtime only: silenced by a Reed/Mixture canceler. Never persisted.
    cancelled: bool = field(default=False, repr=False, compare=False)
    # Runtime only: beyond the voice limit of this edition. Never persisted; the
    # stored state of a locked voice is never changed.
    locked: bool = field(default=False, repr=False, compare=False)
    # Sampler mode: the library voice this register plays (optional, additive).
    sample: SampleVoiceRef | None = None
    # -100..100: how far the pipes stand apart (sound.spatial).
    width: int = 0
    # Synth mode: the voice fitted to a recording (optional, additive).
    fit: VoiceFit | None = None
    # Sampler mode: a noise instead of a pipe (sample_ref.NOISE_ROLES).
    noise_role: str | None = None
    # Sampler mode: the synth plays this voice instead of samples.
    synthesized: bool = False
    # A mixture's hand-set (type, footage) ranks and breaks; () and None follow
    # the name (sound.synth.mixture).
    ranks: tuple[tuple[str, str], ...] = ()
    repeats: bool | None = None
    # Accessories only: the set of WAV files played instead of a library voice
    # (voicelib.percussion); at most one of it and ``sample``.
    percussion: str | None = None

    @property
    def drawn(self) -> bool:
        """Effective register state ignoring any canceler."""
        # Crescendo outranks a General, which stands in for the hand register.
        if self.registration_enabled is not None:
            base = self.registration_enabled
        else:
            base = self.enabled if self.general_enabled is None else self.general_enabled
        return base or self.crescendo_enabled

    @property
    def is_enabled(self) -> bool:
        return self.drawn and not self.cancelled and not self.locked

    @property
    def midi_channel(self) -> int:
        return 14 + self.voice_id // 128

    @property
    def midi_note(self) -> int:
        return self.voice_id % 128


EDGE_COUPLER_MODES = ("bass", "melody")


def is_default_on_coupler(key: tuple) -> bool:
    """Same-keyboard unison couplers (I/I, II/II, P/P) are ON by default:
    without one no channel-coupler route targets that keyboard, so it is
    silent. Used wherever a coupler state is seeded (new coupler, General,
    empty combination slot, Cancel)."""
    if len(key) != 3:  # bass and melody couplers
        return False
    source_id, destination_id, octave_shift = key
    return source_id == destination_id and octave_shift == 0


@dataclass
class Coupler:
    source_id: str
    destination_id: str
    octave_shift: int
    enabled: bool = False
    crescendo_enabled: bool = False
    source_slot: int = 0
    destination_slot: int = 0
    general_enabled: bool | None = field(default=None, repr=False, compare=False)
    mode: str = "all"  # or "bass" / "melody": the lowest / highest held key
    # Runtime only: silenced by a Couplers or Octaves switch.
    cancelled: bool = field(default=False, repr=False, compare=False)
    # Runtime only: kept sounding by the General Coupler.
    general_coupled: bool = field(default=False, repr=False, compare=False)

    @property
    def switch_kind(self) -> str | None:
        """The switch that silences it; a keyboard's own unison has none."""
        if self.octave_shift:
            return "octaves"
        return None if self.source_id == self.destination_id else "couplers"

    @property
    def sounds(self) -> bool:
        """What reaches the host and the routing; ``is_enabled`` is its state."""
        return (self.is_enabled or self.general_coupled) and not self.cancelled

    @property
    def route(self) -> tuple[str, str, int]:
        return self.source_id, self.destination_id, self.octave_shift

    @property
    def key(self) -> tuple:
        """(source, destination, shift), plus the mode for bass and melody."""
        return self.route if self.mode == "all" else (*self.route, self.mode)

    @property
    def midi_channel(self) -> int:
        return (
            COUPLER_LOGICAL_CHANNEL if self.mode == "all"
            else EDGE_COUPLER_LOGICAL_CHANNEL
        )

    @property
    def is_enabled(self) -> bool:
        # Crescendo outranks a General, which stands in for the hand register.
        base = self.enabled if self.general_enabled is None else self.general_enabled
        return base or self.crescendo_enabled

    @property
    def midi_note(self) -> int:
        if self.mode != "all":
            return (
                self.destination_slot * 2 * MAX_ORGAN_KEYBOARDS
                + self.source_slot * 2
                + EDGE_COUPLER_MODES.index(self.mode)
            )
        return coupler_midi_note(
            self.source_slot, self.destination_slot, self.octave_shift
        )


@dataclass
class Tremolo:
    """Per-keyboard Tremolo (one per keyboard, not a Voice; no sound yet)."""

    keyboard_id: str
    enabled: bool = False
    crescendo_enabled: bool = False
    general_enabled: bool | None = field(default=None, repr=False, compare=False)
    # Runtime only: the effective state last announced to the tremolo
    # listeners (assignment feedback), so a difference is sent once.
    announced: bool | None = field(default=None, repr=False, compare=False)
    # Optional tremulant rate (Hz) taken from a sample set; None = default.
    rate_hz: float | None = None
    # Optional pitch depth (cents); None = default.
    depth_cents: float | None = None

    @property
    def drawn(self) -> bool:
        # Same rule as Voice.drawn: Crescendo outranks a General, which
        # stands in for the hand register.
        base = self.enabled if self.general_enabled is None else self.general_enabled
        return base or self.crescendo_enabled

    @property
    def is_enabled(self) -> bool:
        return self.drawn


MAX_CRESCENDO_STAGES = 128


@dataclass
class CrescendoStage:
    stage_id: str
    voice_actions: dict[int, bool] = field(default_factory=dict)
    coupler_actions: dict[tuple[str, str, int], bool] = field(default_factory=dict)
    # Keyed by keyboard id (one Tremolo per keyboard).
    tremolo_actions: dict[str, bool] = field(default_factory=dict)
    # Keyed as models.aux_registers says.
    aux_actions: dict[str, bool] = field(default_factory=dict)


DIVISIONALS_PER_KEYBOARD = 8


@dataclass
class Divisional:
    """One keyboard's voices and tremolo, stored in a combination number."""

    voice_states: dict[int, bool] = field(default_factory=dict)
    tremolo: bool = False
    aux_states: dict[str, bool] = field(default_factory=dict)  # accessories only


@dataclass
class CombinationPreset:
    voice_states: dict[int, bool] = field(default_factory=dict)
    coupler_states: dict[tuple[str, str, int], bool] = field(default_factory=dict)
    tremolo_states: dict[str, bool] = field(default_factory=dict)
    # (keyboard_id, 0..7) -> Divisional
    divisionals: dict[tuple[str, int], Divisional] = field(default_factory=dict)
    aux_states: dict[str, bool] = field(default_factory=dict)


@dataclass
class RegisterGeneral:
    general_id: str
    name: str
    voice_states: dict[int, bool] = field(default_factory=dict)
    coupler_states: dict[tuple[str, str, int], bool] = field(default_factory=dict)
    tremolo_states: dict[str, bool] = field(default_factory=dict)
    aux_states: dict[str, bool] = field(default_factory=dict)


@dataclass
class OrganState:
    keyboards: list[OrganKeyboard] = field(default_factory=list)
    voices: dict[int, Voice] = field(default_factory=dict)
    combinations: ControllerObject | None = None
    crescendo: ControllerObject | None = None
    swells: list[ControllerObject] = field(default_factory=list)
    general_swells: list[GeneralSwellObject] = field(default_factory=list)
    couplers: list[Coupler] = field(default_factory=list)
    crescendo_stages: list[CrescendoStage] = field(default_factory=list)
    combination_presets: dict[int, CombinationPreset] = field(default_factory=dict)
    selected_combination: int = 0
    generals: list[RegisterGeneral] = field(default_factory=list)
    midi_assignments: dict[str, MidiControlAssignment] = field(default_factory=dict)
    console_keyboard_order: list[str] = field(default_factory=list)
    harmonizer: HarmonizerSettings = field(default_factory=HarmonizerSettings)
    engine_mode: str = DEFAULT_ENGINE_MODE
    tuning_a4: float = DEFAULT_TUNING_A4
    temperament: str = DEFAULT_TEMPERAMENT
    reverb_id: str = DEFAULT_REVERB_ID
    reverb_dry: int = DEFAULT_REVERB_DRY
    reverb_room: int = DEFAULT_REVERB_ROOM
    reverb_width: int = DEFAULT_REVERB_WIDTH
    # The Floating Division on the Console and in the engine.
    floating_enabled: bool = True
    # A ready instrument whose definition cannot be changed.
    locked: bool = False
    general_reed_off: bool = False
    general_mixture_off: bool = False
    general_anches_on: bool = field(default=True, compare=False)
    general_fonds_on: bool = field(default=True, compare=False)
    general_couplers_on: bool = field(default=True, compare=False)
    general_octaves_on: bool = field(default=True, compare=False)
    # Runtime only: the coupling pyramid (models.pyramid_keys) sounds.
    general_coupler_on: bool = field(default=False, compare=False)
    # One per keyboard, keyed by keyboard id (see ensure_tremolos).
    tremolos: dict[str, Tremolo] = field(default_factory=dict)
    # The Floating Division and accessory switches, keyed as aux_registers says.
    aux: dict[str, AuxRegister] = field(default_factory=dict, compare=False)
    # The section's own voices (sound.section), outside the user's 256.
    fixed_voices: dict[int, Voice] = field(default_factory=dict, compare=False)

    def __post_init__(self) -> None:
        self.ensure_aux()

    def ensure_crescendo(self) -> None:
        """Every instrument has its one Crescendo; it needs no MIDI device
        (the slider and stages work without one)."""
        if self.crescendo is None:
            self.crescendo = ControllerObject(
                str(uuid.uuid4()), "Crescendo", UNASSIGNED_DEVICE, 11
            )

    def ensure_tremolos(self) -> None:
        """Give every keyboard a tremolo and drop those of removed keyboards."""
        keyboard_ids = [item.object_id for item in self.keyboards]
        for keyboard_id in keyboard_ids:
            if keyboard_id not in self.tremolos:
                self.tremolos[keyboard_id] = Tremolo(keyboard_id)
        for keyboard_id in [k for k in self.tremolos if k not in keyboard_ids]:
            del self.tremolos[keyboard_id]
        self.ensure_aux()

    def ensure_aux(self) -> None:
        """The section's voices and one switch for everything it offers."""
        for item in (*STOPS, *ACCESSORIES):
            if item.voice_id not in self.fixed_voices:
                self.fixed_voices[item.voice_id] = Voice(
                    item.voice_id, item.name, voice_type=VoiceType(item.voice_type),
                    footage=item.footage)
        keys = keys_for(self.keyboards)
        for key in keys:
            if key not in self.aux:
                self.aux[key] = AuxRegister(key)
        for key in self.aux.keys() - set(keys):
            del self.aux[key]

    def voice(self, voice_id: int) -> Voice | None:
        """A user's voice or one of the section's."""
        return self.voices.get(voice_id) or self.fixed_voices.get(voice_id)

    def refresh_cancellations(self) -> None:
        """Recompute the runtime flags: cancelled and beyond the voice limit."""
        for index, voice_id in enumerate(sorted(self.voices)):
            self.voices[voice_id].locked = index >= edition.MAX_VOICES
        reed_kb = {k.object_id for k in self.keyboards if k.reed_off}
        mixture_kb = {k.object_id for k in self.keyboards if k.mixture_off}
        cancelled: set[int] = set()
        for keyboard in self.keyboards:
            for voice_id in keyboard.voice_ids or []:
                voice = self.voices.get(voice_id)
                if voice is None:
                    continue
                group_on = (
                    (self.general_anches_on and keyboard.anches_on)
                    if voice.anches
                    else (self.general_fonds_on and keyboard.fonds_on)
                )
                if not group_on:
                    cancelled.add(voice_id)
                elif voice.voice_type is VoiceType.REED and (
                    self.general_reed_off or keyboard.object_id in reed_kb
                ):
                    cancelled.add(voice_id)
                elif voice.voice_type is VoiceType.MIXTURE and (
                    self.general_mixture_off or keyboard.object_id in mixture_kb
                ):
                    cancelled.add(voice_id)
        for voice_id, voice in self.voices.items():
            voice.cancelled = voice_id in cancelled
        keyboards = {k.object_id: k for k in self.keyboards}
        pyramid = set()
        if self.general_coupler_on:
            from organizer.models.manual_order import pyramid_keys
            pyramid = pyramid_keys(self.keyboards)
        for coupler in self.couplers:
            coupler.general_coupled = coupler.key in pyramid
            kind = coupler.switch_kind
            played = keyboards.get(coupler.destination_id)
            coupler.cancelled = kind is not None and not (
                getattr(self, f"general_{kind}_on")
                and (played is None or getattr(played, f"{kind}_on"))
            )

    def to_dict(self) -> dict[str, Any]:
        result = {
            "midi_assignments": {
                control_id: assignment.to_dict()
                for control_id, assignment in self.midi_assignments.items()
            },
            "keyboards": [
                {
                    "id": item.object_id,
                    "name": item.name,
                    "type": item.keyboard_type,
                    "device_id": item.device_id,
                    "channel": item.channel,
                    "coupler_slot": item.coupler_slot,
                    "reed_off": item.reed_off,
                    "mixture_off": item.mixture_off,
                    "voice_ids": (
                        None
                        if item.voice_ids is None
                        else item.voice_ids
                    ),
                    **({"swell_id": item.swell_id} if item.swell_id else {}),
                    **({"manual_rank": item.manual_rank}
                       if item.manual_rank else {}),
                    **{key: getattr(item, key) for key in
                       ("key_low", "key_high")
                       if getattr(item, key) is not None},
                    **{key: True for key in
                       ("short_octave", "no_cis", "inverted")
                       if getattr(item, key)},
                    **({"split_enabled": True} if item.split_enabled else {}),
                    **({"split_key": item.split_key}
                       if item.split_key is not None else {}),
                    **({"voice_ranges": {
                        str(voice_id): value for voice_id, value
                        in sorted(item.voice_ranges.items())}}
                       if item.voice_ranges else {}),
                    **({"registrations": {
                        str(number): list(ids)
                        for number, ids in sorted(item.registrations.items())}}
                       if item.registrations else {}),
                    **({"inputs": [input_to_dict(i) for i in item.inputs]}
                       if item.inputs else {}),
                    **{key: getattr(item, key) for key, _values in _POSITION_VALUES
                       if getattr(item, key)},
                }
                for item in self.keyboards
            ],
            "voices": [
                {
                    "id": voice.voice_id,
                    "name": voice.name,
                    "type": voice.voice_type.value,
                    "footage": voice.footage,
                    "anches": voice.anches,
                    **({"synth": dict(voice.synth)} if voice.synth else {}),
                    **({"width": voice.width} if voice.width else {}),
                    "enabled": voice.enabled,
                    "crescendo_enabled": voice.crescendo_enabled,
                    "legacy_midi_message": voice.legacy_midi_message,
                    **({"sample": voice.sample.to_dict()} if voice.sample else {}),
                    **({"fit": voice.fit.to_dict()} if voice.fit else {}),
                    **({"noise_role": voice.noise_role} if voice.noise_role else {}),
                    **({"synthesized": True} if voice.synthesized else {}),
                    **({"ranks": [list(r) for r in voice.ranks]} if voice.ranks else {}),
                    **({} if voice.repeats is None else {"repeats": voice.repeats}),
                }
                for voice in self.voices.values()
            ],
            "combinations": _controller_to_dict(
                self.combinations, combination=True
            ),
            "crescendo": _controller_to_dict(self.crescendo),
            "swells": [_controller_to_dict(item) for item in self.swells],
            "general_swells": [
                {
                    **_controller_to_dict(item),
                    "swell_ids": item.swell_ids,
                }
                for item in self.general_swells
            ],
            "couplers": [
                {
                    "source_id": item.source_id,
                    "destination_id": item.destination_id,
                    "octave_shift": item.octave_shift,
                    **({"mode": item.mode} if item.mode != "all" else {}),
                    "enabled": item.enabled,
                    "crescendo_enabled": item.crescendo_enabled,
                }
                for item in self.couplers
            ],
            "crescendo_stages": [
                {
                    "id": stage.stage_id,
                    "voice_actions": [
                        {"voice_id": voice_id, "state": state}
                        for voice_id, state in stage.voice_actions.items()
                    ],
                    "coupler_actions": [
                        {
                            **_coupler_key_record(key),
                            "state": state,
                        }
                        for key, state in stage.coupler_actions.items()
                    ],
                    **_tremolo_records("tremolo_actions", stage.tremolo_actions),
                    **_aux_records("aux_actions", stage.aux_actions),
                }
                for stage in self.crescendo_stages
            ],
            "combination_presets": [
                {
                    "number": number,
                    "voice_states": [
                        {"voice_id": voice_id, "state": state}
                        for voice_id, state in preset.voice_states.items()
                    ],
                    "coupler_states": [
                        {
                            **_coupler_key_record(key),
                            "state": state,
                        }
                        for key, state in preset.coupler_states.items()
                    ],
                    **_tremolo_records("tremolo_states", preset.tremolo_states),
                    **_aux_records("aux_states", preset.aux_states),
                    **_divisional_records(preset.divisionals),
                }
                for number, preset in sorted(self.combination_presets.items())
            ],
            "selected_combination": self.selected_combination,
            "generals": [
                {
                    "id": general.general_id,
                    "name": general.name,
                    "voice_states": [
                        {"voice_id": voice_id, "state": state}
                        for voice_id, state in general.voice_states.items()
                    ],
                    "coupler_states": [
                        {
                            **_coupler_key_record(key),
                            "state": state,
                        }
                        for key, state in general.coupler_states.items()
                    ],
                    **_tremolo_records("tremolo_states", general.tremolo_states),
                    **_aux_records("aux_states", general.aux_states),
                }
                for general in self.generals
            ],
            "tremolos": [
                {
                    "keyboard_id": keyboard.object_id,
                    "enabled": tremolo.enabled,
                    "crescendo_enabled": tremolo.crescendo_enabled,
                    **(
                        {"rate_hz": tremolo.rate_hz}
                        if tremolo.rate_hz is not None
                        else {}
                    ),
                    **(
                        {"depth_cents": tremolo.depth_cents}
                        if tremolo.depth_cents is not None
                        else {}
                    ),
                }
                for keyboard in self.keyboards
                if (tremolo := self.tremolos.get(keyboard.object_id)) is not None
            ],
        }
        result.update(_section_records(self))
        if self.general_reed_off:
            result["general_reed_off"] = True
        if self.general_mixture_off:
            result["general_mixture_off"] = True
        if self.console_keyboard_order:
            result["console_keyboard_order"] = list(self.console_keyboard_order)
        if self.harmonizer != HarmonizerSettings():
            result["harmonizer"] = self.harmonizer.to_dict()
        # Additive: only non-default sound options are written.
        if self.engine_mode != DEFAULT_ENGINE_MODE:
            result["engine_mode"] = self.engine_mode
        if self.tuning_a4 != DEFAULT_TUNING_A4:
            result["tuning_a4"] = self.tuning_a4
        if self.temperament != DEFAULT_TEMPERAMENT:
            result["temperament"] = self.temperament
        if self.reverb_id != DEFAULT_REVERB_ID:
            result["reverb_id"] = self.reverb_id
        if self.reverb_dry != DEFAULT_REVERB_DRY:
            result["reverb_dry"] = self.reverb_dry
        if self.reverb_room != DEFAULT_REVERB_ROOM:
            result["reverb_room"] = self.reverb_room
        if self.reverb_width != DEFAULT_REVERB_WIDTH:
            result["reverb_width"] = self.reverb_width
        if not self.floating_enabled:
            result["floating_enabled"] = False
        if self.locked:
            result["locked"] = True
        return result

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "OrganState":
        voice_registry: dict[int, Voice] = {}
        keyboards = []
        raw_keyboards = _list_of_dicts(data.get("keyboards", []), "keyboards")
        if len(raw_keyboards) > MAX_ORGAN_KEYBOARDS:
            raise ValueError(
                f"Organ configurations support at most "
                f"{MAX_ORGAN_KEYBOARDS} keyboards"
            )
        used_coupler_slots: set[int] = set()
        global_voices_data = data.get("voices")
        if global_voices_data is not None:
            for item in _list_of_dicts(global_voices_data, "voices"):
                voice_id = _integer(item, "id", minimum=0, maximum=255)
                if voice_id in voice_registry:
                    raise ValueError(f"Duplicate voice ID: {voice_id}")
                voice_registry[voice_id] = Voice(
                    voice_id=voice_id,
                    name=_required_string(item, "name"),
                    voice_type=_voice_type(item.get("type")),
                    footage=_footage(item.get("footage")),
                    anches=_boolean(item, "anches", False),
                    synth=clean_overrides(item.get("synth")),
                    width=_width(item.get("width")),
                    enabled=_boolean(item, "enabled", False),
                    crescendo_enabled=_boolean(
                        item, "crescendo_enabled", False
                    ),
                    legacy_midi_message=_preserve_legacy_midi_message(
                        item.get("legacy_midi_message")
                    ),
                    sample=read_sample_ref(item.get("sample")),
                    fit=read_voice_fit(item.get("fit")),
                    noise_role=read_noise_role(item.get("noise_role")),
                    synthesized=item.get("synthesized") is True,
                    ranks=read_ranks(item.get("ranks")),
                    repeats=(item["repeats"] if isinstance(item.get("repeats"), bool)
                             else None),
                )

        used_legacy_ids: set[str] = set()
        legacy_migrated = False
        for item in raw_keyboards:
            if "voice_ids" in item:
                voice_ids_data = item.get("voice_ids")
                voice_ids = (
                    None
                    if voice_ids_data is None
                    else _voice_id_list(voice_ids_data)
                )
            elif "voices" in item:
                legacy_migrated = True
                legacy_voices = item.get("voices")
                voice_ids = None if legacy_voices is None else []
                if legacy_voices is not None:
                    for legacy_voice in _list_of_dicts(legacy_voices, "voices"):
                        legacy_id = _required_string(legacy_voice, "id")
                        if legacy_id in used_legacy_ids:
                            # LOG: logger.warning(
                            # LOG:     "Duplicate legacy voice identifier %r; migrating "
                            # LOG:     "each section entry as a distinct voice",
                            # LOG:     legacy_id,
                            # LOG: )
                            pass  # LOG: placeholder
                        used_legacy_ids.add(legacy_id)
                        voice_id = _lowest_available_voice_id(voice_registry)
                        if voice_id is None:
                            raise ValueError(
                                "Legacy configuration contains more than 256 voices"
                            )
                        raw_message = legacy_voice.get("midi_message")
                        message = _preserve_legacy_midi_message(raw_message)
                        voice_registry[voice_id] = Voice(
                            voice_id=voice_id,
                            name=_required_string(legacy_voice, "name"),
                            enabled=_boolean(legacy_voice, "enabled", False),
                            legacy_midi_message=message,
                        )
                        voice_ids.append(voice_id)
            else:
                voice_ids = None
            if "coupler_slot" in item:
                coupler_slot = _integer(
                    item,
                    "coupler_slot",
                    minimum=0,
                    maximum=MAX_ORGAN_KEYBOARDS - 1,
                )
            else:
                coupler_slot = next(
                    slot
                    for slot in range(MAX_ORGAN_KEYBOARDS)
                    if slot not in used_coupler_slots
                )
            if coupler_slot in used_coupler_slots:
                raise ValueError(f"Duplicate coupler keyboard slot: {coupler_slot}")
            used_coupler_slots.add(coupler_slot)
            keyboards.append(
                OrganKeyboard(
                    object_id=_required_string(item, "id"),
                    name=_required_string(item, "name"),
                    keyboard_type=_required_string(item, "type"),
                    device_id=_device_string(item, "device_id"),
                    inputs=read_inputs(
                        item.get("inputs"), _device_string(item, "device_id")),
                    channel=_integer(item, "channel", minimum=1, maximum=16),
                    voice_ids=voice_ids,
                    coupler_slot=coupler_slot,
                    reed_off=_boolean(item, "reed_off", False),
                    mixture_off=_boolean(item, "mixture_off", False),
                    swell_id=(
                        item["swell_id"]
                        if isinstance(item.get("swell_id"), str)
                        and item["swell_id"]
                        else None
                    ),
                    registrations=_read_registrations(item.get("registrations")),
                    manual_rank=(
                        item["manual_rank"]
                        if _in_range(item.get("manual_rank"), 1,
                                     MAX_ORGAN_KEYBOARDS)
                        else None
                    ),
                    **(options := _read_key_options(item)),
                    **_read_split(item, options, voice_ids),
                    **{key: item[key] for key, values in _POSITION_VALUES
                       if isinstance(item.get(key), str) and item[key] in values},
                )
            )

        for keyboard in keyboards:
            if keyboard.voice_ids is not None:
                for voice_id in keyboard.voice_ids:
                    if voice_id not in voice_registry:
                        raise ValueError(
                            f"Keyboard references unknown voice ID: {voice_id}"
                        )
        if legacy_migrated:
            # LOG: logger.info(
            # LOG:     "Migrated legacy per-keyboard voices to the global voice registry; "
            # LOG:     "legacy MIDI bytes are retained as metadata and are no longer used."
            # LOG: )
            pass  # LOG: placeholder

        combinations = _read_controller(
            data.get("combinations"), combination=True
        )
        crescendo = _read_controller(data.get("crescendo"), allow_unassigned=True)
        swells = [
            _read_controller(item, allow_unassigned=True)
            for item in _list_of_dicts(data.get("swells", []), "swells")
        ]
        swell_ids = {item.object_id for item in swells if item is not None}
        claimed: set[str] = set()
        for keyboard in keyboards:
            # A swell belongs to one keyboard: the first claim wins.
            if keyboard.swell_id not in swell_ids or keyboard.swell_id in claimed:
                keyboard.swell_id = None
            else:
                claimed.add(keyboard.swell_id)
        general_swells = []
        for item in _list_of_dicts(data.get("general_swells", []), "general_swells"):
            general = _read_controller(item)
            if general is None:
                raise ValueError("Invalid General Swell object")
            general_swells.append(
                GeneralSwellObject(
                    object_id=general.object_id,
                    name=general.name,
                    device_id=general.device_id,
                    cc=general.cc,
                    value=general.value,
                    active=general.active,
                    inverted=general.inverted,
                    host_confirms=general.host_confirms,
                    cc_min=general.cc_min,
                    cc_max=general.cc_max,
                    swell_ids=_string_list(item.get("swell_ids", []), "swell_ids"),
                )
            )

        keyboard_slots = {
            keyboard.object_id: keyboard.coupler_slot for keyboard in keyboards
        }
        couplers = []
        for item in _list_of_dicts(data.get("couplers", []), "couplers"):
            source_id = _required_string(item, "source_id")
            destination_id = _required_string(item, "destination_id")
            if (
                source_id not in keyboard_slots
                or destination_id not in keyboard_slots
            ):
                raise ValueError("Coupler references an unknown keyboard")
            couplers.append(
                Coupler(
                    source_id=source_id,
                    destination_id=destination_id,
                    octave_shift=_integer(
                        item, "octave_shift", minimum=-127, maximum=127
                    ),
                    mode=_read_coupler_mode(item),
                    enabled=_boolean(item, "enabled", False),
                    crescendo_enabled=_boolean(
                        item, "crescendo_enabled", False
                    ),
                    source_slot=keyboard_slots[source_id],
                    destination_slot=keyboard_slots[destination_id],
                )
            )
        _add_edge_couplers(keyboards, couplers)
        crescendo_stages = _read_crescendo_stages(
            data.get("crescendo_stages", [])
        )
        combination_presets = _read_combination_presets(
            data.get("combination_presets", [])
        )
        selected_combination = _integer(
            {
                "selected_combination": data.get(
                    "selected_combination", 0
                )
            },
            "selected_combination",
            minimum=0,
            maximum=MAX_COMBINATIONS - 1,
        )
        coupler_keys = {coupler.key for coupler in couplers}
        generals = _read_generals(
            data.get("generals", []),
            set(voice_registry),
            coupler_keys,
            {keyboard.object_id for keyboard in keyboards},
            keys_for(keyboards),
        )
        midi_assignments = _read_midi_assignments(
            data.get("midi_assignments", {})
        )
        state = cls(
            keyboards=keyboards,
            voices=voice_registry,
            combinations=combinations,
            crescendo=crescendo,
            swells=[item for item in swells if item is not None],
            general_swells=general_swells,
            couplers=couplers,
            crescendo_stages=crescendo_stages,
            combination_presets=combination_presets,
            selected_combination=selected_combination,
            generals=generals,
            midi_assignments=midi_assignments,
            console_keyboard_order=_string_list(
                data.get("console_keyboard_order", []), "console_keyboard_order"
            ),
            harmonizer=read_harmonizer(data.get("harmonizer")),
            general_reed_off=_boolean(data, "general_reed_off", False),
            general_mixture_off=_boolean(data, "general_mixture_off", False),
            tremolos=_read_tremolos(
                data.get("tremolos", []), {item.object_id for item in keyboards}
            ),
            engine_mode=read_engine_mode(data.get("engine_mode")),
            tuning_a4=read_tuning_a4(data.get("tuning_a4")),
            temperament=read_temperament(data.get("temperament")),
            reverb_id=read_reverb_id(data.get("reverb_id")),
            reverb_dry=read_level(data.get("reverb_dry"), DEFAULT_REVERB_DRY),
            reverb_room=read_level(data.get("reverb_room"), DEFAULT_REVERB_ROOM),
            reverb_width=read_width(data.get("reverb_width")),
            floating_enabled=data.get("floating_enabled") is not False,
            locked=data.get("locked") is True,
        )
        state.ensure_crescendo()
        state.ensure_tremolos()
        _read_section(state, data)
        state.refresh_cancellations()
        return state



def _add_edge_couplers(
    keyboards: list[OrganKeyboard], couplers: list[Coupler]
) -> None:
    """Profiles saved before bass and melody couplers get them, all off."""
    present = {coupler.key for coupler in couplers}
    for destination in keyboards:
        for source in keyboards:
            for mode in EDGE_COUPLER_MODES:
                key = (source.object_id, destination.object_id, 0, mode)
                if key not in present:
                    couplers.append(Coupler(
                        source.object_id, destination.object_id, 0,
                        source_slot=source.coupler_slot,
                        destination_slot=destination.coupler_slot,
                        mode=mode,
                    ))


def coupler_midi_note(
    source_slot: int, destination_slot: int, octave_shift: int
) -> int:
    try:
        shift_offset = _COUPLER_SHIFT_NOTE_OFFSETS[octave_shift]
    except KeyError as exc:
        raise ValueError("Unsupported coupler octave shift") from exc
    return (
        destination_slot * COUPLER_NOTES_PER_DESTINATION
        + source_slot * len(_COUPLER_SHIFT_NOTE_OFFSETS)
        + shift_offset
    )


def midi_control_id(kind: str, *parts: object) -> str:
    if not kind or ":" in kind:
        raise ValueError("MIDI control type must be a non-empty identifier")
    return f"{kind}:{json.dumps(parts, separators=(',', ':'), ensure_ascii=True)}"


def default_host_confirms(control_id: str) -> bool:
    """Default for "receive host confirmation": off for every control."""
    return False


COMBINATION_SET_CONTROL_ID = midi_control_id("combination", "set")

_COMBINATION_TRUNCATIONS = (
    (10, "___0"),
    (100, "__0x"),
    (1000, "_0xx"),
    (0, "0xxx"),
)


REGISTRATION_NUMBERS = (1, 2, 3, 4, 5)
REGISTRATION_CLEAR = 6  # the X button; 0 is the hand


def registration_controls(state: "OrganState") -> dict[str, str]:
    """{control_id: display name} of the 0..5 and X buttons of every keyboard."""
    labels = ("Hand", *(f"Registration {n}" for n in REGISTRATION_NUMBERS), "Clear")
    return {
        midi_control_id("registration", keyboard.object_id, index):
            f"{keyboard.name}: {label}"
        for keyboard in state.keyboards
        for index, label in enumerate(labels)
    }


def _read_registrations(value: Any) -> dict[int, list[int]]:
    """Invalid entries are dropped: the ticks are optional."""
    if not isinstance(value, dict):
        return {}
    result = {}
    for number in REGISTRATION_NUMBERS:
        ids = value.get(str(number))
        if isinstance(ids, list):
            kept = [i for i in ids if _in_range(i, 0, 255)]
            if kept:
                result[number] = kept
    return result


def divisional_controls(state: "OrganState") -> dict[str, str]:
    """{control_id: display name} of every divisional piston."""
    return {
        midi_control_id("divisional", keyboard.object_id, index):
            f"{keyboard.name}: Divisional {index + 1}"
        for keyboard in state.keyboards
        for index in range(DIVISIONALS_PER_KEYBOARD)
    }


def is_button_control(control_id: str) -> bool:
    """A one-shot button: a Combinations panel control, a divisional or
    Random Voices."""
    return (control_id.startswith(("divisional:", "registration:", "harmonizer:"))
            or control_id == random_control_id()
            or control_id in combination_controls())


def random_control_id() -> str:
    """The Random Voices piston."""
    return midi_control_id("random")


def combination_controls() -> dict[str, str]:
    """Ordered {control_id: display name} of every Combinations panel control."""
    controls: dict[str, str] = {}
    for part, label in (
        ("cancel", "Cancel"),
        ("reset", "Reset"),
        ("trigger", "Trigger"),
        ("previous", "-"),
        ("next", "+"),
    ):
        controls[midi_control_id("combination", part)] = (
            f"Combinations: {label}"
        )
    for step in (10, 100, 1000, -10, -100, -1000):
        controls[midi_control_id("combination", "step", step)] = (
            f"Combinations: {step:+d}"
        )
    for divisor, label in _COMBINATION_TRUNCATIONS:
        controls[midi_control_id("combination", "truncate", divisor)] = (
            f"Combinations: {label}"
        )
    for digit in range(10):
        controls[midi_control_id("combination", "digit", digit)] = (
            f"Combinations: {digit}"
        )
    for digit in range(10):
        controls[midi_control_id("combination", "trigger-digit", digit)] = (
            f"Combinations: T{digit}"
        )
    controls[COMBINATION_SET_CONTROL_ID] = "Combinations: Set"
    return controls


# Imported at module end on purpose: serialization imports the dataclasses
# above, so a top-level import here would be circular (see serialization.py).
from organizer.models.serialization import (  # noqa: E402
    _aux_records,
    _boolean,
    _footage,
    _read_section,
    _section_records,
    _voice_type,
    _controller_to_dict,
    _integer,
    _list_of_dicts,
    _lowest_available_voice_id,
    _preserve_legacy_midi_message,
    _read_combination_presets,
    _divisional_records,
    _coupler_key_record,
    _read_coupler_key,
    _read_coupler_mode,
    _read_controller,
    _device_string,
    _read_crescendo_stages,
    _read_generals,
    _read_midi_assignments,
    _read_tremolos,
    _required_string,
    _tremolo_records,
    _string_list,
    _voice_id_list,
)
