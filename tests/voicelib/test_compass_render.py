from dataclasses import replace

import numpy as np
import pytest

from tests.voicelib.compass_lib import FOLDER, SR, VOICE, hz, make_voice_library
from tests.voicelib.synth_pipes import pipe
from voicelib.compass.dsp import ALGORITHM_VERSION, ShiftParams, octave_shift
from voicelib.compass.render import (content_hash, level_slope, rebuild_loop, render_layer,
                                     sustain_db)
from voicelib.voicefile import HoldRelease
from voicelib.wav import read_frames, read_wav_info, write_wav24


def source_layer(library):
    return library.load_voice(VOICE).keys[0].layers[0]  # key 66


def test_write_wav24_reads_back_with_plan3_reader(tmp_path):
    x = np.random.default_rng(0).uniform(-0.5, 0.5, (1000, 2))
    path = tmp_path / "a.wav"
    write_wav24(path, x, 44100, loops=((100, 900),), unity_note=61)
    info = read_wav_info(path)
    assert (info.channels, info.sample_rate, info.bits, info.frames) == (2, 44100, 24, 1000)
    assert [(l.start, l.end) for l in info.loops] == [(100, 900)]
    assert info.unity_note == 61
    assert np.max(np.abs(read_frames(path, info, 0, 1000) - x)) < 2e-7


def test_level_slope_fit_and_clamp():
    assert level_slope({k: -0.3 * k for k in range(60, 90)}) == pytest.approx(-0.3)
    assert level_slope({k: -5.0 * k for k in range(60, 90)}) == -1.0
    assert level_slope({k: 5.0 * k for k in range(60, 90)}) == 0.5
    assert level_slope({60: 0.0, 61: 1.0}) == 0.0
    # only the top 12 keys count
    levels = {k: (0.0 if k < 80 else -0.5 * k) for k in range(60, 92)}
    assert level_slope(levels) == pytest.approx(-0.5)


def test_rebuilt_loop_is_seamless():
    frames, (start, end) = pipe(81, seconds=2.0)
    y = octave_shift(frames, SR, hz(81), 1)
    period = SR / hz(93)
    out, (s, e) = rebuild_loop(y, (start, end), period, SR)
    count = (e - s) / period
    assert abs(count - round(count)) / count < 0.005
    mono = out[:, 0]
    jump = mono[s] - mono[e - 1]
    typical = np.sqrt(np.median(np.diff(mono[s + 2000:e - 4000]) ** 2))
    assert abs(jump) < 2 * np.sqrt(np.mean(np.diff(mono[s + 2000:e - 4000]) ** 2)) + 1e-12
    assert typical > 0


def test_loop_never_exceeds_the_written_range():
    frames, (start, end) = pipe(81, seconds=2.0)
    y = octave_shift(frames, SR, hz(81), 1)[:end + 50]  # almost no tail
    out, (s, e) = rebuild_loop(y, (start, end), SR / hz(93), SR)
    assert e <= len(y) and len(out) == e and s < e


def test_render_layer_writes_files_and_layer(tmp_library, tmp_path):
    library = make_voice_library(tmp_path / "lib")
    src = source_layer(library)
    r = render_layer(library, FOLDER, "principal", src, 78, 1, 0.0, ShiftParams())
    layer = r.layer
    assert layer.generated and layer.bits == 24 and not layer.float_samples
    assert layer.sounding_note == 78 and layer.pitch_hz == pytest.approx(src.pitch_hz * 2)
    assert layer.pitch_source == src.pitch_source
    assert layer.tuning_deviation_cents == src.tuning_deviation_cents
    assert layer.attack.file.startswith("audio/generated/principal/78-")
    assert layer.release.file.endswith("-rel.wav")
    assert layer.attack.start == 0 and layer.attack.loop_crossfade_ms is None
    s, e = layer.attack.loop
    assert layer.attack.end == e == len(read_frames(
        library.root / FOLDER / layer.attack.file,
        read_wav_info(library.root / FOLDER / layer.attack.file), 0, 10 ** 9))
    for file in r.files:
        assert (library.root / FOLDER / file).is_file()
    assert (layer.sample_rate, layer.channels) == (SR, 2)


def _generated_db(library, layer):
    path = library.root / FOLDER / layer.attack.file
    info = read_wav_info(path)
    return sustain_db(read_frames(path, info, 0, info.frames), layer.attack.loop)


def _source_db(library, src):
    path = library.root / FOLDER / src.attack.file
    info = read_wav_info(path)
    return sustain_db(read_frames(path, info, 0, src.attack.loop[1]), src.attack.loop)


def test_generated_layer_has_one_release(tmp_path):
    library = make_voice_library(tmp_path / "lib")
    src = source_layer(library)
    src = replace(src, releases_by_hold=(HoldRelease(150, src.release),))
    r = render_layer(library, FOLDER, "principal", src, 78, 1, 0.0, ShiftParams())
    assert r.layer.releases_by_hold == ()


def test_level_matches_target(tmp_path):
    library = make_voice_library(tmp_path / "lib")
    src = source_layer(library)
    for level in (0.0, -3.0):
        r = render_layer(library, FOLDER, "principal", src, 78, 1, level, ShiftParams())
        assert _generated_db(library, r.layer) == pytest.approx(
            _source_db(library, src) + level, abs=0.2)


def test_peak_limit_adds_a_note(tmp_path):
    library = make_voice_library(tmp_path / "lib")
    src = source_layer(library)
    r = render_layer(library, FOLDER, "principal", src, 78, 1, 50.0, ShiftParams())
    assert any("level lowered" in n for n in r.notes)
    path = library.root / FOLDER / r.layer.attack.file
    data = read_frames(path, read_wav_info(path), 0, 10 ** 9)
    assert np.abs(data).max() <= 10 ** (-0.1 / 20) + 1e-6


def test_shared_attack_release_file(tmp_path):
    library = make_voice_library(tmp_path / "lib", shared_release=True)
    src = source_layer(library)
    assert src.release.file == src.attack.file
    r = render_layer(library, FOLDER, "principal", src, 78, 1, 0.0, ShiftParams())
    assert r.layer.release.file != r.layer.attack.file and r.layer.release.file.endswith("-rel.wav")
    assert (library.root / FOLDER / r.layer.release.file).is_file()


def test_hash_changes_with_params_and_algorithm(tmp_path, monkeypatch):
    library = make_voice_library(tmp_path / "lib")
    src = source_layer(library)
    base = content_hash(src, 1, ShiftParams(), 0.0)
    assert base == content_hash(src, 1, ShiftParams(), 0.0)
    assert base != content_hash(src, 1, ShiftParams(envelope_strength=0.5), 0.0)
    assert base != content_hash(src, 2, ShiftParams(), 0.0)
    assert base != content_hash(src, 1, ShiftParams(), -1.0)
    monkeypatch.setattr("voicelib.compass.render.ALGORITHM_VERSION", ALGORITHM_VERSION + 1)
    assert base != content_hash(src, 1, ShiftParams(), 0.0)
