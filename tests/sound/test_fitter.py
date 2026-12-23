"""The fit: correction, volume, noise and attack from recordings of known content."""
import pickle
from fractions import Fraction

import numpy as np
import pytest

from sound.fit.fitter import fit
from sound.fit.protocol import FitFailed, FitProgress, FitRequest, FitResult
from sound.native_mixer import DEFAULT_GAIN, NativeMixer
from sound.sample_pitch import SAMPLER_GAIN_DB, layer_gain
from sound.sampler_voice import SampledPipe
from sound.samples import SourceRef, plan_voice
from sound.sources import Layer
from sound.synth.params import live_block
from sound.synth.pipe import SynthPipe, harmonic_amplitudes
from sound.tuning import EQUAL_440
from tests.sound.fit_fixtures import hz, make_library

LEVEL = 10 ** (SAMPLER_GAIN_DB / 20)
KEYS = tuple(range(36, 97, 4))


def _file_amps(key, db=None, voice_type="principal"):
    """What a recording must hold for the sampler to play the synth's own pipe, ``db`` apart."""
    amps = harmonic_amplitudes(1, voice_type, key, hz(key), 0, 1.0, 48000, jitter=False)
    if db is not None:
        amps = amps * 10 ** (np.asarray(db) / 20)
    return amps * DEFAULT_GAIN / LEVEL


def _request(tmp_path, amps_by_key, voice_type="principal", footage="8", choruses=0, **lib):
    _library, rel = make_library(tmp_path, amps_by_key, voice_type=voice_type, **lib)
    return FitRequest(str(tmp_path), rel, voice_type, footage, choruses)


def test_messages_are_picklable():
    result = FitResult(tuple((0.0,) * 32 for _ in range(6)), 0.0, 0.5, 1.0, (36,), (48,), 0, ())
    for message in (FitRequest("r", "a/b.voice", "flute", None, 0), FitProgress(1, 2),
                    result, FitFailed("no")):
        assert pickle.loads(pickle.dumps(message)) == message


def test_recovers_a_known_correction(tmp_path, native):
    known = np.full(32, -6.0)
    known[2] += 6.0
    known[4] -= 9.0
    request = _request(tmp_path, {k: _file_amps(k, known) for k in KEYS})
    seen = []
    result = fit(request, progress=lambda d, t: seen.append((d, t)))
    levels = []
    for k in KEYS:
        model = _file_amps(k)
        levels.append(10 * np.log10(np.sum((model * 10 ** (known / 20)) ** 2) / np.sum(model ** 2)))
    assert result.volume_db == pytest.approx(np.median(levels), abs=0.7)
    for row in result.correction:
        total = np.array(row[:8]) + result.volume_db
        assert np.abs(total - known[:8]).max() < 1.0
    assert result.measured_knots == (36, 48, 60, 72, 84, 96) and result.filled_knots == ()
    assert seen[-1][0] == seen[-1][1]
    assert [d for d, _t in seen] == sorted(d for d, _t in seen)


