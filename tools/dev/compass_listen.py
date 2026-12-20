"""Blind A/B renders of the compass extension: real pipes against ones made from an octave below.

For up to three real keys of the top octave (whose key an octave lower is real too) each
key is rebuilt from the lower one, at every envelope strength, and written next to the
real key (attack, 3 s of loop, release; 24 bit). Nothing in the library is written.

    python -m tools.dev.compass_listen <library>/<import>/<voice>.voice --out folder \
        [--strength 0.0,0.5,1.0] [--seconds 4]

`pairs.txt` lists each pair with a shuffled A/B assignment (keep it closed while
listening) and the measured harmonic-envelope error in dB of every generated file.
"""
from __future__ import annotations

import argparse
import random
import shutil
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np

from voicelib.compass.dsp import ShiftParams
from voicelib.compass.render import render_layer
from voicelib.compass.targets import real_keys
from voicelib.library import Library
from voicelib.wav import read_frames, read_wav_info, write_wav24

TOP_HARMONIC_HZ = 8000.0


def pick_keys(voice, count: int = 3) -> list[int]:
    real = set(real_keys(voice))
    top = max(real)
    candidates = [k for k in range(top, top - 12, -1) if k in real and k - 12 in real]
    if not candidates:
        return []
    step = max(1, len(candidates) // count)
    return candidates[::step][:count]


def _read(root: Path, folder: str, file: str, start: int, end: int) -> np.ndarray:
    path = root / folder / Path(*file.split("/"))
    info = read_wav_info(path)
    return read_frames(path, info, start, end - start).astype(np.float64)


def compose(root: Path, folder: str, layer, seconds: float) -> np.ndarray:
    """Attack, the loop repeated to `seconds` in total, then the release."""
    rate = layer.sample_rate
    a = layer.attack
    loop = a.loop
    end = loop[1] if loop else a.end
    attack = _read(root, folder, a.file, a.start, end)
    parts = [attack]
    if loop:
        body = attack[loop[0] - a.start:]
        need = int(seconds * rate) - len(attack)
        while need > 0 and len(body):
            piece = body[:need]
            parts.append(piece)
            need -= len(piece)
    if layer.release is not None:
        r = layer.release
        parts.append(_read(root, folder, r.file, r.start, r.end))
    return np.concatenate(parts)


def harmonic_error_db(real: np.ndarray, generated: np.ndarray, f0: float, rate: int) -> float:
    """Mean absolute dB difference of the harmonics below 8 kHz (middle of each signal)."""
    errors = []
    size = min(len(real), len(generated), 32768)
    if size < 2048 or f0 <= 0:
        return float("nan")
    spectra = []
    for signal in (real, generated):
        mid = len(signal) // 2
        seg = signal[mid - size // 2:mid + size // 2].mean(axis=1) * np.hanning(size)
        spectra.append(np.abs(np.fft.rfft(seg, size * 4)))
    bin_hz = rate / (size * 4)
    h = 1
    while h * f0 < TOP_HARMONIC_HZ:
        c = int(round(h * f0 / bin_hz))
        width = max(2, int(f0 * 0.2 / bin_hz))
        pair = [20 * np.log10(s[c - width:c + width + 1].max() + 1e-12) for s in spectra]
        errors.append(abs(pair[0] - pair[1]))
        h += 1
    return float(np.mean(errors))


def run(voice_path: Path, out: Path, strengths: list[float], seconds: float,
        seed: int = 0) -> list[str]:
    voice_path = Path(voice_path).resolve()
    folder = voice_path.parent.name
    root = voice_path.parent.parent
    library = Library(root)
    rel_path = f"{folder}/{voice_path.name}"
    voice = library.load_voice(rel_path)
    by_key = {k.key: k for k in voice.keys if any(not l.generated for l in k.layers)}
    keys = pick_keys(voice)
    out.mkdir(parents=True, exist_ok=True)
    work = out / ".work"
    rng = random.Random(seed)
    lines = []
    try:
        for key in keys:
            real_layer = next(l for l in by_key[key].layers if not l.generated)
            source = next(l for l in by_key[key - 12].layers if not l.generated)
            f0 = real_layer.pitch_hz or real_layer.nominal_hz
            real = compose(root, folder, real_layer, seconds)
            write_wav24(out / f"{key}-real.wav", real, real_layer.sample_rate)
            for part in (source.attack, source.release):  # a scratch copy to render from
                if part is not None:
                    target = work / folder / Path(*part.file.split("/"))
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(root / folder / Path(*part.file.split("/")), target)
            for strength in strengths:
                params = ShiftParams(envelope_strength=strength)
                rendered = render_layer(Library(work), folder, "scratch", source, key, 1,
                                        0.0, params)
                generated = compose(work, folder, rendered.layer, seconds)
                name = f"{key}-gen-s{strength:g}.wav"
                write_wav24(out / name, generated, rendered.layer.sample_rate)
                error = harmonic_error_db(real, generated, f0, real_layer.sample_rate)
                pair = [f"{key}-real.wav", name]
                rng.shuffle(pair)
                lines.append(f"key {key} strength {strength:g}: A = {pair[0]}, B = {pair[1]}"
                             f"  (envelope error {error:.2f} dB)")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    (out / "pairs.txt").write_text("\n".join(lines) + "\n", "utf-8")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("voice", type=Path, help="path of a .voice file in the library")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--strength", default="0.0,0.5,1.0")
    parser.add_argument("--seconds", type=float, default=4.0)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args(argv)
    strengths = [float(s) for s in args.strength.split(",")]
    lines = run(args.voice, args.out, strengths, args.seconds, args.seed)
    if not lines:
        print("No real key of the top octave has a real key an octave below.")
        return 1
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
