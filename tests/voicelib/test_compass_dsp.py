import numpy as np

from tests.voicelib.synth_pipes import formant_envelope, pipe
from voicelib.compass.dsp import (ShiftParams, cepstral_envelope, frame_size, gain_curve,
                                  istft, octave_shift, stft)

SR = 48000


def hz(note):
    return 440.0 * 2 ** ((note - 69) / 12)


def harmonic_db(x, f0, sr, start, count=24000, top=8000.0):
    """dB of harmonics h*f0 below `top`, from a Hann-windowed FFT of the sustain."""
    seg = x[start:start + count] * np.hanning(count)
    spec = np.abs(np.fft.rfft(seg, count * 4)) / count
    bin_hz = sr / (count * 4)
    out = []
    h = 1
    while h * f0 < top:
        c = int(round(h * f0 / bin_hz))
        out.append(20 * np.log10(spec[c - 6:c + 7].max() + 1e-12))
        h += 1
    return np.array(out)


def measured_f0(x, f0, sr, start, count=24000):
    seg = x[start:start + count] * np.hanning(count)
    spec = np.abs(np.fft.rfft(seg, count * 8))
    bin_hz = sr / (count * 8)
    c = int(round(f0 / bin_hz))
    window = slice(c - 40, c + 41)
    k = c - 40 + int(np.argmax(spec[window]))
    a, b, d = np.log(spec[k - 1:k + 2] + 1e-18)
    return (k + 0.5 * (a - d) / (a - 2 * b + d)) * bin_hz


def test_frame_size():
    assert frame_size(48000) == 4096
    assert frame_size(44100) == 4096
    assert frame_size(96000) == 8192


def test_stft_istft_round_trip():
    x = np.random.default_rng(1).normal(size=20000)
    y = istft(stft(x, 4096, 1024), 4096, 1024, len(x))
    assert np.max(np.abs(x - y)) < 1e-9


def test_envelope_follows_formants():
    frames, _ = pipe(60)
    n = 4096
    mag = np.abs(stft(frames[:, 0], n, 1024)[60:100]).mean(axis=0)
    env = cepstral_envelope(mag, SR, hz(60))
    f = np.arange(len(env)) * SR / n
    sel = (f > 500) & (f < 8000)
    diff = 20 * np.log10(env[sel]) - formant_envelope(f[sel])
    assert np.max(np.abs(diff - np.median(diff))) < 3.0


def test_gain_curve_is_clamped_and_flat_below_the_fundamental():
    frames, _ = pipe(60)
    mag = np.abs(stft(frames[:, 0], 4096, 1024)[60:100]).mean(axis=0)
    env = cepstral_envelope(mag, SR, hz(60))
    p = ShiftParams()
    g = 20 * np.log10(gain_curve(env, SR, hz(60), 1, p))
    assert g.min() >= p.gain_floor_db - 1e-9 and g.max() <= p.gain_ceiling_db + 1e-9
    first = int(round(2 * hz(60) * 0.75 * 4096 / SR))
    assert np.allclose(g[:first], g[first])


def test_pitch_is_exactly_one_octave_up():
    frames, _ = pipe(69)
    for octaves, target in ((1, 880.0), (2, 1760.0)):
        y = octave_shift(frames, SR, 440.0, octaves)
        got = measured_f0(y[:, 0], target, SR, 40000)
        assert abs(1200 * np.log2(got / target)) < 1.0


def test_ground_truth_pipe_is_matched_within_2_db():
    src, _ = pipe(72)
    truth, _ = pipe(84)
    y = octave_shift(src, SR, hz(72), 1, ShiftParams(envelope_strength=1.0))  # full correction
    got = harmonic_db(y[:, 0], hz(84), SR, 40000)
    want = harmonic_db(truth[:, 0], hz(84), SR, 40000)
    assert np.mean(np.abs(got - want)) < 2.0
    naive = np.interp(np.arange(0, len(src), 2.0), np.arange(len(src)), src[:, 0])
    naive_db = harmonic_db(naive, hz(84), SR, 20000, count=12000)
    assert np.mean(np.abs(naive_db - want)) > 4.0


def _rise_and_fall(x, sr):
    w = int(0.005 * sr)
    env = np.sqrt(np.convolve(x ** 2, np.ones(w) / w, "same"))
    top = env[len(env) // 3:2 * len(env) // 3].mean()
    rise = np.argmax(env > 0.9 * top) - np.argmax(env > 0.1 * top)
    peak = len(env) * 2 // 3
    fall = np.argmax(env[peak:] < 0.1 * top)
    return rise / sr, fall / sr


def test_attack_and_release_durations_are_kept():
    src, _ = pipe(69)
    y = octave_shift(src, SR, 440.0, 1)
    a, b = _rise_and_fall(src[:, 0], SR), _rise_and_fall(y[:, 0], SR)
    assert abs(a[0] - b[0]) < 0.005 and abs(a[1] - b[1]) < 0.005


def test_no_spurious_energy_between_harmonics():
    src, _ = pipe(69)
    y = octave_shift(src, SR, 440.0, 1)[:, 0]
    count = 24000
    seg = y[40000:40000 + count] * np.hanning(count)
    spec = np.abs(np.fft.rfft(seg, count * 4)) ** 2
    bin_hz = SR / (count * 4)
    mask = np.ones(len(spec), bool)
    h = 1
    while h * 880 < SR / 2:
        c = int(round(h * 880 / bin_hz))
        mask[max(0, c - 3 * 4):c + 3 * 4 + 1] = False
        h += 1
    assert 10 * np.log10(spec[mask].sum() / spec.sum()) < -40


def test_stereo_phase_relation_is_kept():
    src, _ = pipe(69, stereo=True)
    y = octave_shift(src, SR, 440.0, 1)
    f = 880.0
    diffs = []
    for start in range(30000, 100000, 4800):
        seg = np.arange(4800)
        ref = np.exp(-2j * np.pi * f * (start + seg) / SR)
        a = (y[start:start + 4800, 0] * ref).sum()
        b = (y[start:start + 4800, 1] * ref).sum()
        diffs.append(np.angle(b / a))
    assert np.std(np.unwrap(diffs)) < 0.1


def test_deterministic():
    src, _ = pipe(69, seconds=1.5)
    assert np.array_equal(octave_shift(src, SR, 440.0, 1), octave_shift(src, SR, 440.0, 1))


def test_noise_like_input_does_not_blow_up():
    x = np.random.default_rng(3).normal(size=(30000, 1)) * 0.1
    y = octave_shift(x, SR, 440.0, 1)
    assert np.isfinite(y).all() and np.abs(y).max() <= 4 * np.abs(x).max()
