import random
from sound.synth.variation import VARIATION_SALT, pipe_random
from sound.voice import Voice
from fractions import Fraction

import numpy as np
import pytest

from sound.synth import layout as L
from sound.synth.pipe import SynthPipe, build_pipe_data, harmonic_amplitudes, harmonic_weight
from sound.synth.voicing import level_curve_gain, HEADROOM_CENTS, TARGET_RMS, VOICINGS, voicing_for
from sound.tuning import EQUAL_440, Tuning

TYPES = list(VOICINGS)


@pytest.mark.parametrize("sr", [44100, 48000, 96000])
def test_no_harmonic_reaches_nyquist_with_modulation_headroom(sr):
    for voice_type in TYPES:
        footages = [Fraction(16), Fraction(8), Fraction(2), Fraction(1)]
        for footage in footages:
            for note in range(128):
                pipe = SynthPipe(1, voice_type, footage, note, EQUAL_440, sr, 4)
                for layer in pipe.layers():
                    data = layer.build()
                    f0 = layer.rate * sr
                    spectrum = np.abs(np.fft.rfft(data.tables, axis=1))
                    if VOICINGS[voice_type].params.upper_db is None:
                        assert spectrum[:, 33:].max() < 1e-3 * max(spectrum.max(), 1e-9)
                    for b in range(4):
                        for n in np.nonzero(spectrum[b] > 1e-4 * spectrum.max())[0]:
                            assert n * f0 * 2 ** (HEADROOM_CENTS / 1200) <= 0.45 * sr + 1e-6


def build(voice=7, voice_type="principal", note=60, freq=261.63, rank=0, gain=1.0, sr=48000):
    return build_pipe_data(voice, voice_type, note, freq, rank, gain, sr)


def test_tables_are_deterministic():
    a, b = build(), build()
    assert a.tables.tobytes() == b.tables.tobytes()
    assert a.statics.tobytes() == b.statics.tobytes()
    assert build(note=61, freq=277.18).tables.tobytes() != a.tables.tobytes()


def test_different_voices_differ():
    assert build(voice=7).tables.tobytes() != build(voice=8).tables.tobytes()


@pytest.mark.parametrize("voice_type", TYPES)
def test_steady_rms_matches_the_type_level(voice_type, monkeypatch):
    from sound.synth import balance
    monkeypatch.setattr(balance, "harmonic_db", lambda f: 0.0)  # about the type level only
    data = build(voice_type=voice_type, gain=0.8)
    rms = float(np.sqrt(np.mean(data.tables.sum(axis=0) ** 2)))
    assert rms == pytest.approx(TARGET_RMS * voicing_for(voice_type).level * 0.8
                                * level_curve_gain(voicing_for(voice_type).params, 60), rel=0.01)


def test_statics_follow_the_layout():
    for note in range(24, 96):
        s = build(note=note, freq=440 * 2 ** ((note - 69) / 12)).statics
        assert s[L.S_OCTAVE_POS] == pytest.approx((note - 60) / 12)
        assert s[L.S_PAN] == 0.0  # the core places the pipes (sound.spatial)
    low = build(note=36, freq=65.41).statics
    high = build(note=84, freq=1046.5).statics
    assert low[L.S_TAU0] > high[L.S_TAU0]


def test_inaudible_pipe_has_no_layers():
    pipe = SynthPipe(1, "flute", Fraction(1), 127, EQUAL_440, 44100, 4)
    assert not pipe.audible and pipe.layers() == ()
    assert build(freq=30000.0, sr=44100) is None
    assert harmonic_weight(1, 30000.0, 44100) == 0.0


def test_mixture_pipe_has_one_layer_per_rank(monkeypatch):
    from sound.synth import mixture
    monkeypatch.setattr(mixture, "BREAKS", {})
    pipe = SynthPipe(5, "mixture", Fraction(2), 36, EQUAL_440, 48000, 4)
    layers = pipe.layers()
    assert len(layers) == 4
    key = EQUAL_440.key_frequency(36)
    assert [l.rate for l in layers] == pytest.approx([key * h / 48000 for h in (4, 6, 8, 12)])
    assert [l.source_key for l in layers] == [("synth", 5, 36, h) for h in (4, 6, 8, 12)]
    assert all(l.gain == 1.0 for l in layers)
    assert [r[0] for r in pipe.ranks] == [4, 6, 8, 12]


