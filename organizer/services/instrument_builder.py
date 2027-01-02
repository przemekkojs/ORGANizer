"""Plans for new profiles, and the plan of an import (Qt-free)."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

import edition
from organizer.models import (
    MAX_ORGAN_KEYBOARDS,
    TREMOLO_RATE_RANGE,
    KeyboardInput,
)
from organizer.models.engine_options import MAX_TUNING_A4, MIN_TUNING_A4

if TYPE_CHECKING:  # templates use this module in editions without a voice library
    from voicelib.worker_protocol import PreviewSummary, ReportSummary

PEDAL_NAME = re.compile(r"ped|p[ée]dal|peda[lł]|pedale", re.IGNORECASE)
_PEDAL_MAX_KEYS = 32
_PEDAL_FIRST_NOTE = 36


@dataclass(frozen=True)
class PlannedVoice:
    name: str
    voice_type: str
    footage: str | None
    anches: bool
    library_voice_id: str = ""  # empty: a synthesizer voice
    rel_path: str = ""
    noise_role: str | None = None
    key_range: str = "all"  # "bass" / "discant" on a split keyboard


@dataclass(frozen=True)
class PlannedKeyboard:
    source_keyboard_id: int
    name: str
    keyboard_type: str
    voices: tuple[PlannedVoice, ...]
    swell_name: str | None
    tremolo_rate_hz: float | None
    keyboard_input: KeyboardInput | None = None
    manual_rank: int | None = None
    position: tuple[tuple[str, str], ...] = ()  # (axis, value)
    key_low: int | None = None
    key_high: int | None = None
    short_octave: bool = False
    no_cis: bool = False
    split_key: int | None = None  # the keyboard is split there
    swell_depth_db: float | None = None


@dataclass(frozen=True)
class InstrumentPlan:
    keyboards: tuple[PlannedKeyboard, ...]
    tuning_a4: float
    temperament: str
    notes: tuple[str, ...]
    engine_mode: str = "sampler"
    locked: bool = False
    reverb: tuple[str, int, int] | None = None  # id, dry, room
    floating_enabled: bool = True
    auto_width: bool = False


def _is_pedal(keyboard) -> bool:
    if PEDAL_NAME.search(keyboard.name):
        return True
    notes = keyboard.notes
    return bool(notes) and len(notes) <= _PEDAL_MAX_KEYS and min(notes) == _PEDAL_FIRST_NOTE


def _tuning(summary: PreviewSummary) -> float:
    tuning = summary.tuning
    if (tuning.source != "unknown" and math.isfinite(tuning.a4_hz)
            and MIN_TUNING_A4 <= tuning.a4_hz <= MAX_TUNING_A4):
        return round(tuning.a4_hz, 1)
    return 440.0


def build_instrument_plan(summary: PreviewSummary, report: ReportSummary) -> InstrumentPlan:
    imported = {voice.stop_id: voice for voice in report.voices}
    by_keyboard: dict[int, list[PlannedVoice]] = {}
    library_only = 0
    for row in summary.voices:
        voice = imported.get(row.stop_id)
        if voice is None:
            continue
        if row.keyboard_id is None:
            library_only += 1
            continue
        by_keyboard.setdefault(row.keyboard_id, []).append(PlannedVoice(
            voice.name, voice.voice_type, voice.footage, voice.anches,
            voice.library_voice_id, voice.rel_path, row.noise_role))
    notes: list[str] = []
    if library_only:
        notes.append(f"{library_only} voices are in the library only: "
                     "no keyboard plays their division.")

    present = [k for k in summary.keyboards if by_keyboard.get(k.keyboard_id)]
    pedal = (next((k for k in present if PEDAL_NAME.search(k.name)), None)
             or next((k for k in present if _is_pedal(k)), None))
    ordered = ([pedal] if pedal is not None else []) + [k for k in present if k is not pedal]
    voice_count = sum(len(by_keyboard[k.keyboard_id]) for k in ordered)
    if len(ordered) > MAX_ORGAN_KEYBOARDS or voice_count > edition.MAX_VOICES:
        raise ValueError(
            f"{voice_count} voices on {len(ordered)} keyboards; a profile holds at most "
            f"{edition.MAX_VOICES} voices on {MAX_ORGAN_KEYBOARDS} keyboards.")

    enclosures = dict(summary.enclosures)
    keyboard_enclosure = dict(summary.keyboard_enclosure)
    claimed: dict[int, str] = {}  # enclosure id -> keyboard name that has the swell
    keyboards = []
    for keyboard in ordered:
        swell_name = None
        enclosure = keyboard_enclosure.get(keyboard.keyboard_id)
        if enclosure is not None:
            if enclosure in claimed:
                notes.append(f"Swell '{enclosures.get(enclosure, enclosure)}' is shared by "
                             f"{claimed[enclosure]} and {keyboard.name}; it belongs to "
                             f"{claimed[enclosure]}.")
            else:
                claimed[enclosure] = keyboard.name
                swell_name = enclosures.get(enclosure) or f"{keyboard.name} swell"
        rate = next((t.frequency_hz for t in summary.tremulants
                     if keyboard.keyboard_id in t.keyboard_ids
                     and t.frequency_hz is not None and math.isfinite(t.frequency_hz)),
                    None)
        if rate is not None:
            rate = min(TREMOLO_RATE_RANGE[1], max(TREMOLO_RATE_RANGE[0], float(rate)))
        keyboards.append(PlannedKeyboard(
            keyboard.keyboard_id, keyboard.name,
            "Pedal" if keyboard is pedal else "Manual",
            tuple(by_keyboard[keyboard.keyboard_id]), swell_name, rate))
    return InstrumentPlan(tuple(keyboards), _tuning(summary), "original", tuple(notes))
