"""WAV files of the Floating Division and the accessories, through the real core.

    python -m tools.dev.render_section                      # every voice
    python -m tools.dev.render_section glocken chamade8

Written to ``renders/section-<time>/`` (git-ignored); levels are as in the engine.
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import numpy as np

from sound.core import SoundEngineCore, parse_footage
from sound.native import load_native
from sound.native_mixer import NativeMixer
from sound.protocol import (
    Feed, FullSync, KeyboardPlacement, KeyboardsChanged, DrawnState, PlacementChanged,
    SectionEntry, SettingsChanged, UnisonNote, VoiceAdded,
)
from sound.section import ACCESSORIES, STOPS
from sound.synth.presets import effective_params
from tools.dev.render_synth import write_wav

RATE = 48000
BLOCK = 512
MANUAL, PEDAL = 1, 2


def _score(voice):
    """``(seconds, note, on)`` for the keys and the length in seconds."""
    if voice.drone_notes:
        return [], 8.0
    if voice.kind == "reed":
        chord = (48, 55, 60, 64, 67, 72)
        notes = [60, 62, 64, 65, 67]
        score = [(0.4 * i + t, note, on) for i, note in enumerate(notes)
                 for t, on in ((0.0, True), (0.35, False))]
        score += [(2.5, note, True) for note in chord] + [(5.0, note, False) for note in chord]
        return score, 6.0
    notes = [36, 38, 36] if voice.key == "grancassa" else [60, 64, 67, 72, 76, 79]
    step = 1.0 if voice.key == "grancassa" else 0.5
    score = [(step * i + t, note, on) for i, note in enumerate(notes)
             for t, on in ((0.0, True), (step * 0.8, False))]
    return score, step * len(notes) + 3.0


def render(native, voice) -> np.ndarray:
    engine = native.Engine(RATE, 2048, threads=1, seed=1)
    try:
        core = SoundEngineCore(lambda r, p: NativeMixer(engine, r, p))
        core.handle(SettingsChanged(RATE, 2048, 1.0))
        pedal = not voice.manuals
        channel = PEDAL if pedal else MANUAL
        preset = effective_params(voice.name, voice.voice_type, parse_footage(voice.footage), {})
        core.handle(FullSync(
            voices=(VoiceAdded(voice.voice_id, voice.name, voice.voice_type, voice.footage,
                               synth=tuple(sorted(preset.items())), synthesized=True),),
            keyboards=KeyboardsChanged((("I", MANUAL, ()), ("P", PEDAL, ()))),
            drawn=DrawnState(frozenset()),
            placement=PlacementChanged((KeyboardPlacement("P", "center", "bottom", "middle", True),)),
            section=(SectionEntry(voice.voice_id, (Feed(channel),)),),
        ))
        score, length = _score(voice)
        out = np.zeros((-(-int(length * RATE) // BLOCK) * BLOCK, 2), dtype=np.float32)
        pending = sorted(score, key=lambda event: event[0])
        for start in range(0, len(out), BLOCK):
            while pending and pending[0][0] * RATE <= start:
                _time, note, on = pending.pop(0)
                core.handle(UnisonNote(channel, note, on))
            engine.render(out[start:start + BLOCK])
            engine.flush()
        return out
    finally:
        engine.close()


def main(argv: list[str] | None = None) -> int:
    wanted = sys.argv[1:] if argv is None else argv
    voices = {voice.key: voice for voice in (*STOPS, *ACCESSORIES)}
    unknown = [key for key in wanted if key not in voices]
    if unknown:
        print(f"render_section: unknown {', '.join(unknown)}; known: {', '.join(voices)}",
              file=sys.stderr)
        return 2
    native = load_native()
    out_dir = Path("renders") / f"section-{datetime.now():%Y%m%d-%H%M%S}"
    out_dir.mkdir(parents=True, exist_ok=True)
    for key in wanted or voices:
        audio = render(native, voices[key])
        peak = write_wav(out_dir / f"{key}.wav", audio, RATE)
        rms = float(np.sqrt(np.mean(audio[np.abs(audio).max(axis=1) > 1e-4] ** 2)))
        print(f"{out_dir / key}.wav  peak {peak:.3f}  rms {rms:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