def test_non_mixture_has_one_layer_with_rank_zero():
    pipe = SynthPipe(2, "reed", Fraction(8), 60, EQUAL_440, 48000, 4)
    (layer,) = pipe.layers()
    assert layer.source_key == ("synth", 2, 60, 0)
    assert layer.rate == pytest.approx(EQUAL_440.pipe_frequency(60, Fraction(8)) / 48000)


def test_tuning_moves_every_rank():
    a = SynthPipe(5, "mixture", Fraction(2), 48, EQUAL_440, 48000, 4)
    b = SynthPipe(5, "mixture", Fraction(2), 48, Tuning(415.0), 48000, 4)
    for ra, rb in zip(a.ranks, b.ranks):
        assert rb[1] / ra[1] == pytest.approx(415.0 / 440.0)


def test_default_jitter_db():
    fitted = {"principal", "mixture"}  # these carry a fitted value
    assert all(v.jitter_db == 0.8 for t, v in VOICINGS.items() if t not in fitted)
    assert all(0.0 < VOICINGS[t].jitter_db < 3.0 for t in fitted)


def test_jitter_zero_changes_tables(monkeypatch):
    import dataclasses
    from sound.synth import voicing
    default = build_pipe_data(1, "principal", 60, 261.63, 0, 1.0, 48000).tables
    monkeypatch.setitem(voicing.VOICINGS, "principal", dataclasses.replace(VOICINGS["principal"], jitter_db=0.0))
    flat = build_pipe_data(1, "principal", 60, 261.63, 0, 1.0, 48000).tables
    assert not np.array_equal(default, flat)


def test_mixture_pipe_builds_a_non_integer_rank():
    pipe = Voice(1, "M", "mixture", Fraction(2), 48000).pipe(80)
    assert [r[0] for r in pipe.ranks] == [1.5, 2, 3, 4]
    assert len([layer.build() for layer in pipe.layers()]) == 4


def test_integer_ranks_keep_their_random_sequence():
    expected = random.Random((7 * 1_000_003 + 3 * 1009 + 60) ^ VARIATION_SALT).random()
    assert pipe_random(7, 3, 60).random() == expected


def _pipe(**params):
    return SynthPipe(1, "principal", Fraction(8), 60, EQUAL_440, 48000, 0, params)


def _harmonics(pipe):
    tables = pipe.layers()[0].build().tables
    return np.abs(np.fft.rfft(tables, axis=1)).sum(axis=0)[1:33]


def test_zero_timbre_params_leave_tables_unchanged():
    assert np.array_equal(_harmonics(_pipe()), _harmonics(_pipe(quint=0.0, nasal=0.0)))


def test_detune_shifts_the_pipe_frequency():
    assert _pipe(detune_cents=7.0).frequency == pytest.approx(_pipe().frequency * 2 ** (7 / 1200))


def test_quint_raises_the_third_harmonic_at_equal_power():
    a, b = _harmonics(_pipe()), _harmonics(_pipe(quint=1.0))
    assert b[2] / b[0] == pytest.approx(4.0 * a[2] / a[0], rel=1e-3)
    assert np.sum(b ** 2) == pytest.approx(np.sum(a ** 2), rel=1e-3)


def test_nasal_lifts_harmonics_around_1200_hz():
    a, b = _harmonics(_pipe()), _harmonics(_pipe(nasal=1.0))
    assert b[4] / b[0] > 2.0 * a[4] / a[0]  # 5 x 261.6 Hz
    assert np.sum(b ** 2) == pytest.approx(np.sum(a ** 2), rel=1e-3)


def _reed_bins(monkeypatch, upper_db, note=36, freq=65.41):
    import dataclasses
    from sound.synth import voicing
    base = VOICINGS["reed"]
    monkeypatch.setitem(voicing.VOICINGS, "reed", dataclasses.replace(
        base, params=dataclasses.replace(base.params, upper_db=upper_db)))
    data = build(voice_type="reed", note=note, freq=freq)
    return data, np.fft.rfft(data.tables, axis=1).sum(axis=0)


def test_upper_db_adds_harmonics_above_32_and_keeps_the_lower_ones(monkeypatch):
    from sound.synth import balance
    monkeypatch.setattr(balance, "harmonic_db", lambda f: 0.0)  # about upper_db only
    monkeypatch.setattr(balance, "reinforce", lambda amps, f0: list(amps))
    plain, a = _reed_bins(monkeypatch, None)
    full, b = _reed_bins(monkeypatch, 0.0)
    assert np.abs(a[33:]).max() < 1e-3 * np.abs(a).max()
    assert np.abs(b[33:129]).min() > 0 and np.abs(b[129:]).max() < 1e-3 * np.abs(b).max()
    np.testing.assert_allclose(b[2:33] / b[1], a[2:33] / a[1], rtol=1e-4)  # same ratios and phases
    assert np.sum(full.tables.sum(axis=0) ** 2) == pytest.approx(np.sum(plain.tables.sum(axis=0) ** 2), rel=1e-4)
    assert np.array_equal(plain.statics, full.statics)


