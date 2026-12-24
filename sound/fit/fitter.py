"""Compare a library voice's recordings with the synth model and derive the fit."""
from __future__ import annotations

from collections.abc import Callable
from fractions import Fraction
from pathlib import Path

import numpy as np

from sound.core import parse_footage
from sound.fit.protocol import FitRequest, FitResult
from sound.fit.recording import HARMONICS, Note, attack_time, measure, read_notes
from sound.fit.render import render_note
from sound.native_mixer import DEFAULT_GAIN
from sound.synth.fit_data import FIT_KNOTS, MAX_CORRECTION_DB
from sound.synth.params import PARAM_SPECS, choruses_for
from sound.synth.pipe import SynthPipe, harmonic_amplitudes, harmonic_weight
from sound.tuning import EQUAL_440
from voicelib.library import Library
from voicelib.voicefile import VoiceFormatError

SAMPLE_RATE = 48000
KNOT_REACH = 6            # semitones: a recording speaks for the knots this close
TONE_OVER_FLOOR = 2.0     # a harmonic is heard when it is this far above the noise floor
NOTE_OVER_FLOOR = 5.0     # a note holds a tone when one harmonic stands this far above it
_MODEL_VOICE = 1          # jitter is off, so any id gives the same amplitudes
_NOISE_AT = 0.5           # the slider value the synth's noise is measured at
_STEADY_S = 0.5           # the synth's steady part starts here
_TINY = 1e-9


def _model(voice_type: str, footage: Fraction | None, choruses: int, key: int):
    """``(amplitudes of harmonics 1..32 in table units, fundamental)``; NaN where the synth
    has none. A mixture is read on the harmonics of the key, as its correction is applied."""
    pipe = SynthPipe(_MODEL_VOICE, voice_type, footage, key, EQUAL_440, SAMPLE_RATE, choruses)
    power = np.zeros(HARMONICS)
    for rank, frequency, gain in pipe.ranks:
        if harmonic_weight(1, frequency, SAMPLE_RATE) <= 0.0:
            continue
        amps = harmonic_amplitudes(_MODEL_VOICE, voice_type, key, frequency, rank, gain,
                                   SAMPLE_RATE, jitter=False)
        for n, amp in enumerate(amps, start=1):
            at = rank * n if rank else n
            if abs(at - round(at)) > 0.01 or round(at) > HARMONICS:
                continue
            if harmonic_weight(n, frequency, SAMPLE_RATE) < 1.0:
                continue  # fading out below Nyquist: nothing to compare
            power[int(round(at)) - 1] += amp ** 2
    amps = np.sqrt(power)
    amps[amps <= 0.0] = np.nan
    fundamental = pipe.ranks[0][1] if voice_type != "mixture" else EQUAL_440.key_frequency(key)
    return amps, fundamental


def _compare(note: Note, model: np.ndarray):
    """``(ratio in dB per harmonic, level difference in dB)``, or ``None`` without a tone."""
    a = note.harmonics / DEFAULT_GAIN  # the sampler plays files at 1.0, synth tables at DEFAULT_GAIN
    floor = np.maximum(note.floor / DEFAULT_GAIN, _TINY)
    if not np.isfinite(a).any():
        return None
    # Peaks and floor from one spectrum: noise alone does not reach this.
    if not np.any(note.peaks / DEFAULT_GAIN > NOTE_OVER_FLOOR * floor):
        return None
    # What the recording lacks is lowered to its floor, never raised to it.
    target = np.where(a > TONE_OVER_FLOOR * floor, a, np.minimum(floor, model))
    target[~np.isfinite(a) | ~np.isfinite(model)] = np.nan
    both = np.isfinite(target)
    if not both.any():
        return None
    ratio = 20.0 * np.log10(target / model)
    level = 10.0 * np.log10(np.sum(target[both] ** 2) / np.sum(model[both] ** 2))
    return ratio, float(level)


def _median(rows: np.ndarray) -> np.ndarray:
    """Column medians ignoring NaN; NaN for a column that has nothing else."""
    out = np.full(rows.shape[1], np.nan)
    some = np.isfinite(rows).any(axis=0)
    out[some] = np.nanmedian(rows[:, some], axis=0)
    return out


