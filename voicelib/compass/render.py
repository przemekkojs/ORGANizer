"""Render one generated layer: shifted attack and release, level, rebuilt loop, files.

numpy only; imported only in the import worker process.
"""
import hashlib
import json
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from voicelib.compass.dsp import ALGORITHM_VERSION, ShiftParams, octave_shift
from voicelib.library import Library
from voicelib.voicefile import AttackData, LayerData, ReleaseData
from voicelib.wav import read_frames, read_wav_info, write_wav24

LOOP_XFADE_MS = 50.0
LEVEL_SLOPE_RANGE = (-1.0, 0.5)  # dB per semitone
PEAK_LIMIT = 10 ** (-0.1 / 20)
_TOP_KEYS = 12


def level_slope(rank_levels: dict[int, float]) -> float:
    top = sorted(rank_levels)[-_TOP_KEYS:]
    if len(top) < 3:
        return 0.0
    slope = float(np.polyfit(top, [rank_levels[k] for k in top], 1)[0])
    return min(max(slope, LEVEL_SLOPE_RANGE[0]), LEVEL_SLOPE_RANGE[1])


def sustain_db(frames: np.ndarray, loop: tuple[int, int] | None) -> float:
    frames = np.asarray(frames, dtype=np.float64)
    if loop is None or loop[1] <= loop[0]:
        loop = (len(frames) // 4, max(len(frames) * 3 // 4, len(frames) // 4 + 1))
    part = frames[loop[0]:loop[1]]
    rms = float(np.sqrt(np.mean(part ** 2))) if part.size else 0.0
    return 20 * np.log10(max(rms, 1e-12))


def rebuild_loop(y: np.ndarray, loop: tuple[int, int], new_period: float,
                 sample_rate: int) -> tuple[np.ndarray, tuple[int, int]]:
    """Loop of a whole number of new periods with a baked crossfade; cut at the end."""
    s, old_end = loop
    p = float(new_period)
    count = max(1, round((old_end - s) / p))
    length = int(round(count * p))
    if s + length > len(y):  # the array is shorter: fewer whole periods
        count = int((len(y) - s) // p)
        if count < 1:
            return y[:old_end].copy(), (s, min(old_end, len(y)))
        length = int(round(count * p))
    e0 = s + length
    window = max(8, int(2 * p))
    best, best_score = e0, -2.0
    ref = None
    for e in range(max(s + 1, int(e0 - p / 2)), min(len(y), int(e0 + p / 2)) + 1):
        w = min(window, len(y) - e, e - s)
        if w < 8:
            continue
        a = y[s:s + w].mean(axis=1) if y.ndim == 2 else y[s:s + w]
        b = y[e:e + w].mean(axis=1) if y.ndim == 2 else y[e:e + w]
        denom = np.sqrt((a * a).sum() * (b * b).sum())
        score = float((a * b).sum() / denom) if denom > 0 else -1.0
        if score > best_score:
            best, best_score = e, score
    e = min(best, len(y))
    out = y[:e].copy()
    fade = min(int(LOOP_XFADE_MS * sample_rate / 1000), (e - s) // 4, s)
    if fade > 0:
        t = (np.arange(fade) + 0.5) / fade * (np.pi / 2)
        cos2, sin2 = np.cos(t) ** 2, np.sin(t) ** 2
        shape = (-1,) + (1,) * (out.ndim - 1)
        out[e - fade:e] = (cos2.reshape(shape) * y[e - fade:e]
                           + sin2.reshape(shape) * y[s - fade:s])
    return out, (s, e)


def content_hash(layer: LayerData, octaves: int, params: ShiftParams, level_db: float) -> str:
    a, r = layer.attack, layer.release
    data = {
        "attack": [a.file, a.start, a.end, list(a.loop) if a.loop else None],
        "release": [r.file, r.start, r.end] if r else None,
        "rate": layer.sample_rate, "octaves": octaves, "algorithm": ALGORITHM_VERSION,
        "params": params.key(), "level": round(level_db, 4),
        "pitch": layer.pitch_hz if layer.pitch_hz is not None else layer.nominal_hz,
    }
    text = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()[:8]


@dataclass(frozen=True)
class RenderedLayer:
    layer: LayerData
    files: tuple[str, ...]
    notes: tuple[str, ...]


def _read(library: Library, import_folder: str, file: str, start: int, end: int):
    path = library.root / import_folder / Path(*file.split("/"))
    info = read_wav_info(path)
    return read_frames(path, info, start, end - start).astype(np.float64), info


def render_layer(library: Library, import_folder: str, voice_id: str, source: LayerData,
                 target_note: int, octaves: int, level_db: float,
                 params: ShiftParams) -> RenderedLayer:
    """`voice_id` is the folder name below audio/generated (the .voice file's stem)."""
    f0 = source.pitch_hz or source.nominal_hz
    ratio = 2.0 ** octaves
    rate = source.sample_rate
    attack = source.attack
    loop = attack.loop
    period = rate / f0
    if loop:
        stop = loop[1] + int(3 * period) + 16  # tail for the loop matching
    else:
        stop = attack.end
    frames, info = _read(library, import_folder, attack.file, attack.start, stop)
    rel_loop = (loop[0] - attack.start, loop[1] - attack.start) if loop else None
    src_db = sustain_db(frames[:(rel_loop[1] if rel_loop else len(frames))], rel_loop)
    shifted = octave_shift(frames, rate, f0, octaves, params, sustain=rel_loop)
    new_loop = None
    if rel_loop:
        shifted, new_loop = rebuild_loop(shifted, rel_loop, period / ratio, rate)
    release = None
    if source.release is not None:
        r = source.release
        rframes, _ = _read(library, import_folder, r.file, r.start, r.end)
        release = octave_shift(rframes, rate, f0, octaves, params)
    out_db = sustain_db(shifted, new_loop)
    gain = 10 ** ((src_db + level_db - out_db) / 20)
    peak = max(float(np.abs(shifted).max(initial=0.0)),
               float(np.abs(release).max(initial=0.0)) if release is not None else 0.0)
    notes = []
    if peak * gain > PEAK_LIMIT:
        limited = PEAK_LIMIT / peak
        if gain / limited > 10 ** (1 / 20):
            notes.append(f"key {target_note}: level lowered by "
                         f"{20 * np.log10(gain / limited):.1f} dB to avoid clipping")
        gain = limited
    shifted = shifted * gain

    name = f"{target_note}-{content_hash(source, octaves, params, level_db)}"
    base = f"audio/generated/{voice_id}"
    attack_file = f"{base}/{name}.wav"
    write_wav24(library.root / import_folder / Path(*attack_file.split("/")), shifted, rate,
                loops=(new_loop,) if new_loop else (), unity_note=target_note)
    files = [attack_file]
    new_release = None
    if release is not None:
        rel_file = f"{base}/{name}-rel.wav"
        write_wav24(library.root / import_folder / Path(*rel_file.split("/")), release * gain,
                    rate, unity_note=target_note)
        files.append(rel_file)
        new_release = ReleaseData(rel_file, 0, len(release), source.release.crossfade_ms,
                                  source.release.auto_scale, source.release.phase_align)
    pitch = source.pitch_hz * ratio if source.pitch_hz is not None else None
    layer = replace(
        source, sounding_note=source.sounding_note + 12 * octaves,
        nominal_hz=source.nominal_hz * ratio if source.nominal_hz is not None else None,
        pitch_hz=pitch,
        attack=AttackData(attack_file, 0, len(shifted), new_loop, None),
        release=new_release, bits=24, float_samples=False, generated=True,
        releases_by_hold=(), tremmed=None)
    return RenderedLayer(layer, tuple(files), tuple(notes))
