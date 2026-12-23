"""Measure the recorded pipes of a library voice, at the level the sampler plays them."""
from __future__ import annotations

import dataclasses
import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from sound.fit.spectrum import PEAK_CENTS, avg_spectrum, between_harmonics
from sound.sample_pitch import SAMPLER_GAIN_DB
from sound.samples import SampleSpec, plan_voice
from sound.synth.voicing import voicing_for
from voicelib.library import Library
from voicelib.voicefile import KeyLayers
from voicelib.wav import UnsupportedAudio, WavInfo, read_frames, read_wav_info

HARMONICS = 32
STEADY_MAX_S = 1.5
NO_LOOP_SKIP_S = 0.5     # without a loop the steady part starts this long after the attack
MIN_PERIODS = 8
ATTACK_MAX_S = 3.0
ATTACK_WINDOW_S = 0.005  # at least; one period when that is longer
ATTACK_LEVEL = 0.9       # of the steady RMS
NOISE_BAND = 1.5         # noise is compared within this factor of the synth's noise filter


@dataclass(frozen=True)
class Note:
    key: int
    harmonics: np.ndarray  # 32 amplitudes as the sampler plays them; NaN = above Nyquist
    floor: np.ndarray      # 32 noise-floor amplitudes, same scale
    noise_ratio: float     # power between the harmonics, in the synth's noise band / all power
    attack_s: float | None
    peaks: np.ndarray      # 32 amplitudes from the floor's own spectrum, same scale


def attack_time(x: np.ndarray, rate: int, f0: float, steady_rms: float) -> float | None:
    """Seconds from the start of ``x`` to the first window at 0.9 of the steady RMS."""
    size = max(int(round(rate / f0)), int(ATTACK_WINDOW_S * rate))
    count = len(x) // size
    if not count or steady_rms <= 0:
        return None
    rms = np.sqrt(np.mean(x[:count * size].reshape(count, size) ** 2, axis=1))
    reached = np.nonzero(rms >= ATTACK_LEVEL * steady_rms)[0]
    return float(reached[0] * size / rate) if len(reached) else None


def noise_band(voice_type: str, f0: float) -> tuple[float, float]:
    """Where the synth puts its noise (`build_pipe_data`), in Hz."""
    centre = max(200.0, f0 * voicing_for(voice_type).noise_harmonic)
    return centre / NOISE_BAND, centre * NOISE_BAND


def measure(audio: np.ndarray, rate: int, f0: float,
            voice_type: str) -> tuple[np.ndarray, np.ndarray, float, float, np.ndarray]:
    """``(harmonics, floor, noise_ratio, power, peaks)`` of a steady signal ``(frames,)`` or
    ``(frames, ch)``. Channels are combined by their power, so a silent one adds nothing.
    """
    audio = np.asarray(audio, dtype=np.float64)
    if audio.ndim == 1:
        audio = audio[:, None]
    harmonics = np.zeros(HARMONICS)
    floor = np.zeros(HARMONICS)
    peaks = np.zeros(HARMONICS)
    noise = total = 0.0
    band = noise_band(voice_type, f0)
    for channel in audio.T:
        harmonics += avg_spectrum(channel, rate, f0, HARMONICS) ** 2
        low, high, between, power = between_harmonics(channel, rate, f0, band, HARMONICS)
        floor += low ** 2
        peaks += high ** 2
        noise, total = noise + between, total + power
    harmonics = np.sqrt(harmonics / audio.shape[1])
    floor = np.sqrt(floor / audio.shape[1])
    above = np.arange(1, HARMONICS + 1) * f0 * 2.0 ** (PEAK_CENTS / 1200.0) >= rate / 2
    harmonics[above] = np.nan
    return (harmonics, floor, noise / total if total > 0 else 0.0, total / audio.shape[1],
            np.sqrt(peaks / audio.shape[1]))


def _layer(spec: SampleSpec, info: WavInfo, f0: float, gain: float, voice_type: str):
    """``(harmonics, floor, noise_ratio, attack_s, power, peaks)`` of one layer;
    ``ValueError`` if too short."""
    rate = info.sample_rate
    if spec.loop_start is not None:
        start, end = spec.loop_start, spec.loop_end
    else:
        start, end = spec.attack_start + int(NO_LOOP_SKIP_S * rate), spec.attack_end
    count = min(end - start, int(STEADY_MAX_S * rate))
    if count < math.ceil(MIN_PERIODS * rate / f0):
        raise ValueError("steady part too short")
    path = Path(spec.attack_path)
    steady = read_frames(path, info, start, count).astype(np.float64)
    harmonics, floor, ratio, power, peaks = measure(steady, rate, f0, voice_type)
    onset = read_frames(path, info, spec.attack_start,
                        min(spec.attack_end - spec.attack_start, int(ATTACK_MAX_S * rate)))
    mono = lambda a: np.sqrt(np.mean(np.asarray(a, dtype=np.float64) ** 2, axis=1))
    attack = attack_time(mono(onset), rate, f0, float(np.sqrt(np.mean(mono(steady) ** 2))))
    return harmonics * gain, floor * gain, ratio, attack, power * gain ** 2, peaks * gain


def read_notes(library: Library, rel_path: str, voice_type: str,
               progress: Callable[[int, int], None] = lambda done, total: None
               ) -> tuple[list[Note], list[str]]:
    """One `Note` per key with a usable recording, and why the others were left out.

    Layers of a key add in power, as they sound together. Generated pipes are not
    recordings and are left out.
    """
    voice = library.load_voice(rel_path)
    a4 = voice.source_tuning.a4_hz or 440.0
    headers: dict[Path, WavInfo] = {}

    def header(path: Path) -> WavInfo:
        if path not in headers:
            headers[path] = read_wav_info(path)
        return headers[path]

    notes: list[Note] = []
    skipped: list[str] = []
    for index, key in enumerate(voice.keys, start=1):
        key_hz = a4 * 2.0 ** ((key.key - 69) / 12.0)
        parts = []
        for layer in key.layers:
            if layer.generated:
                skipped.append(f"key {key.key}: generated pipe")
                continue
            single = dataclasses.replace(voice, keys=(KeyLayers(key.key, (layer,)),))
            planned = plan_voice(single, rel_path, library, 24, header=header).keys.get(key.key)
            if not planned:
                skipped.append(f"key {key.key}: audio missing or unreadable")
                continue
            spec = planned[0].spec
            if voice_type == "mixture":
                # The key's harmonics, as far off the slot as the sampler finds the recording.
                f0 = key_hz * 2.0 ** (-planned[0].retune_cents / 1200.0)
            else:
                f0 = layer.pitch_hz or layer.nominal_hz or key_hz
            gain = 10.0 ** ((layer.gain_db + SAMPLER_GAIN_DB) / 20.0)
            try:
                parts.append(_layer(spec, header(Path(spec.attack_path)), f0, gain, voice_type))
            except (OSError, UnsupportedAudio, ValueError) as error:
                skipped.append(f"key {key.key}: {error}")
        if parts:
            power = np.array([p[4] for p in parts])
            attacks = [p[3] for p in parts if p[3] is not None]
            notes.append(Note(
                key.key,
                np.sqrt(sum(p[0] ** 2 for p in parts)),  # NaN stays NaN
                np.sqrt(sum(p[1] ** 2 for p in parts)),
                float(np.average([p[2] for p in parts], weights=power)) if power.sum() else 0.0,
                min(attacks) if attacks else None,
                np.sqrt(sum(p[5] ** 2 for p in parts))))
        progress(index, len(voice.keys))
    return notes, skipped
