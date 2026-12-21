import dataclasses
import multiprocessing as mp
from pathlib import Path

import numpy as np
import pytest

from sound.synth import voicing
from tools.voice_fit.metric import avg_spectrum
from tools.voice_fit.render import installed, render_note
from tools.voice_fit.samples import Sample, _broad_f0
from tests.sound.conftest import load_native_or_skip

RATE = 48000


@pytest.fixture(autouse=True)
def _native():
    load_native_or_skip()


def make(midi=60, f0=261.63, voice_type="principal"):
    return Sample(voice_type, midi, Path(f"{midi:03d}.wav"), RATE, np.zeros(1), slice(0, 1), slice(0, 1), f0, f0, ())


def steeper():
    v = voicing.VOICINGS["principal"]
    return dataclasses.replace(v, params=dataclasses.replace(v.params, slope=3.0))


def test_render_is_deterministic():
    s = make()
    a = render_note(s, voicing.VOICINGS["principal"], 1.0)
    b = render_note(s, voicing.VOICINGS["principal"], 1.0)
    assert np.array_equal(a, b)
    assert len(a) == RATE // 2 and np.abs(a).max() > 0.01


def test_f0_matches_sample():
    s = make(f0=270.0)  # 66 cents above the tempered c4
    f = _broad_f0(render_note(s, voicing.VOICINGS["principal"], 1.0), RATE)
    assert abs(1200 * np.log2(f / 270.0)) < 3.0


def test_context_restores_state():
    before = voicing.VOICINGS["principal"]
    with installed(steeper(), "principal"):
        assert voicing.VOICINGS["principal"].params.slope == 3.0
        assert voicing.VOICINGS["principal"].detune_cents == 0.0
        assert voicing.VOICINGS["principal"].jitter_db == 0.0
    assert voicing.VOICINGS["principal"] is before
    assert before.jitter_db == voicing.HARMONIC_JITTER_DB


def test_render_unclean_keeps_drift():
    s = make()
    v = voicing.VOICINGS["principal"]
    clean = render_note(s, v, 1.0)
    live = render_note(s, v, 1.0, clean=False)
    assert not np.array_equal(clean, live)
    assert np.array_equal(live, render_note(s, v, 1.0, clean=False))


def test_candidate_changes_spectrum():
    s = make()
    base = avg_spectrum(render_note(s, voicing.VOICINGS["principal"], 1.0), RATE, s.f0)
    steep = avg_spectrum(render_note(s, steeper(), 1.0), RATE, s.f0)
    assert steep[5:10].sum() / steep[0] < base[5:10].sum() / base[0]


def _job(which):
    v = steeper() if which else voicing.VOICINGS["principal"]
    return render_note(make(), v, 1.0)


def test_two_processes_match_serial():
    serial = [_job(0), _job(1)]
    with mp.get_context("spawn").Pool(2) as pool:
        parallel = pool.map(_job, [0, 1])
    for a, b in zip(serial, parallel):
        assert np.array_equal(a, b)


def test_a4_out_of_range_raises():
    with pytest.raises(ValueError, match="A4"):
        render_note(make(f0=330.0), voicing.VOICINGS["principal"], 1.0)