def _rms(engine, mixer, key, pipe, gain):
    mixer.note_on(key, pipe, gain)
    out = np.zeros((48000 * 3 // 2, 2), np.float32)
    for start in range(0, len(out), 480):
        engine.render(out[start:start + 480])
        engine.flush()
    mixer.note_off(key)
    for _ in range(200):
        engine.render(np.zeros((480, 2), np.float32))
        engine.flush()
    return float(np.sqrt(np.mean(out[24000:].astype(np.float64) ** 2)))


def test_sampler_and_synth_play_at_the_same_level(tmp_path, native):
    """The fitter's conversion: a recording of `amp x DEFAULT_GAIN / LEVEL` sounds like
    a synth pipe of `amp`."""
    amps = harmonic_amplitudes(1, "principal", 60, hz(60), 0, 1.0, 48000)
    library, rel = make_library(tmp_path, {60: amps * DEFAULT_GAIN / LEVEL})
    plan = plan_voice(library.load_voice(rel), rel, library, 24)
    spec = plan.keys[60][0].spec
    engine = native.Engine(48000, 64, threads=1, seed=1)
    try:
        mixer = NativeMixer(engine, 48000, 64)
        mixer.set_param_block(1, live_block("principal", {"noise": 0.0}), False)
        synth = SynthPipe(1, "principal", Fraction(8), 60, EQUAL_440, 48000, 4)
        source = engine.add_sample(spec.to_native(False))[0]
        sample = SampledPipe(60, (Layer(("sample", source), lambda: SourceRef(source), 1.0,
                                        layer_gain(0.0, 0.0), 0.0),))
        a = _rms(engine, mixer, ("K", 1, 60), synth, DEFAULT_GAIN)
        b = _rms(engine, mixer, ("K", 2, 60), sample, sample.mixer_gain)
    finally:
        engine.close()
    assert 20 * np.log10(b / a) == pytest.approx(0.0, abs=0.5)


def test_missing_registers_are_filled_from_neighbours(tmp_path, native):
    request = _request(tmp_path, {k: _file_amps(k) for k in (60, 64, 68, 72)})
    result = fit(request)
    assert result.measured_knots == (60, 72)
    assert result.filled_knots == (36, 48, 84, 96)
    c = result.correction
    assert c[0] == c[1] == c[2] and c[5] == c[4] == c[3]


@pytest.mark.parametrize("noise", [0.0, 0.05])
def test_silent_or_noise_only_recording_fails(tmp_path, native, noise):
    request = _request(tmp_path, {60: (0.0,), 62: (0.0,)}, noise=noise)
    with pytest.raises(ValueError, match="tone"):
        fit(request)


def test_a_library_voice_without_recordings_fails(tmp_path, native):
    request = _request(tmp_path, {60: (0.1,)}, generated=(60,))
    with pytest.raises(ValueError, match="recording"):
        fit(request)


def test_a_broken_library_path_fails_with_a_message(tmp_path):
    with pytest.raises(ValueError):
        fit(FitRequest(str(tmp_path), "nope/x.voice", "principal", "8", 0))


def test_result_is_finite_for_high_keys(tmp_path, native):
    request = _request(tmp_path, {k: (0.1, 0.05, 0.02) for k in (84, 90, 96)}, footage="2")
    result = fit(request)
    assert np.isfinite(np.array(result.correction)).all()
    assert np.isfinite([result.volume_db, result.noise, result.attack]).all()
    assert np.abs(np.array(result.correction)).max() <= 24.0
    assert -24.0 <= result.volume_db <= 6.0


def test_correction_is_limited_and_counted(tmp_path, native):
    boost = np.zeros(32)
    boost[1] = 40.0
    base = lambda k: _file_amps(k, np.where(np.arange(32) == 1, 0.0, -20.0))
    request = _request(tmp_path, {k: base(k) * 10 ** (boost / 20) for k in (60, 64)})
    result = fit(request)
    assert max(max(row) for row in result.correction) == 24.0
    assert result.limited > 0


def test_noise_rises_with_recorded_noise(tmp_path, native):
    amps = {k: _file_amps(k) for k in (48, 60, 72)}
    clean = fit(_request(tmp_path / "a", amps))
    noisy = fit(_request(tmp_path / "b", amps, noise=0.01))
    assert 0.0 <= clean.noise < noisy.noise <= 1.0


def test_attack_follows_the_recording(tmp_path, native):
    amps = {60: _file_amps(60)}
    sharp = fit(_request(tmp_path / "a", amps))
    soft = fit(_request(tmp_path / "b", amps, fade_s=0.3))
    assert 0.25 <= sharp.attack < soft.attack <= 4.0


def test_mixture_fit_uses_key_harmonics(tmp_path, native):
    request = _request(tmp_path, {k: (0.02, 0.05, 0.03, 0.04, 0.0, 0.02, 0.0, 0.02)
                                  for k in (48, 60, 72)},
                       voice_type="mixture", footage="2", choruses=4)
    result = fit(request)
    assert len(result.correction) == 6 and len(result.correction[0]) == 32
    assert np.isfinite(np.array(result.correction)).all()


@pytest.mark.parametrize("seconds", [0.4, 0.7, 1.7])
def test_noise_only_on_every_key_fails(tmp_path, native, seconds):
    """0.2 to 1.5 s of independent white noise per key: no key holds a tone."""
    request = _request(tmp_path, {k: (0.0,) for k in range(36, 97)}, noise=0.05,
                       seconds=seconds)
    with pytest.raises(ValueError, match="tone"):
        fit(request)


def test_mixture_recorded_off_its_slot_is_read_at_its_own_pitch(tmp_path, native):
    amps = {k: (0.02, 0.05, 0.03, 0.04, 0.0, 0.02, 0.0, 0.02) for k in (48, 60, 72)}
    kwargs = dict(voice_type="mixture", footage="2", choruses=4)
    on = fit(_request(tmp_path / "a", amps, **kwargs))
    off = fit(_request(tmp_path / "b", amps, f0_by_key={k: hz(k + 1) for k in amps}, **kwargs))
    assert np.abs(np.array(on.correction)[:, :8] - np.array(off.correction)[:, :8]).max() < 1.5
    assert off.volume_db == pytest.approx(on.volume_db, abs=0.7)


def test_mixture_keeps_its_noise(tmp_path, native):
    """The ranks of a mixture fall between the key's harmonics: that is not breath."""
    amps = {k: (0.02, 0.05, 0.03, 0.04) for k in (48, 60, 72)}
    _library, rel = make_library(tmp_path, amps, voice_type="mixture", footage="2", noise=0.01)
    result = fit(FitRequest(str(tmp_path), rel, "mixture", "2", 4, noise=0.3))
    assert result.noise == 0.3
