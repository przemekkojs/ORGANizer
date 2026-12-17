"""Octave pitch shift: peak-locked phase vocoder plus static cepstral envelope correction.

numpy only; imported only in the import worker process.
"""
from dataclasses import dataclass

import numpy as np

ALGORITHM_VERSION = 1


@dataclass(frozen=True)
class ShiftParams:
    envelope_strength: float = 0.75
    gain_floor_db: float = -24.0
    gain_ceiling_db: float = 6.0
    peak_floor_db: float = -70.0

    def key(self) -> str:
        return (f"s{self.envelope_strength};f{self.gain_floor_db};"
                f"c{self.gain_ceiling_db};p{self.peak_floor_db}")


def frame_size(sample_rate: int) -> int:
    size = 1
    while size < 0.085 * sample_rate:
        size *= 2
    return size


def _window(n: int) -> np.ndarray:
    return 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(n) / n)


def _frame_count(length: int, n: int, hop: int) -> int:
    return (length + 2 * n - n + hop - 1) // hop + 1


def stft(x: np.ndarray, n: int, hop: int) -> np.ndarray:
    m = _frame_count(len(x), n, hop)
    padded = np.zeros((m - 1) * hop + n)
    padded[n:n + len(x)] = x
    index = np.arange(n)[None, :] + hop * np.arange(m)[:, None]
    return np.fft.rfft(padded[index] * _window(n), axis=1)


def istft(spec: np.ndarray, n: int, hop: int, length: int) -> np.ndarray:
    m = spec.shape[0]
    window = _window(n)
    frames = np.fft.irfft(spec, n, axis=1) * window
    out = np.zeros((m - 1) * hop + n)
    norm = np.zeros_like(out)
    for t in range(m):
        out[t * hop:t * hop + n] += frames[t]
        norm[t * hop:t * hop + n] += window * window
    out /= np.maximum(norm, 1e-8)
    return out[n:n + length]


