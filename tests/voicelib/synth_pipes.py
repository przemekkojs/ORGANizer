"""Synthetic ranks for the compass quality tests (ground truth: pipe(84) vs shifted pipe(72))."""
import numpy as np


def formant_envelope(f):
    """Level in dB of a harmonic at absolute frequency f (Hz)."""
    f = np.asarray(f, dtype=np.float64)
    bump = 12 * np.exp(-0.5 * ((f - 1200) / 500) ** 2) + 8 * np.exp(-0.5 * ((f - 3500) / 900) ** 2)
    return bump - 6 * np.log2(np.maximum(f, 50) / 100)


def pipe(note, sr=48000, seconds=3.0, attack_ms=60, release_ms=300, stereo=False, a4=440.0):
    """(frames (n, channels), loop (start, end)); the loop is the sustain."""
    f0 = a4 * 2 ** ((note - 69) / 12)
    n = int(seconds * sr)
    t = np.arange(n) / sr
    attack = int(attack_ms * sr / 1000)
    release = int(release_ms * sr / 1000)
    env = np.ones(n)
    env[:attack] = 0.5 - 0.5 * np.cos(np.pi * np.arange(attack) / attack)
    start_release = n - release
    env[start_release:] = np.exp(-6.9 * np.arange(release) / release)  # -60 dB
    signal = np.zeros(n)
    h = 1
    while h * f0 < 12000 and h * f0 < sr / 2 * 0.95:
        phase = np.random.default_rng(h).uniform(0, 2 * np.pi)
        amp = 10 ** (formant_envelope(h * f0) / 20) * 0.01
        signal += amp * np.sin(2 * np.pi * h * f0 * t + phase)
        h += 1
    signal *= env
    if not stereo:
        return signal[:, None], (attack, start_release)
    delay = int(round(0.0003 * sr))
    second = np.concatenate((np.zeros(delay), signal[:-delay])) * 10 ** (-2 / 20)
    return np.stack([signal, second], axis=1), (attack, start_release)
