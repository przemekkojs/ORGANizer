import numpy as np

from tools.voice_fit import breaks
from tools.voice_fit.samples import Sample

RATE = 48000


def make_sample(midi, ranks, levels=None, key_hz=None):
    key = key_hz or 440.0 * 2.0 ** ((midi - 69) / 12.0)
    t = np.arange(RATE) / RATE
    levels = levels or [1.0] * len(ranks)
    x = sum(a * np.sin(2 * np.pi * key * r * t) for r, a in zip(ranks, levels))
    return Sample("mixture", midi, None, RATE, x, slice(0, RATE), slice(0, 0), key * 4, key * 4, ())


def test_map_shape_and_nan_above_taper():
    notes, m = breaks.strength_map([make_sample(36, (4, 6, 8), [1.0, 0.5, 0.25])])
    assert m.shape == (1, 32) and list(notes) == [36]
    assert abs(m[0, 3]) < 1.0 and abs(m[0, 5] + 6.0) < 1.5 and abs(m[0, 7] + 12.0) < 1.5
    key = 440.0 * 2.0 ** ((36 - 69) / 12.0)
    h_limit = int(0.4 * RATE / key)
    assert np.isnan(m[0, h_limit:]).all() or h_limit >= 32


def test_map_sorted_by_note_with_gaps():
    notes, m = breaks.strength_map([make_sample(n, (4, 6)) for n in (60, 36, 48)])
    assert list(notes) == [36, 48, 60] and m.shape == (3, 32)


SETS = [(4, 6, 8, 12), (3, 4, 6, 8), (2, 3, 4, 6), (1, 2, 3, 4)]


def fake_map(notes, starts, jitter=6.0, noise=2.0, seed=3, sets=SETS):
    """dB map rows: ranks at 0 dB, other harmonics -40 dB; starts = first note of each set."""
    rng = np.random.default_rng(seed)
    rows = []
    for n in notes:
        ranks = sets[max(i for i, s in enumerate(starts) if n >= s)]
        row = np.full(32, -40.0)
        for r in ranks:
            row[r - 1] = 0.0
        rows.append(row + rng.normal(0, noise, 32) + rng.uniform(-jitter, jitter))
    return np.array(rows)


def test_three_known_breaks_found():
    notes = np.arange(36, 94)
    segs = breaks.segment(notes, fake_map(notes, (36, 48, 60, 84)))
    assert len(segs) == 4
    for (first, _), want in zip(segs, (36, 48, 60, 84)):
        assert abs(first - want) <= 1


def test_no_break_gives_one_segment():
    notes = np.arange(36, 94)
    assert len(breaks.segment(notes, fake_map(notes, (36,)))) == 1


def test_gap_in_notes_uses_note_numbers():
    notes = np.array([n for n in range(36, 94) if n % 5 != 0])
    segs = breaks.segment(notes, fake_map(notes, (36, 60)))
    assert len(segs) == 2 and abs(segs[1][0] - 60) <= 2 and segs[0][0] == 36


def test_single_octave_one_segment():
    notes = np.arange(48, 60)
    assert breaks.segment(notes, fake_map(notes, (48,))) == [(48, 59)]


def test_min_len_respected():
    notes = np.arange(36, 94)
    segs = breaks.segment(notes, fake_map(notes, (36, 48, 60, 84)), min_len=10)
    assert all(b - a + 1 >= 10 for a, b in segs[:-1])


def test_ranks_exact_on_synthetic():
    notes = np.arange(36, 94)
    m = fake_map(notes, (36, 48, 60, 84))
    for (a, b), want in zip([(36, 47), (48, 59), (60, 83), (84, 93)], SETS):
        assert breaks.segment_ranks(notes, m, (a, b)) == want


def test_detect_on_audio_samples():
    starts = (36, 48, 60)
    sets = [(4, 6, 8, 12), (3, 4, 6, 8), (2, 3, 4, 6)]
    samples = []
    for n in range(36, 72):
        ranks = sets[max(i for i, s in enumerate(starts) if n >= s)]
        samples.append(make_sample(n, ranks, [1.0 / (1 + 0.1 * i) for i in range(4)]))
    segs = breaks.detect(samples)
    assert [s.ranks for s in segs] == sets
    assert [s.first for s in segs] == [36, 48, 60]


def test_breaks_patch_applies_and_roundtrips(tmp_path):
    import importlib.util
    import subprocess
    from pathlib import Path
    src = Path(breaks.render_synth.VOICING_FILE).with_name("mixture.py")
    work = tmp_path / "repo"
    (work / "sound" / "synth").mkdir(parents=True)
    copy = work / "sound" / "synth" / "mixture.py"
    copy.write_bytes(src.read_bytes())
    segs = [breaks.Segment(36, 47, (4, 6, 8, 12)), breaks.Segment(48, 59, (3, 4, 6, 8))]
    patch = breaks.write_breaks_patch(segs, tmp_path / "out", (4, 2), mixture_file=copy)
    subprocess.run(["git", "init", "-q"], cwd=work, check=True)
    subprocess.run(["git", "apply", "--ignore-whitespace", str(patch)], cwd=work, check=True)
    spec = importlib.util.spec_from_file_location("mixture_patched", copy)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.BREAKS[(4, 2)] == ((36, (4, 6, 8, 12)), (48, (3, 4, 6, 8)))
    assert (3, 4) in mod.BREAKS  # the recorded 2' layout is kept


def test_cli_help_lists_mixture_breaks():
    import subprocess
    import sys
    out = subprocess.run([sys.executable, "-m", "tools.voice_fit", "--help"], capture_output=True, text=True)
    assert "mixture-breaks" in out.stdout


def test_count_gives_exact_rank_count_and_merges_equal_neighbours():
    notes = np.arange(36, 94)
    m = fake_map(notes, (36, 48, 60, 84))
    for (a, b), want in zip([(36, 47), (48, 59)], SETS):
        assert len(breaks.segment_ranks(notes, m, (a, b), count=4)) == 4
    # a single set recorded over 3 octaves: one merged segment even with a forced count
    samples = [make_sample(n, (4, 6, 8, 12)) for n in range(36, 72)]
    assert len(breaks.detect(samples, count=4)) == 1


def test_snap_prefers_consecutive_run_over_comb_ambiguity():
    # the amplitudes NNLS gave on the real 36-47 profile: 16 beats 12 alone, the run still wins
    amps = {4: 1.0, 6: 0.73, 8: 0.69, 12: 0.51, 16: 0.63}
    assert breaks.snap_to_ladder(amps, 4) == (4, 6, 8, 12)


def test_snap_ignores_noise_rank_so_equal_segments_merge():
    # 78-83 of the real stop: h1 is noise (0.02), so the run is (2,3,4,6), not (1,2,3,4)
    amps = {1: 0.02, 2: 1.0, 3: 0.9, 4: 0.8, 6: 0.3}
    assert breaks.snap_to_ladder(amps, 4) == (2, 3, 4, 6)


def test_empty_samples_raise_a_clear_error():
    import pytest
    with pytest.raises(ValueError, match="no samples"):
        breaks.segment(np.array([], dtype=int), np.empty((0, 32)))