def cepstral_envelope(mag: np.ndarray, sample_rate: int, f0: float) -> np.ndarray:
    n = (len(mag) - 1) * 2
    # Peak-following: a running maximum over one harmonic spacing replaces the valleys
    # (leakage or noise) by the partial levels before the log is smoothed.
    span = max(1, int(round(f0 * n / sample_rate)))
    padded = np.pad(mag, (span, span), mode="edge")
    view = np.lib.stride_tricks.sliding_window_view(padded, 2 * span + 1)
    mag = view.max(axis=1)
    cepstrum = np.fft.irfft(np.log(np.maximum(mag, 1e-9)), n)
    q = min(max(8, int(0.5 * sample_rate / f0)), n // 2 - 1)
    lifter = np.zeros(n)
    lifter[:q + 1] = cepstrum[:q + 1]
    lifter[n - q:] = cepstrum[n - q:]
    return np.exp(np.fft.rfft(lifter).real)


def gain_curve(envelope: np.ndarray, sample_rate: int, f0: float, octaves: int,
               params: ShiftParams) -> np.ndarray:
    ratio = 2.0 ** octaves
    bins = np.arange(len(envelope))
    below = np.interp(bins / ratio, bins, envelope)
    db = params.envelope_strength * 20 * np.log10(np.maximum(envelope, 1e-12)
                                                  / np.maximum(below, 1e-12))
    db = np.clip(db, params.gain_floor_db, params.gain_ceiling_db)
    n = (len(envelope) - 1) * 2
    first = min(int(round(ratio * f0 * 0.75 * n / sample_rate)), len(envelope) - 1)
    db[:first] = db[first]
    return 10 ** (db / 20)


def _princarg(x: np.ndarray) -> np.ndarray:
    return (x + np.pi) % (2 * np.pi) - np.pi


def _peaks(mag: np.ndarray, threshold: float) -> np.ndarray:
    core = mag[2:-2]
    ok = ((core > mag[1:-3]) & (core > mag[:-4])
          & (core >= mag[3:-1]) & (core >= mag[4:]) & (core > threshold))
    return np.nonzero(ok)[0] + 2


def octave_shift(x: np.ndarray, sample_rate: int, f0: float, octaves: int,
                 params: ShiftParams = ShiftParams(),
                 sustain: tuple[int, int] | None = None) -> np.ndarray:
    x = np.asarray(x, dtype=np.float64)
    length, channels = x.shape
    n = frame_size(sample_rate)
    hop = n // 4
    nb = n // 2 + 1
    ratio = 2.0 ** octaves
    mid = x.mean(axis=1)
    s_mid = stft(mid, n, hop)
    s_ch = [stft(x[:, c], n, hop) for c in range(channels)]
    m = s_mid.shape[0]

    lo, hi = sustain if sustain is not None else (length // 4, 3 * length // 4)
    centers = np.arange(m) * hop - n // 2
    chosen = np.nonzero((centers >= lo) & (centers <= hi))[0]
    if len(chosen) == 0:
        chosen = np.arange(m)
    envelope = cepstral_envelope(np.abs(s_mid[chosen]).mean(axis=0), sample_rate, f0)
    gain = gain_curve(envelope, sample_rate, f0, octaves, params)

    out = [np.zeros((m, nb), dtype=np.complex128) for _ in range(channels)]
    phase = np.angle(s_mid)
    base = 2 * np.pi * np.arange(nb) / n
    prev_target = np.empty(0, dtype=np.int64)
    prev_theta = np.empty(0)
    floor = 10 ** (params.peak_floor_db / 20)
    for t in range(m):
        mag = np.abs(s_mid[t])
        peaks = _peaks(mag, mag.max() * floor)
        if len(peaks) == 0:
            prev_target, prev_theta = prev_target[:0], prev_theta[:0]
            continue
        if t == 0:
            omega = base[peaks]
        else:
            delta = phase[t, peaks] - phase[t - 1, peaks] - base[peaks] * hop
            omega = base[peaks] + _princarg(delta) / hop
        target = np.rint(ratio * omega * n / (2 * np.pi)).astype(np.int64)
        shift = target - peaks
        theta = (ratio - 1) * phase[t, peaks]
        if len(prev_target):
            order = np.argsort(prev_target)
            sorted_t = prev_target[order]
            pos = np.clip(np.searchsorted(sorted_t, target), 1, len(sorted_t)) \
                if len(sorted_t) > 1 else np.zeros(len(target), dtype=np.int64)
            if len(sorted_t) > 1:
                left, right = sorted_t[pos - 1], sorted_t[np.minimum(pos, len(sorted_t) - 1)]
                pick = np.where(np.abs(target - left) <= np.abs(target - right), pos - 1,
                                np.minimum(pos, len(sorted_t) - 1))
            else:
                pick = pos
            near = np.abs(sorted_t[pick] - target) <= 2
            tracked = prev_theta[order][pick] + (ratio - 1) * omega * hop
            theta = np.where(near, tracked, theta)
        prev_target, prev_theta = target, theta

        cuts = (peaks[:-1] + peaks[1:]) // 2 + 1
        starts = np.concatenate(([0], cuts))
        ends = np.concatenate((cuts, [nb]))
        lengths = ends - starts
        bins = (np.arange(lengths.sum()) - np.repeat(np.cumsum(lengths) - lengths, lengths)
                + np.repeat(starts, lengths))
        dest = bins + np.repeat(shift, lengths)
        rot = np.exp(1j * np.repeat(theta, lengths))
        keep = (dest >= 0) & (dest < nb) & (mag[bins] > mag.max() * floor)
        bins, dest, rot = bins[keep], dest[keep], rot[keep]
        weight = gain[dest] * rot
        for c in range(channels):
            values = s_ch[c][t, bins] * weight
            out[c][t] = (np.bincount(dest, values.real, nb)
                         + 1j * np.bincount(dest, values.imag, nb))
    return np.stack([istft(out[c], n, hop, length) for c in range(channels)], axis=1)
