import wave

import numpy as np
import pytest

import tools.dev.render_synth as render_synth
from sound.native import NativeEngineUnavailable


def read(path):
    with wave.open(str(path), "rb") as f:
        meta = (f.getnchannels(), f.getsampwidth(), f.getframerate(), f.getnframes())
        raw = np.frombuffer(f.readframes(f.getnframes()), dtype=np.uint8).reshape(-1, 3)
    ints = (raw[:, 0].astype(np.int32) | raw[:, 1].astype(np.int32) << 8
            | raw[:, 2].astype(np.int32) << 16)
    ints = (ints ^ 0x800000) - 0x800000
    return meta, (ints / 8388607.0).reshape(-1, 2)


def rms(x):
    return float(np.sqrt(np.mean(x ** 2)))


def run(tmp_path, *extra):
    return render_synth.main(["--type", "principal", "--hold", "0.2", "--tail", "0.2",
                              "--out", str(tmp_path), *extra])


def test_single_notes_render_24_bit_stereo(native, tmp_path):
    assert run(tmp_path, "--notes", "48,60") == 0
    files = sorted(tmp_path.glob("*.wav"))
    assert len(files) == 2
    for f in files:
        (channels, width, rate, frames), audio = read(f)
        assert (channels, width, rate) == (2, 3, 48000)
        assert abs(frames - 0.4 * 48000) <= 512
        assert rms(audio) > 1e-4
    assert "voicing.py sha256" in (tmp_path / "index.txt").read_text(encoding="utf-8")


def test_vary_writes_one_file_per_value(native, tmp_path):
    assert run(tmp_path, "--notes", "60", "--vary", "brightness=0.2,0.8") == 0
    names = sorted(p.name for p in tmp_path.glob("*.wav"))
    assert len(names) == 2 and "brightness=0.2" in names[0] and "brightness=0.8" in names[1]
    index = (tmp_path / "index.txt").read_text(encoding="utf-8")
    assert "brightness=0.2" in index and "brightness=0.8" in index


def test_legacy_renders_the_old_tables(native, tmp_path):
    new, old = tmp_path / "new", tmp_path / "old"
    assert run(new, "--notes", "60", "--param", "width=0") == 0
    assert run(old, "--notes", "60", "--legacy") == 0
    _, a = read(next(new.glob("*.wav")))
    _, b = read(next(old.glob("*.wav")))
    assert rms(b) > 1e-4 and not np.allclose(a[:len(b)], b[:len(a)], atol=1e-3)


def test_swell_and_tremolo_options_reach_the_engine(native, tmp_path):
    open_dir, closed = tmp_path / "open", tmp_path / "closed"
    run(open_dir, "--notes", "60")
    run(closed, "--notes", "60", "--swell", "0")
    _, a = read(next(open_dir.glob("*.wav")))
    _, b = read(next(closed.glob("*.wav")))
    assert 20 * np.log10(rms(b) / rms(a)) == pytest.approx(-12, abs=1)  # default depth
    assert run(tmp_path / "trem", "--notes", "60", "--tremolo") == 0


def test_missing_native_module_exits_3(monkeypatch, tmp_path):
    def missing():
        raise NativeEngineUnavailable("not built")

    monkeypatch.setattr(render_synth, "load_native", missing)
    assert run(tmp_path) == 3


def test_bad_param_exits_2(tmp_path):
    assert run(tmp_path, "--param", "bogus=1") == 2
    assert run(tmp_path, "--param", "width=wide") == 2
    assert render_synth.main(["--type", "kazoo"]) == 2
