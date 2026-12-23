"""One synth note through the real core and engine, for measuring noise and attack."""
from __future__ import annotations

import numpy as np

from sound.core import SoundEngineCore
from sound.native import load_native
from sound.native_mixer import NativeMixer
from sound.protocol import (DrawnState, FullSync, KeyboardsChanged, NoteEvent, SettingsChanged,
                            VoiceAdded)

HOLD_S = 2.0
_BLOCK = 512
_KEYBOARD, _CHANNEL, _VOICE = "fit", 1, 1


def render_note(voice_type: str, footage: str | None, choruses: int, key: int, noise: float,
                sample_rate: int = 48000) -> np.ndarray:
    """Mono audio from note-on for `HOLD_S` seconds: neutral sliders, attack 1.0."""
    params = {"noise": float(noise), "attack": 1.0}
    if choruses:
        params["choruses"] = float(choruses)
    engine = load_native().Engine(sample_rate, 64, threads=1, seed=1)
    try:
        core = SoundEngineCore(lambda rate, poly: NativeMixer(engine, rate, poly))
        core.handle(SettingsChanged(sample_rate, 64, 1.0))
        voice = VoiceAdded(_VOICE, "fit", voice_type, footage,
                           synth=tuple(sorted(params.items())))
        core.handle(FullSync((voice,), KeyboardsChanged(((_KEYBOARD, _CHANNEL, (_VOICE,)),)),
                             DrawnState(frozenset({_VOICE}))))
        # A silent lead-in lets the bus settle before the key.
        lead = -(-sample_rate // 2 // _BLOCK) * _BLOCK
        total = int(HOLD_S * sample_rate)
        out = np.zeros((lead + -(-total // _BLOCK) * _BLOCK, 2), dtype=np.float32)
        for start in range(0, len(out), _BLOCK):
            if start == lead:
                core.handle(NoteEvent(_CHANNEL, key, True))
            engine.render(out[start:start + _BLOCK])
            engine.flush()
        return out[lead:lead + total].astype(np.float64).mean(axis=1)
    finally:
        engine.close()
