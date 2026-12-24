import numpy as np
import pytest

from sound.fit.recording import read_notes
from tests.sound.fit_fixtures import make_library

AMPS = (0.4, 0.2, 0.1)
LEVEL = 10 ** (-12 / 20)  # the sampler's gain


def _db(a, b):
    return 20 * np.log10(np.asarray(a) / np.asarray(b))


def test_harmonics_are_read_at_the_sampler_level(tmp_path):
    library, rel = make_library(tmp_path / "a", {60: AMPS})
    notes, skipped = read_notes(library, rel, "principal")
    assert skipped == [] and [n.key for n in notes] == [60]
    assert np.abs(_db(notes[0].harmonics[:3], np.array(AMPS) * LEVEL)).max() < 0.3
    quiet = read_notes(*make_library(tmp_path / "b", {60: AMPS}, gain_db=-6.0), "principal")[0]
    assert _db(quiet[0].harmonics[0], notes[0].harmonics[0]) == pytest.approx(-6.0, abs=0.1)


def test_floor_lies_between_harmonics(tmp_path):
    clean = read_notes(*make_library(tmp_path / "a", {60: AMPS}), "principal")[0][0]
    noisy = read_notes(*make_library(tmp_path / "b", {60: AMPS}, noise=0.1), "principal")[0][0]
    assert 20 * clean.noise_ratio < noisy.noise_ratio < 1.0
    assert (noisy.floor > 0).all()
    assert (noisy.floor[:32] > clean.floor[:32]).all()
    assert clean.harmonics[0] > 100 * clean.floor[0]
    assert noisy.harmonics[31] < 2 * noisy.floor[31]  # nothing but noise there


def test_generated_and_unreadable_layers_are_skipped(tmp_path):
    library, rel = make_library(tmp_path, {60: AMPS, 61: AMPS, 62: AMPS}, generated=(61,))
    (tmp_path / "imp" / "audio" / "062.wav").write_bytes(b"not a wav")
    notes, skipped = read_notes(library, rel, "principal")
    assert [n.key for n in notes] == [60]
    assert any("61" in s for s in skipped) and any("62" in s for s in skipped)


def test_no_usable_recording_gives_no_notes(tmp_path):
    library, rel = make_library(tmp_path, {60: AMPS}, generated=(60,))
    assert read_notes(library, rel, "principal")[0] == []


def test_high_key_marks_harmonics_above_nyquist_as_nan(tmp_path):
    note = read_notes(*make_library(tmp_path, {96: AMPS}), "principal")[0][0]
    assert np.isfinite(note.harmonics[:11]).all()
    assert np.isnan(note.harmonics[11:]).all()


def test_layers_of_a_key_add_in_power(tmp_path):
    one = read_notes(*make_library(tmp_path / "a", {60: AMPS}), "principal")[0][0]
    two = read_notes(*make_library(tmp_path / "b", {60: AMPS}, layers=2), "principal")[0][0]
    assert _db(two.harmonics[0], one.harmonics[0]) == pytest.approx(3.01, abs=0.05)


def test_attack_time_follows_a_fade_in(tmp_path):
    sharp = read_notes(*make_library(tmp_path / "a", {60: AMPS}), "principal")[0][0]
    soft = read_notes(*make_library(tmp_path / "b", {60: AMPS}, fade_s=0.3), "principal")[0][0]
    assert sharp.attack_s < 0.05 < 0.2 < soft.attack_s < 0.35


def test_progress_counts_the_keys(tmp_path):
    library, rel = make_library(tmp_path, {60: AMPS, 62: AMPS})
    seen = []
    read_notes(library, rel, "principal", progress=lambda d, t: seen.append((d, t)))
    assert seen == [(1, 2), (2, 2)]


def test_a_silent_channel_does_not_count_as_noise(tmp_path):
    """Surround sets have stereo files with one side empty (dither only)."""
    library, rel = make_library(tmp_path, {60: AMPS}, silent_right=True)
    note = read_notes(library, rel, "principal")[0][0]
    assert note.noise_ratio < 0.001


def test_noise_far_from_the_synth_noise_band_is_not_counted(tmp_path):
    """Hiss near 15 kHz is not the breath the Noise slider makes."""
    hiss = lambda t: 0.05 * np.sin(2 * np.pi * 15000.0 * t)
    note = read_notes(*make_library(tmp_path, {60: AMPS}, extra=hiss), "principal")[0][0]
    assert note.noise_ratio < 0.001
