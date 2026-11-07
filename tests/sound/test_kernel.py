import math

import numpy as np

from sound.kernel import render
from sound.pipes import TABLE_SIZE, additive_table

SR = 48000


def make_slots(n, freq=440.0, gain=0.15, state=1, env=1.0):
    pool = additive_table({1: 1.0})
    return dict(
        pool=pool,
        state=np.full(n, state, dtype=np.int8),
        phase=np.zeros(n, dtype=np.float64),
        inc=np.full(n, freq / SR, dtype=np.float64),
        gain=np.full(n, gain, dtype=np.float32),
        env=np.full(n, env, dtype=np.float32),
        tbl_off=np.zeros(n, dtype=np.int64),
    )


def run(slots, frames, attack_step=1.0 / 384, release_step=1.0 / 2880, master=1.0):
    out = np.ones(frames, dtype=np.float32)  # render must zero it first
    render(out, slots["pool"], slots["state"], slots["phase"], slots["inc"],
           slots["gain"], slots["env"], slots["tbl_off"],
           attack_step, release_step, master)
    return out


def test_single_sine_slot_has_440_hz_peak():
    slots = make_slots(1)
    out = run(slots, SR)
    assert out.dtype == np.float32
    assert np.all(np.isfinite(out))
    spectrum = np.abs(np.fft.rfft(out))
    peak_hz = np.argmax(spectrum) * SR / len(out)
    assert abs(peak_hz - 440.0) <= 1.0
    assert np.abs(out).max() > 0.1


def test_releasing_slot_is_freed_after_release_time():
    release_ms = 60.0
    frames = math.ceil(release_ms * SR / 1000) + 2
    slots = make_slots(1, state=2, env=1.0)
    run(slots, frames, release_step=1.0 / (release_ms * SR / 1000))
    assert slots["state"][0] == 0
    assert slots["env"][0] == 0.0


def test_free_slot_is_silent():
    slots = make_slots(3, state=0)
    out = run(slots, 256)
    assert np.all(out == 0.0)


def test_two_slots_sum_louder_than_one():
    one = np.abs(run(make_slots(1), 4800)).max()
    two = np.abs(run(make_slots(2), 4800)).max()
    assert two > one * 1.5


def test_output_bounded_with_200_slots():
    slots = make_slots(200, gain=0.5)
    slots["inc"][:] = np.linspace(100, 2000, 200) / SR
    out = run(slots, 4800)
    assert np.all(np.isfinite(out))
    assert np.abs(out).max() <= 1.0


def test_master_scales_output():
    full = np.abs(run(make_slots(1), 4800, master=1.0)).max()
    half = np.abs(run(make_slots(1), 4800, master=0.5)).max()
    assert abs(half - full / 2) < 1e-3


def test_attack_ramps_from_zero():
    slots = make_slots(1, env=0.0, gain=0.9)
    out = run(slots, 2000)
    assert np.abs(np.diff(np.concatenate(([0.0], out)))).max() < 0.5
    assert slots["env"][0] == 1.0
    assert slots["state"][0] == 1


def test_table_offset_reads_second_table():
    slots = make_slots(1)
    silent = np.zeros(TABLE_SIZE, dtype=np.float32)
    slots["pool"] = np.concatenate((silent, slots["pool"]))
    out_silent = run(slots, 512)
    assert np.all(out_silent == 0.0)
    slots["tbl_off"][0] = TABLE_SIZE
    assert np.abs(run(slots, 512)).max() > 0.1
