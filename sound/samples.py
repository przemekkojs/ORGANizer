"""Sample specs from ``.voice`` files (numpy-free).

A ``SampleSpec`` names one range of one file plus how to play it; it is
hashable and is the bank key of the loader. Frame numbers are sample frames in
the file's own rate; ``loop = (start, end_exclusive)``.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from sound.sample_pitch import retune_cents
from voicelib.library import Library
from voicelib.pitch import SourceTuning
from voicelib.voicefile import AttackData, ReleaseData, VoiceFile
from voicelib.wav import UnsupportedAudio, WavInfo, read_wav_info

LOOP_XFADE_MAX_MS = 100.0
_PAGE = 4096

Format = tuple[int, int, int, bool, int, int]  # data_offset, channels, bits, float, block_align, frames


@dataclass(frozen=True)
class ShortRelease:
    """The release of a key held at most ``max_hold_ms``."""
    max_hold_ms: int
    path: str
    format: Format
    start: int
    end: int
    rate_mul: float
    xfade_ms: float  # 0.0 = the engine's default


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
    short_releases: tuple[ShortRelease, ...] = ()  # ascending max_hold_ms
    loops: tuple[tuple[int, int, int], ...] = ()  # (start, end, xfade) when more than one

    def channels(self) -> int:
        formats = [self.attack_format, self.release_format,
                   *(s.format for s in self.short_releases)]
        return max(min(f[1], 2) for f in formats if f)

    def estimated_bytes(self) -> int:
        attack = max(0, self.attack_end - self.attack_start)
        release = max(0, self.release_end - self.release_start) if self.release_path else 0
        frames = 1 + attack + 3 + 1 + release + 3
        frames += sum(1 + max(0, s.end - s.start) + 3 for s in self.short_releases)
        # each of several loops keeps its crossfaded end apart
        frames += sum(1 + max(n, 2) + 3 for _, _, n in self.loops)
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
            "short_releases": [asdict(s) for s in self.short_releases],
            "loops": list(self.loops),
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
    tremmed: SampleSpec | None = None  # the pipe recorded with the tremulant running
    tremmed_rate: int = 0  # its file rate
    off: SampleSpec | None = None  # a key or stop noise: the sound of letting go
    off_rate: int = 0


@dataclass(frozen=True)
class VoicePlan:
    keys: dict[int, tuple[LayerPlan, ...]]  # keys with no usable layer are left out
    source_tuning: SourceTuning
    problem: str | None  # None | "partial" | "missing-audio"


def _format(info: WavInfo) -> Format:
    return (info.data_offset, info.channels, info.bits, info.format_tag == 3,
            info.block_align, info.frames)


def _loop_xfade(attack: AttackData, rate: int, loop: tuple[int, int]) -> int:
    start, end = loop
    ms = min(max(attack.loop_crossfade_ms or 0.0, 0.0), LOOP_XFADE_MAX_MS)
    return max(0, min(round(ms * rate / 1000), start - attack.start, (end - start) // 2))


def plan_voice(voice: VoiceFile, rel_path: str, library: Library, storage_bits: int,
               header: Callable[[Path], WavInfo] = read_wav_info,
               noise_role: str | None = None) -> VoicePlan:
    cache: dict[Path, WavInfo | None] = {}

    def info_of(path: Path) -> WavInfo | None:
        if path not in cache:
            try:
                cache[path] = header(path)
            except (OSError, UnsupportedAudio, ValueError):
                cache[path] = None
        return cache[path]

    def release_of(release: ReleaseData, rate: int) -> ShortRelease | None:
        """A recorded release as the engine takes it; None when unreadable."""
        try:
            path = library.audio_path(rel_path, release.file)
        except ValueError:
            return None
        info = info_of(path)
        if info is None:
            return None
        return ShortRelease(0, str(path), _format(info), release.start, release.end,
                            info.sample_rate / rate, release.crossfade_ms or 0.0)

    def spec_of(attack: AttackData, release: ReleaseData | None, holds, layer
                ) -> tuple[SampleSpec, int] | None:
        """(the spec, its file rate); None when the attack cannot be read."""
        try:
            attack_path = library.audio_path(rel_path, attack.file)
        except ValueError:
            return None
        ainfo = info_of(attack_path)
        if ainfo is None:
            return None
        rate = ainfo.sample_rate
        if attack.loop is not None:
            loop_start, loop_end = attack.loop
            attack_end = max([loop_end, *(end for _, end in attack.loops)])
            xfade = _loop_xfade(attack, rate, attack.loop)
        else:
            loop_start = loop_end = None
            attack_end = attack.end
            xfade = 0
        loops = tuple((start, end, _loop_xfade(attack, rate, (start, end)))
                      for start, end in attack.loops) if attack.loop is not None else ()
        found = release_of(release, rate) if release is not None else None
        short = []
        for entry in holds:
            one = release_of(entry.release, rate)
            if one is not None:
                short.append(replace(one, max_hold_ms=entry.max_hold_ms))
        short.sort(key=lambda s: s.max_hold_ms)
        if found is None and short:  # the longest one left takes its place
            found = short.pop()
        period = None
        if layer.sounding_note is not None and layer.pitch_hz and layer.pitch_hz > 0:
            period = rate / layer.pitch_hz
        return SampleSpec(
            str(attack_path), _format(ainfo), attack.start, attack_end,
            loop_start, loop_end, xfade,
            found.path if found else None, found.format if found else None,
            found.start if found else 0, found.end if found else 0,
            found.rate_mul if found else 1.0, found.xfade_ms if found else 0.0,
            period, storage_bits, tuple(short), loops), rate

    def one_shot(part: AttackData | ReleaseData, layer) -> tuple[SampleSpec, int] | None:
        return spec_of(AttackData(part.file, part.start, part.end, None, None), None, (), layer)

    keys: dict[int, tuple[LayerPlan, ...]] = {}
    dropped = False
    for key in voice.keys:
        plans = []
        for layer in key.layers:
            if noise_role in ("key", "stop"):  # one shots, played as recorded
                main = one_shot(layer.attack, layer)
                if main is None:
                    dropped = True
                    continue
                off = None
                if layer.release is not None:
                    off = one_shot(layer.release, layer)
                    dropped = dropped or off is None
                plans.append(LayerPlan(main[0], main[1], None, layer.gain_db, 0.0,
                                       None, 0, *(off or (None, 0))))
                continue
            main = spec_of(layer.attack, layer.release, layer.releases_by_hold, layer)
            if main is None:
                dropped = True
                continue
            tremmed = None
            if layer.tremmed is not None:
                tremmed = spec_of(layer.tremmed.attack, layer.tremmed.release, (), layer)
                dropped = dropped or tremmed is None
            noise = noise_role is not None
            plans.append(LayerPlan(
                main[0], main[1], None if noise else layer.sounding_note, layer.gain_db,
                0.0 if noise else retune_cents(
                    layer.sounding_note, layer.nominal_hz, layer.pitch_hz, voice.source_tuning),
                *(tremmed or (None, 0))))
        if plans:
            keys[key.key] = tuple(plans)
    problem = "missing-audio" if not keys else ("partial" if dropped else None)
    return VoicePlan(keys, voice.source_tuning, problem)
