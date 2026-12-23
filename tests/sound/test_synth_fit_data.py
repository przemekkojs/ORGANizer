from sound.synth.fit_data import (clean_correction, correction_at, key_harmonic_db, upper_db)

FLAT = tuple(tuple(0.0 for _ in range(32)) for _ in range(6))


def test_clean_correction_rejects_bad_shapes_and_clamps():
    assert clean_correction(None) is None
    assert clean_correction(FLAT[:5]) is None
    assert clean_correction([[0.0] * 31] * 6) is None
    assert clean_correction([[float("nan")] * 32] * 6) is None
    assert clean_correction([[True] * 32] * 6) is None
    assert clean_correction([[99.0] * 32] * 6)[0][0] == 24.0
    assert clean_correction([[-99.0] * 32] * 6)[0][0] == -24.0
    assert clean_correction([[1] * 32] * 6) == tuple((1.0,) * 32 for _ in range(6))


def test_correction_at_interpolates_between_knots():
    c = tuple(tuple(float(k) for _ in range(32)) for k in range(6))
    assert correction_at(c, 20)[0] == 0.0
    assert correction_at(c, 42)[0] == 0.5
    assert correction_at(c, 120)[0] == 5.0
    assert len(correction_at(c, 60)) == 32


def test_key_harmonic_db_and_upper_db():
    values = [float(n) for n in range(1, 33)]
    assert key_harmonic_db(values, 2) == 2.0
    assert key_harmonic_db(values, 4.5) == 4.5
    assert key_harmonic_db(values, 32) == 32.0
    assert key_harmonic_db(values, 33) == 0.0
    assert key_harmonic_db(values, 0.5) == 0.0
    assert upper_db(values) == 28.5
