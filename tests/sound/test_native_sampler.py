"""Engine.add_sample: file ranges to sample sources, GIL-free."""
import math
import threading

import numpy as np
import pytest

from tests.voicelib.builders import write_wav
from voicelib import read_wav_info

SR = 48000


def _round_up_4k(n):
    return (n + 4095) // 4096 * 4096


def _fmt(info):
    return (info.data_offset, info.channels, info.bits, info.format_tag == 3,
            info.block_align, info.frames)


def _spec(info, path, **over):
    spec = {
        "attack_path": str(path), "attack_format": _fmt(info),
        "attack_start": 0, "attack_end": info.frames,
        "loop_start": 0, "loop_end": info.frames, "loop_xfade": 0,
        "release_path": None, "release_format": None,
        "release_start": 0, "release_end": 0,
        "release_rate_mul": 1.0, "release_xfade_ms": 0.0,
        "period": None, "storage_bits": 16, "lock": False, "short_releases": [],
        "loops": [],
    }
    spec.update(over)
    return spec


def _sine_wav(tmp_path, name="a.wav", frames=SR, hz=440.0, channels=1, bits=24):
    samples = [0.5 * math.sin(2 * math.pi * hz * i / SR) for i in range(frames)]
    if channels == 2:
        samples = [(s, s) for s in samples]
    path = write_wav(tmp_path / name, samples, sample_rate=SR, bits=bits, channels=channels)
    return path, read_wav_info(path)


def _engine(native):
    return native.Engine(SR, 64, threads=1, seed=1)


def test_constants(native):
    from sound.native import REQUIRED_API_VERSION
    assert native.SAMPLE_STORAGE_BITS == (16, 24)
    assert native.API_VERSION == REQUIRED_API_VERSION


def test_add_sample_plays_the_file_pitch(native, tmp_path):
    path, info = _sine_wav(tmp_path)
    engine = _engine(native)
    sid, size, locked, code = engine.add_sample(_spec(info, path, loop_end=44000, storage_bits=24))
    engine.start(1, sid, 0, 1.0, 1.0)
    out = np.zeros((SR, 2), np.float32)
    engine.render(out)
    spectrum = np.abs(np.fft.rfft(out[:, 0] * np.hanning(SR)))
    assert abs(int(np.argmax(spectrum)) - 440) <= 1
    assert np.array_equal(out[:, 0], out[:, 1])
    engine.close()


def test_release_limit_ends_the_recorded_release(native, tmp_path):
    path, info = _sine_wav(tmp_path)
    spec = _spec(info, path, release_path=str(path), release_format=_fmt(info),
                 release_end=info.frames)
    engine = _engine(native)
    sid, *_ = engine.add_sample(spec)
    engine.start(1, sid, 0, 1.0, 0.5, 0.0, 100.0)
    engine.start(2, sid, 0, 1.0, 0.5, release_limit_ms=0.0)
    engine.start(3, sid, 0, 1.0, 0.5)
    engine.render(np.zeros((512, 2), np.float32))
    engine.set_release_limit(3, 200.0)
    engine.release_all()
    active = []
    for _ in range(3):
        engine.render(np.zeros((5000, 2), np.float32))
        active.append(engine.stats().active)
    assert active == [2, 1, 1]
    engine.close()