def _combine(compared: dict[int, tuple[np.ndarray, float]]):
    """``(correction, volume_db, measured, filled, limited)`` from per-key comparisons."""
    keys = {key: min(max(key, FIT_KNOTS[0]), FIT_KNOTS[-1]) for key in compared}
    rows, levels = {}, {}
    for i, knot in enumerate(FIT_KNOTS):
        near = [key for key, at in keys.items() if abs(at - knot) <= KNOT_REACH]
        if near:
            rows[i] = _median(np.array([compared[key][0] for key in near]))
            levels[i] = float(np.median([compared[key][1] for key in near]))
    spec = PARAM_SPECS["volume_db"]
    volume = float(np.clip(np.median(list(levels.values())), spec.minimum, spec.maximum))
    limited = 0
    table = np.full((len(FIT_KNOTS), HARMONICS), np.nan)
    for i, row in rows.items():
        shifted = row - volume
        limited += int(np.sum(np.abs(shifted[np.isfinite(shifted)]) > MAX_CORRECTION_DB))
        table[i] = np.clip(shifted, -MAX_CORRECTION_DB, MAX_CORRECTION_DB)
    nearest = [sorted(rows, key=lambda j: (abs(j - i), j)) for i in range(len(FIT_KNOTS))]
    for i in range(len(FIT_KNOTS)):
        if i not in rows:
            table[i] = table[nearest[i][0]]
    filled_table = table.copy()
    for i in range(len(FIT_KNOTS)):
        for h in np.nonzero(~np.isfinite(table[i]))[0]:
            found = next((table[j, h] for j in sorted(range(len(FIT_KNOTS)), key=lambda j: abs(j - i))
                          if np.isfinite(table[j, h])), 0.0)
            filled_table[i, h] = found
    correction = tuple(tuple(round(float(v), 2) for v in row) for row in filled_table)
    measured = tuple(FIT_KNOTS[i] for i in sorted(rows))
    filled = tuple(k for k in FIT_KNOTS if k not in measured)
    return correction, round(volume, 2), measured, filled, limited


def _noise_to_harmonics(ratio: float) -> float:
    return ratio / max(1.0 - ratio, _TINY)


def _noise_and_attack(request: FitRequest, choruses: int, notes: dict[int, Note],
                      measured: tuple[int, ...], step: Callable[[], None]):
    """The Noise and Attack slider values: the recorded note of each register against
    renders of the synth."""
    noises, attacks = [], []
    for knot in measured:
        note = notes[min(notes, key=lambda key: (abs(key - knot), key))]
        _amps, f0 = _model(request.voice_type, parse_footage(request.footage), choruses, note.key)
        renders = [render_note(request.voice_type, request.footage, choruses, note.key, level,
                               SAMPLE_RATE) for level in (0.0, _NOISE_AT)]
        steady = int(_STEADY_S * SAMPLE_RATE)
        low, high = (_noise_to_harmonics(measure(r[steady:], SAMPLE_RATE, f0, request.voice_type)[2])
                     for r in renders)
        # A mixture's ranks fall between the key's harmonics and would read as noise.
        if high > low and request.voice_type != "mixture":
            mul = np.sqrt(max(0.0, _noise_to_harmonics(note.noise_ratio) - low) / (high - low))
            noises.append(float(np.clip(np.sqrt(mul) / 2.0, 0.0, 1.0)))
        model_attack = attack_time(renders[1], SAMPLE_RATE, f0,
                                   float(np.sqrt(np.mean(renders[1][steady:] ** 2))))
        if note.attack_s is not None and model_attack:
            spec = PARAM_SPECS["attack"]
            attacks.append(float(np.clip(note.attack_s / model_attack, spec.minimum, spec.maximum)))
        step()
    unmeasured = (request.noise if request.voice_type == "mixture"
                  else PARAM_SPECS["noise"].default)
    noise = float(np.median(noises)) if noises else unmeasured
    attack = float(np.median(attacks)) if attacks else PARAM_SPECS["attack"].default
    return round(noise, 3), round(attack, 3)


def fit(request: FitRequest,
        progress: Callable[[int, int], None] = lambda done, total: None) -> FitResult:
    """The fit of a synth voice to a library voice; ``ValueError`` carries a user message."""
    knots = len(FIT_KNOTS)
    keys_done = [0, 0]

    def reading(done: int, total: int) -> None:
        keys_done[:] = done, total
        progress(done, total + knots)

    try:
        library = Library(Path(request.library_root))
        read, skipped = read_notes(library, request.rel_path, request.voice_type, reading)
    except (VoiceFormatError, OSError, ValueError) as error:
        raise ValueError(f"The library voice cannot be read: {error}") from error
    if not read:
        raise ValueError("The library voice has no usable recording.")
    footage = parse_footage(request.footage)
    choruses = choruses_for(footage, {"choruses": request.choruses})
    notes, compared = {}, {}
    for note in read:
        model, _f0 = _model(request.voice_type, footage, choruses, note.key)
        found = _compare(note, model)
        if found is None:
            skipped.append(f"key {note.key}: no tone above the noise")
        else:
            notes[note.key], compared[note.key] = note, found
    if not compared:
        raise ValueError("The recordings contain no tone to fit to.")
    correction, volume, measured, filled, limited = _combine(compared)
    total = keys_done[1] + knots
    done = [keys_done[1]]

    def step() -> None:
        done[0] += 1
        progress(done[0], total)

    noise, attack = _noise_and_attack(request, choruses, notes, measured, step)
    progress(total, total)
    return FitResult(correction, volume, noise, attack, measured, filled, limited, tuple(skipped))
