"""Sample specs from ``.voice`` files (numpy-free).

A ``SampleSpec`` names one range of one file plus how to play it; it is
hashable and is the bank key of the loader. Frame numbers are sample frames in
the file's own rate; ``loop = (start, end_exclusive)``.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from sound.sample_pitch import retune_cents
from voicelib.library import Library
from voicelib.pitch import SourceTuning
from voicelib.voicefile import VoiceFile
from voicelib.wav import UnsupportedAudio, WavInfo, read_wav_info

LOOP_XFADE_MAX_MS = 100.0
_PAGE = 4096

Format = tuple[int, int, int, bool, int, int]  # data_offset, channels, bits, float, block_align, frames


@dataclass(frozen=True)
class SampleSpec:
    attack_path: str
    attack_format: Format
    attack_start: int
    attack_end: int  # loop end (exclusive) when looped, else AttackData.end
    loop_start: int | None
    loop_end: int | None
    loop_xfade: int
    release_path: str | None
    release_format: Format | None
    release_start: int
    release_end: int
    release_rate_mul: float
    release_xfade_ms: float  # 0.0 = the engine's default; it clamps
    period: float | None
    storage_bits: int

    def channels(self) -> int:
        release = min(self.release_format[1], 2) if self.release_format else 0
        return max(min(self.attack_format[1], 2), release)

    def estimated_bytes(self) -> int:
        attack = max(0, self.attack_end - self.attack_start)
        release = max(0, self.release_end - self.release_start) if self.release_path else 0
        frames = 1 + attack + 3 + 1 + release + 3
        raw = frames * self.channels() * (self.storage_bits // 8) + 8
        return -(-raw // _PAGE) * _PAGE

    def to_native(self, lock: bool) -> dict:
        return {
            "attack_path": self.attack_path, "attack_format": self.attack_format,
            "attack_start": self.attack_start, "attack_end": self.attack_end,
            "loop_start": self.loop_start, "loop_end": self.loop_end,
            "loop_xfade": self.loop_xfade,
            "release_path": self.release_path, "release_format": self.release_format,
            "release_start": self.release_start, "release_end": self.release_end,
            "release_rate_mul": self.release_rate_mul,
            "release_xfade_ms": self.release_xfade_ms,
            "period": self.period, "storage_bits": self.storage_bits, "lock": lock,
        }


@dataclass(frozen=True)
class SourceRef:
    """A preloaded engine source; NativeMixer never uploads or removes it."""
    source_id: int


@dataclass(frozen=True)
class LayerPlan:
    spec: SampleSpec
    file_rate: int
    sounding_note: int | None
    gain_db: float
    retune_cents: float = 0.0  # a recording far from its slot, see sample_pitch.retune_cents


@dataclass(frozen=True)
class VoicePlan:
    keys: dict[int, tuple[LayerPlan, ...]]  # keys with no usable layer are left out
    source_tuning: SourceTuning
    problem: str | None  # None | "partial" | "missing-audio"


def _format(info: WavInfo) -> Format:
    return (info.data_offset, info.channels, info.bits, info.format_tag == 3,
            info.block_align, info.frames)


def plan_voice(voice: VoiceFile, rel_path: str, library: Library, storage_bits: int,
               header: Callable[[Path], WavInfo] = read_wav_info) -> VoicePlan:
    cache: dict[Path, WavInfo | None] = {}

    def info_of(path: Path) -> WavInfo | None:
        if path not in cache:
            try:
                cache[path] = header(path)
            except (OSError, UnsupportedAudio, ValueError):
                cache[path] = None
        return cache[path]

    keys: dict[int, tuple[LayerPlan, ...]] = {}
    dropped = False
    for key in voice.keys:
        plans = []
        for layer in key.layers:
            try:
                attack_path = library.audio_path(rel_path, layer.attack.file)
            except ValueError:
                dropped = True
                continue
            ainfo = info_of(attack_path)
            if ainfo is None:
                dropped = True
                continue
            attack = layer.attack
            rate = ainfo.sample_rate
            if attack.loop is not None:
                loop_start, loop_end = attack.loop
                attack_end = loop_end
                ms = min(max(attack.loop_crossfade_ms or 0.0, 0.0), LOOP_XFADE_MAX_MS)
                xfade = min(round(ms * rate / 1000), loop_start - attack.start,
                            (loop_end - loop_start) // 2)
                xfade = max(0, xfade)
            else:
                loop_start = loop_end = None
                attack_end = attack.end
                xfade = 0
            release = layer.release
            release_path = release_format = None
            release_start = release_end = 0
            rate_mul = 1.0
            release_ms = 0.0
            if release is not None:
                try:
                    rpath = library.audio_path(rel_path, release.file)
                except ValueError:
                    rpath = None
                rinfo = info_of(rpath) if rpath is not None else None
                if rinfo is not None:
                    release_path = str(rpath)
                    release_format = _format(rinfo)
                    release_start, release_end = release.start, release.end
                    rate_mul = rinfo.sample_rate / rate
                    release_ms = release.crossfade_ms or 0.0
            period = None
            if layer.sounding_note is not None and layer.pitch_hz and layer.pitch_hz > 0:
                period = rate / layer.pitch_hz
            spec = SampleSpec(
                str(attack_path), _format(ainfo), attack.start, attack_end,
                loop_start, loop_end, xfade, release_path, release_format,
                release_start, release_end, rate_mul, release_ms, period, storage_bits)
            plans.append(LayerPlan(
                spec, rate, layer.sounding_note, layer.gain_db,
                retune_cents(layer.sounding_note, layer.nominal_hz, layer.pitch_hz,
                             voice.source_tuning)))
        if plans:
            keys[key.key] = tuple(plans)
    problem = "missing-audio" if not keys else ("partial" if dropped else None)
    return VoicePlan(keys, voice.source_tuning, problem)