def test_a_short_key_takes_the_short_release(native, tmp_path):
    path, info = _sine_wav(tmp_path)
    brief, binfo = _sine_wav(tmp_path, "short.wav", frames=2400)
    short = {"max_hold_ms": 150, "path": str(brief), "format": _fmt(binfo),
             "start": 0, "end": 2400, "rate_mul": 1.0, "xfade_ms": 0.0}
    spec = _spec(info, path, release_path=str(path), release_format=_fmt(info),
                 release_end=info.frames, short_releases=[short])
    engine = _engine(native)
    sid, size, *_ = engine.add_sample(spec)
    assert size == _round_up_4k((1 + SR + 3 + 1 + SR + 3 + 1 + 2400 + 3) * 2 + 8)
    active = []
    for held in (4800, SR // 2):
        engine.start(held, sid, 0, 1.0, 0.5)
        engine.render(np.zeros((held, 2), np.float32))
        engine.release(held)
        engine.render(np.zeros((5000, 2), np.float32))
        active.append(engine.stats().active)
        engine.release_all()
        engine.render(np.zeros((2 * SR, 2), np.float32))
    assert active == [0, 1]
    engine.close()


def test_bytes_match_the_layout(native, tmp_path):
    attack, ainfo = _sine_wav(tmp_path, "a.wav", frames=1000, channels=2, bits=16)
    release, rinfo = _sine_wav(tmp_path, "r.wav", frames=500, channels=2, bits=16)
    engine = _engine(native)
    for bits, width in ((16, 2), (24, 3)):
        spec = _spec(ainfo, attack, loop_start=None, loop_end=None, storage_bits=bits,
                     release_path=str(release), release_format=_fmt(rinfo), release_end=500)
        _, size, _, _ = engine.add_sample(spec)
        assert size == _round_up_4k((1 + 1000 + 3 + 1 + 500 + 3) * 2 * width + 8)
    engine.close()


def test_add_sample_releases_the_gil(native, tmp_path):
    big = write_wav(tmp_path / "big.wav", [(0.0, 0.0)] * (SR * 40), sample_rate=SR,
                    bits=24, channels=2)
    binfo = read_wav_info(big)
    engine = _engine(native)
    counts = {"n": 0, "stop": False}

    def count():
        while not counts["stop"]:
            counts["n"] += 1

    thread = threading.Thread(target=count)
    thread.start()
    before = counts["n"]
    for _ in range(8):
        engine.add_sample(_spec(binfo, big, loop_start=None, loop_end=None))
    counts["stop"] = True
    thread.join()
    assert counts["n"] - before > 1000
    engine.close()


def test_bad_spec_raises_value_error(native, tmp_path):
    path, info = _sine_wav(tmp_path, frames=1000)
    engine = _engine(native)
    with pytest.raises(ValueError):
        engine.add_sample(_spec(info, path, loop_start=500, loop_end=400))
    with pytest.raises(ValueError):
        engine.add_sample(_spec(info, path, storage_bits=20))
    bad = list(_fmt(info))
    bad[1] = 0
    with pytest.raises(ValueError):
        engine.add_sample(_spec(info, path, attack_format=tuple(bad)))
    with pytest.raises(ValueError):
        engine.add_sample(_spec(info, path, loop_start=0, loop_end=5000))
    engine.close()


def test_missing_file_raises_os_error(native, tmp_path):
    path, info = _sine_wav(tmp_path, frames=1000)
    engine = _engine(native)
    with pytest.raises(OSError):
        engine.add_sample(_spec(info, tmp_path / "nope.wav"))
    engine.close()


def test_lock_failure_is_reported_not_raised(native, tmp_path):
    path, info = _sine_wav(tmp_path, frames=1000)
    engine = _engine(native)
    native._force_lock_failure(1453)
    try:
        sid, size, locked, code = engine.add_sample(_spec(info, path, lock=True))
    finally:
        native._force_lock_failure(None)
    assert (locked, code) == (False, 1453) and sid >= 0
    engine.close()


def test_locked_bytes_return_after_remove_and_flush(native, tmp_path):
    path, info = _sine_wav(tmp_path, frames=20000)
    engine = _engine(native)
    before = native.locked_bytes()
    sid, size, locked, code = engine.add_sample(_spec(info, path, lock=True))
    if not locked:
        engine.close()
        pytest.skip(f"cannot lock memory here (code {code})")
    assert native.locked_bytes() == before + size
    engine.remove_source(sid)
    engine.render(np.zeros((64, 2), np.float32))
    engine.flush()
    assert native.locked_bytes() == before
    engine.close()


def test_several_loops_load_and_keep_playing(native, tmp_path):
    path, info = _sine_wav(tmp_path)
    engine = _engine(native)
    sid, *_ = engine.add_sample(_spec(info, path, loop_start=4800, loop_end=43200,
                                      loops=[(4800, 43200, 100), (9600, 33600, 100)]))
    engine.start(1, sid, 0, 1.0, 0.5)
    for _ in range(4):
        engine.render(np.zeros((SR, 2), np.float32))
        assert engine.stats().active == 1
    engine.close()
    with pytest.raises(ValueError):
        _engine(native).add_sample(_spec(info, path, loops=[(0, 100, 0), (0, SR + 1, 0)]))
