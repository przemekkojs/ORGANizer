"""Listening test for pipe-to-pipe irregularity: smooth fit vs smooth + measured vs smooth + shuffled.

For each recorded note the dB gap between the recording and the smooth synth (after the
note's own gain) is the "irregularity". Three versions of the same notes are rendered:
A-smooth (the shipped voicing), B-oracle (the measured gaps applied to the harmonics),
C-random (the same gaps shuffled between the notes within each harmonic, so the size and the
per-harmonic distribution are kept but the link to the note is gone).
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import json
from pathlib import Path

import numpy as np

from sound.native import load_native
from sound.synth import pipe, voicing
from tools.dev import render_synth
from tools.voice_fit.fit import Evaluator
from tools.voice_fit.metric import fit_gain

HARMONICS = 32
CLIP_DB = 20.0
FLOOR = 1e-4  # recorded harmonics below this amplitude carry no correction


def residual_table(evaluator: Evaluator, candidate: voicing.TypeVoicing) -> dict[int, np.ndarray]:
    """{midi: dB gap (recording - synth - note gain) for harmonics 1..32}, 0 where the recording has nothing."""
    samples = sorted(evaluator.train + evaluator.held, key=lambda s: s.midi)
    syn = evaluator.synth(candidate, samples)
    out = {}
    for s in samples:
        ref, y = evaluator.refs[s.midi], syn[s.midi]
        gain = fit_gain([ref], [y])
        gap = 20.0 * np.log10(np.maximum(ref, 1e-9) / np.maximum(y, 1e-9)) - gain
        gap = np.where((ref > FLOOR) & (y > FLOOR), gap, 0.0)
        out[s.midi] = np.clip(gap, -CLIP_DB, CLIP_DB)
    return out


def shuffled(table: dict[int, np.ndarray], seed: int = 1) -> dict[int, np.ndarray]:
    """Permute each harmonic's gaps between the notes (same per-harmonic distribution, no link to the note)."""
    rng = np.random.default_rng(seed)
    notes = sorted(table)
    stack = np.stack([table[m] for m in notes])
    for h in range(stack.shape[1]):
        stack[:, h] = rng.permutation(stack[:, h])
    return {m: stack[i] for i, m in enumerate(notes)}


def with_offsets(candidate: voicing.TypeVoicing, offsets_db: np.ndarray) -> voicing.TypeVoicing:
    """A copy of ``candidate`` whose spectrum has ``offsets_db[n-1]`` added to harmonic n."""
    base = candidate.spectrum
    gains = 10.0 ** (np.asarray(offsets_db, dtype=float) / 20.0)
    clone = copy.copy(candidate)
    object.__setattr__(clone, "spectrum", lambda n, f0: base(n, f0) * (float(gains[n - 1]) if n <= len(gains) else 1.0))
    return clone


@contextlib.contextmanager
def _installed(candidate: voicing.TypeVoicing, voice_type: str):
    saved, jitter = voicing.VOICINGS[voice_type], pipe.HARMONIC_JITTER_DB
    voicing.VOICINGS[voice_type] = candidate
    pipe.HARMONIC_JITTER_DB = 0.0
    try:
        yield
    finally:
        voicing.VOICINGS[voice_type], pipe.HARMONIC_JITTER_DB = saved, jitter


def render_pack(samples_root: Path, voice_type: str, out: Path, count: int = 10, seed: int = 1) -> Path:
    """Write A-smooth / B-oracle / C-random folders and a blind pack with key.json."""
    evaluator = Evaluator(Path(samples_root), voice_type)
    base = voicing.VOICINGS[voice_type]
    oracle = residual_table(evaluator, base)
    random_table = shuffled(oracle, seed)
    notes = sorted(oracle)
    notes = [notes[i] for i in np.linspace(0, len(notes) - 1, min(count, len(notes))).round().astype(int)]
    versions = {"A-smooth": None, "B-oracle": oracle, "C-random": random_table}
    out = Path(out) / voice_type
    rng = np.random.default_rng(seed)
    blind = out / "blind"
    blind.mkdir(parents=True, exist_ok=True)
    key: dict[str, str] = {}
    for midi in notes:
        order = list(rng.permutation(list(versions)))
        for label, table in versions.items():
            cand = base if table is None else with_offsets(base, table[midi])
            args = argparse.Namespace(rate=48000, a4=440.0, temperament="equal", tail=1.0, swell=None,
                                      tremolo=False, legacy=False, name=voice_type, type=voice_type)
            events = [(0, render_synth.NoteEvent(render_synth.CHANNEL, midi, True)),
                      (round(2.0 * 48000), render_synth.NoteEvent(render_synth.CHANNEL, midi, False))]
            with _installed(cand, voice_type):
                audio = render_synth.render(load_native(), args, {}, "8", events, 2.0)
            folder = out / label
            folder.mkdir(parents=True, exist_ok=True)
            render_synth.write_wav(folder / f"{voice_type}-{midi:03d}.wav", audio, 48000)
            name = f"{midi:03d}-{'xyz'[order.index(label)]}.wav"
            render_synth.write_wav(blind / name, audio, 48000)
            key[name] = label
    (out / "blind-key.json").write_text(json.dumps(key, indent=1, sort_keys=True), encoding="utf-8")
    return out
