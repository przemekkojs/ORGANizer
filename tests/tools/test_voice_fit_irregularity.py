import numpy as np

from sound.synth import voicing
from tools.voice_fit import irregularity as irr


def test_shuffle_keeps_per_harmonic_values_and_breaks_note_link():
    rng = np.random.default_rng(0)
    table = {m: rng.normal(0, 6, 32) for m in range(36, 60)}
    mixed = irr.shuffled(table, seed=3)
    a = np.stack([table[m] for m in sorted(table)])
    b = np.stack([mixed[m] for m in sorted(mixed)])
    assert np.allclose(np.sort(a, axis=0), np.sort(b, axis=0))
    assert not np.allclose(a, b)


def test_with_offsets_scales_harmonics_only():
    base = voicing.VOICINGS["principal"]
    off = np.zeros(32)
    off[2] = 6.0206  # harmonic 3: x2
    clone = irr.with_offsets(base, off)
    assert clone.spectrum(3, 200.0) == np.float64(base.spectrum(3, 200.0) * 2.0) or abs(clone.spectrum(3, 200.0) / base.spectrum(3, 200.0) - 2.0) < 1e-3
    assert clone.spectrum(2, 200.0) == base.spectrum(2, 200.0)
    assert base.spectrum(3, 200.0) == voicing.VOICINGS["principal"].spectrum(3, 200.0)  # original untouched
