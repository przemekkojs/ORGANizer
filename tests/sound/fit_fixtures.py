"""A small library with one voice of synthetic pipes of known harmonics."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from voicelib.library import Library
from voicelib.pitch import SourceTuning
from voicelib.voicefile import (AttackData, ImportManifest, KeyLayers, LayerData, SourceInfo,
                                VoiceFile, dumps)
from voicelib.wav import write_wav24

FOLDER = "imp"
VOICE = f"{FOLDER}/voice.voice"


def hz(key: int) -> float:
    return 440.0 * 2 ** ((key - 69) / 12)


def tone(f0: float, amps, sr: int, seconds: float = 2.0, noise: float = 0.0,
         fade_s: float = 0.0, seed: int = 1) -> np.ndarray:
    """Sines at f0, 2 f0, ... with ``amps``; optional white noise (RMS) and fade-in."""
    t = np.arange(int(seconds * sr)) / sr
    x = np.zeros_like(t)
    for n, a in enumerate(amps, start=1):
        if n * f0 < 0.45 * sr and a:
            x += a * np.sin(2 * np.pi * n * f0 * t + 1.3 * n * n)
    if noise:
        x += np.random.default_rng(seed).normal(0.0, noise, len(t))
    if fade_s:
        x *= np.clip(t / fade_s, 0.0, 1.0)
    return x


def make_library(root: Path, amps_by_key: dict, sr: int = 48000, noise: float = 0.0,
                 generated=(), fade_s: float = 0.0, gain_db: float = 0.0,
                 layers: int = 1, voice_type: str = "principal",
                 footage: str = "8", f0_by_key: dict | None = None,
                 silent_right: bool = False, extra=None,
                 seconds: float = 2.0) -> tuple[Library, str]:
    """``silent_right``: stereo files whose right channel holds only dither.
    ``extra``: ``(t seconds) -> signal`` added to every file."""
    folder = Path(root) / FOLDER
    folder.mkdir(parents=True)
    entries, files = [], {}
    for key, amps in amps_by_key.items():
        f0 = (f0_by_key or {}).get(key, hz(key))
        frames = tone(f0, amps, sr, seconds, noise=noise, fade_s=fade_s, seed=key)
        if extra is not None:
            frames = frames + extra(np.arange(len(frames)) / sr)
        channels = 1
        if silent_right:
            dither = np.random.default_rng(key).uniform(-1.5e-7, 1.5e-7, len(frames))
            frames, channels = np.stack([frames, dither], axis=1), 2
        name = f"audio/{key:03d}.wav"
        loop = (int((fade_s + 0.2) * sr), len(frames))
        write_wav24(folder / name, frames, sr, loops=(loop,), unity_note=key)
        files[name] = (folder / name).stat().st_size
        layer = LayerData("Rank", 1, 8.0, key, hz(key), f0, "measured", 0.0, gain_db,
                          AttackData(name, 0, len(frames), loop, 5.0), None,
                          sr, channels, 24, False, key in generated)
        entries.append(KeyLayers(key, (layer,) * layers))
    source = SourceInfo("Test", "1", "", "", "", "1", "t.xml", 1, "Principal 8", "I", "I", None)
    tuning = SourceTuning(440.0, (0.0,) * 12, "measured", None, 10)
    voice = VoiceFile("test:1:none", "Test 8", footage, voice_type, False, source,
                      (36, 96), tuple(entries), tuning, False, ())
    library = Library(Path(root))
    (Path(root) / VOICE).write_text(dumps(voice), "utf-8")
    manifest = ImportManifest(FOLDER, "Test", "2026-12-15", "Test", "1", "t.xml", None, tuning,
                              ("voice.voice",), files, None)
    (folder / "import.json").write_text(dumps(manifest), "utf-8")
    return library, VOICE