def test_upper_db_scales_the_new_harmonics(monkeypatch):
    _, a = _reed_bins(monkeypatch, 0.0)
    _, b = _reed_bins(monkeypatch, -20.0)
    np.testing.assert_allclose(np.abs(b[33:129] / b[1]), 0.1 * np.abs(a[33:129] / a[1]), rtol=1e-4)


def test_upper_harmonics_stop_below_nyquist(monkeypatch):
    _, bins = _reed_bins(monkeypatch, 0.0, note=84, freq=1046.5)
    assert np.abs(bins[int(0.45 * 48000 / 1046.5) + 1:]).max() < 1e-3 * np.abs(bins).max()


def test_only_reeds_have_harmonics_above_32():
    assert {t for t, v in VOICINGS.items() if v.params.upper_db is not None} == {"reed"}


def _amplitudes(data):
    """Harmonic amplitudes of a built pipe (the bands do not overlap)."""
    spectrum = np.abs(np.fft.rfft(data.tables.astype(np.float64), axis=1)).sum(axis=0)
    return spectrum[1:] * 2.0 / L.TABLE_LEN


def _correction(harmonic=None, db=0.0):
    row = [0.0] * 32
    if harmonic is None:
        row = [db] * 32
    else:
        row[harmonic - 1] = db
    return tuple(tuple(row) for _ in range(6))


def _corrected(correction, **kwargs):
    args = {"voice": 7, "voice_type": "principal", "note": 60, "freq": 261.63,
            "rank": 0, "gain": 1.0, "sr": 48000, **kwargs}
    return build_pipe_data(args["voice"], args["voice_type"], args["note"], args["freq"],
                           args["rank"], args["gain"], args["sr"], correction=correction)


def test_zero_correction_leaves_tables_bit_identical():
    for voice_type in TYPES:
        plain = build(voice_type=voice_type)
        flat = _corrected(_correction(db=0.0), voice_type=voice_type)
        assert np.array_equal(plain.tables, flat.tables)
        assert np.array_equal(plain.statics, flat.statics)


def test_correction_changes_one_harmonic_by_its_db():
    plain = _amplitudes(build())
    fitted = _amplitudes(_corrected(_correction(3, 6.0)))
    assert fitted[2] / plain[2] == pytest.approx(10 ** (6 / 20), rel=1e-4)
    assert fitted[0] == pytest.approx(plain[0], rel=1e-4)
    assert fitted[1] == pytest.approx(plain[1], rel=1e-4)


def test_level_correction_survives_normalisation():
    plain, quiet = build(), _corrected(_correction(db=-12.0))
    ratio = np.sqrt(np.mean(quiet.tables ** 2) / np.mean(plain.tables ** 2))
    assert ratio == pytest.approx(10 ** (-12 / 20), rel=1e-4)


def test_mixture_rank_uses_the_key_harmonic():
    kwargs = {"voice_type": "mixture", "rank": 4, "freq": 1046.5}
    plain = _amplitudes(_corrected(None, **kwargs))
    fitted = _amplitudes(_corrected(_correction(8, 6.0), **kwargs))
    assert fitted[1] / plain[1] == pytest.approx(10 ** (6 / 20), rel=1e-4)
    assert fitted[0] == pytest.approx(plain[0], rel=1e-4)


def test_harmonics_above_32_take_the_mean_of_the_top_eight():
    row = [0.0] * 24 + [-12.0] * 8
    correction = tuple(tuple(row) for _ in range(6))
    plain = _amplitudes(build(voice_type="reed", freq=65.4, note=36))
    fitted = _amplitudes(_corrected(correction, voice_type="reed", freq=65.4, note=36))
    assert fitted[39] / plain[39] == pytest.approx(10 ** (-12 / 20), rel=1e-4)


@pytest.mark.parametrize("voice_type", TYPES)
def test_harmonic_amplitudes_matches_the_tables(voice_type):
    amps = harmonic_amplitudes(7, voice_type, 60, 261.63, 0, 1.0, 48000)
    np.testing.assert_allclose(_amplitudes(build(voice_type=voice_type))[:len(amps)], amps,
                               rtol=1e-4, atol=1e-7)
