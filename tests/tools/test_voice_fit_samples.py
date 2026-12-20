import numpy as np
import pytest

from tools.voice_fit.samples import Sample, discover, load_sample, split_octaves
from voicelib.wav import write_wav24

RATE = 48000


def tone(freq, seconds, harmonics=(1.0, 0.5, 0.25)):
    t = np.arange(int(seconds * RATE)) / RATE
    return 0.3 * sum(a * np.sin(2 * np.pi * freq * (k + 1) * t) for k, a in enumerate(harmonics))


def write(path, x, loops=()):
    write_wav24(path, np.stack([x, x], axis=1), RATE, loops=loops)


def test_loop_defines_steady_part(tmp_path):
    p = tmp_path / "060.wav"
    write(p, tone(261.63, 2.0), loops=((20000, 60000),))
    s = load_sample(p, "principal")
    assert s.steady == slice(20000, 60000)
    assert s.f0 == pytest.approx(261.63, rel=0.002)
    assert s.warnings == ()
    assert s.attack == slice(0, int(0.3 * RATE))


def test_no_loop_falls_back_to_envelope(tmp_path):
    n = int(2.0 * RATE)
    env = np.minimum(1.0, np.minimum(np.arange(n) / (0.3 * RATE), (n - np.arange(n)) / (0.3 * RATE)))
    p = tmp_path / "060.wav"
    write(p, tone(261.63, 2.0) * env)
    s = load_sample(p, "principal")
    assert 0.15 * RATE < s.steady.start < 0.4 * RATE
    assert 1.6 * RATE < s.steady.stop < 1.85 * RATE
    assert any("loop" in w for w in s.warnings)


def test_f0_mismatch_warns(tmp_path):
    p = tmp_path / "060.wav"
    write(p, tone(330.0, 2.0, harmonics=(1.0, 0.3)), loops=((10000, 70000),))
    s = load_sample(p, "principal")
    assert any("cents" in w for w in s.warnings)
    assert s.f0 == pytest.approx(330.0, rel=0.01)
    assert s.named_f0 == pytest.approx(261.63, rel=0.001)


def test_short_loop_falls_back_to_envelope(tmp_path):
    p = tmp_path / "060.wav"
    write(p, tone(261.63, 1.0), loops=((20000, 20100),))
    s = load_sample(p, "principal")
    assert s.steady.stop - s.steady.start > 10000
    assert any("too short" in w for w in s.warnings)


def test_short_steady_part_rejected(tmp_path):
    p = tmp_path / "060.wav"
    write(p, tone(261.63, 0.02), loops=((20, 100),))
    with pytest.raises(ValueError, match="steady"):
        load_sample(p, "principal")


def test_discover_sorts_by_note_and_skips_other_files(tmp_path):
    (tmp_path / "reed").mkdir()
    for name in ("061-c#.wav", "036-c.wav", "notes.txt", "x.wav"):
        (tmp_path / "reed" / name).write_bytes(b"")
    assert [p.name for p in discover(tmp_path, "reed")] == ["036-c.wav", "061-c#.wav"]


def make(midi):
    return Sample("reed", midi, None, RATE, np.zeros(1), slice(0, 1), slice(0, 1), 100.0, 100.0, ())


def test_split_octaves_holds_out_whole_octaves():
    samples = [make(m) for m in (36, 47, 48, 60, 71, 72, 83, 84)]
    train, held = split_octaves(samples)
    assert [s.midi for s in held] == [36, 47, 72, 83]
    assert [s.midi for s in train] == [48, 60, 71, 84]
