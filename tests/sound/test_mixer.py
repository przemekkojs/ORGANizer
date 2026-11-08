from fractions import Fraction

import numpy as np
import pytest

from sound.mixer import Mixer
from sound.pipes import (
    FlueFlutePipe, FluePrincipalPipe, FlueStringPipe, MixturePipe, ReedPipe,
)

SR = 48000
EIGHT = Fraction(8)


def flute(note=69, footage=EIGHT):
    return FlueFlutePipe(note, footage, SR)


def max_jump(chunks):
    signal = np.concatenate([np.zeros(1, dtype=np.float32)] + chunks)
    return np.abs(np.diff(signal)).max()


def test_note_on_produces_audio():
    mixer = Mixer(SR, 16)
    mixer.note_on((0, 1, 69), flute())
    out = mixer.process(512)
    assert out.dtype == np.float32
    assert out.shape == (512,)
    assert np.abs(out).max() > 0.0
    assert mixer.active_count == 1


def test_silent_without_notes():
    mixer = Mixer(SR, 16)
    assert np.all(mixer.process(256) == 0.0)
    assert mixer.active_count == 0


def test_note_off_unknown_key_is_noop():
    mixer = Mixer(SR, 16)
    mixer.note_on("a", flute())
    mixer.note_off("missing")
    assert mixer.active_count == 1
    assert mixer.is_sounding("a")


def test_note_off_releases_and_frees_slot():
    mixer = Mixer(SR, 16, release_ms=60.0)
    mixer.note_on("a", flute())
    mixer.process(512)
    mixer.note_off("a")
    assert not mixer.is_sounding("a")
    assert mixer.active_count == 1  # still releasing
    mixer.process(int(0.07 * SR))
    assert mixer.active_count == 0
    mixer.note_off("a")  # already freed: still a no-op
    assert mixer.active_count == 0


def test_double_note_on_same_key_does_not_leak():
    mixer = Mixer(SR, 4)
    pipe = flute()
    for _ in range(10):
        mixer.note_on("a", pipe)
        mixer.process(64)
    assert mixer.active_count == 1
    mixer.note_off("a")
    mixer.note_on("a", pipe)  # re-attack while releasing
    assert mixer.active_count == 1
    assert mixer.is_sounding("a")


def test_same_key_with_new_pipe_releases_old_one():
    mixer = Mixer(SR, 8, release_ms=60.0)
    mixer.note_on("a", flute(footage=EIGHT))
    mixer.process(512)
    mixer.note_on("a", flute(footage=Fraction(4)))
    assert mixer.is_sounding("a")
    mixer.process(int(0.07 * SR))
    assert mixer.active_count == 1
    mixer.note_off("a")
    mixer.process(int(0.07 * SR))
    assert mixer.active_count == 0


def test_polyphony_limit_steals_oldest_sounding():
    mixer = Mixer(SR, 4)
    for key in range(6):
        mixer.note_on(key, flute(60 + key))
        mixer.process(64)
        assert mixer.active_count <= 4
    assert mixer.is_sounding(5)
    assert [k for k in range(6) if mixer.is_sounding(k)] == [2, 3, 4, 5]


def test_stealing_still_works_after_age_counter_passes_2_pow_31():
    mixer = Mixer(SR, 8)
    mixer._clock = 2**31
    for key in range(8):
        mixer.note_on(key, flute(40 + key))
        mixer.process(64)
    mixer.note_on(8, flute(80))
    mixer.process(64)
    assert mixer.active_count == 8
    assert not mixer.is_sounding(0)
    assert mixer.is_sounding(8)


def test_releasing_slots_are_stolen_before_sounding():
    mixer = Mixer(SR, 4)
    for key in "abcd":
        mixer.note_on(key, flute())
    mixer.process(64)
    mixer.note_off("c")
    mixer.note_on("e", flute(72))
    assert mixer.active_count == 4
    assert all(mixer.is_sounding(k) for k in "abde")


def test_no_click_at_attack_start():
    mixer = Mixer(SR, 4)
    mixer.note_on("a", flute(), gain=0.9)
    chunks = [mixer.process(256).copy() for _ in range(8)]
    assert max_jump(chunks) < 0.5


def test_no_click_when_stealing():
    mixer = Mixer(SR, 1)
    mixer.note_on("a", flute(), gain=0.9)
    chunks = [mixer.process(256).copy() for _ in range(8)]
    mixer.note_on("b", flute(57), gain=0.9)
    chunks += [mixer.process(256).copy() for _ in range(8)]
    assert max_jump(chunks) < 0.5
    assert mixer.active_count == 1
    assert mixer.is_sounding("b")


def test_inaudible_pipe_adds_no_slot():
    mixer = Mixer(SR, 4)
    pipe = FluePrincipalPipe(127, Fraction(1, 4), SR)
    assert not pipe.audible
    mixer.note_on("x", pipe)
    assert mixer.active_count == 0
    assert np.all(mixer.process(128) == 0.0)


def test_table_copied_once_per_pipe_and_pool_grows():
    mixer = Mixer(SR, 128)
    pipe = flute()
    mixer.note_on("a", pipe)
    mixer.note_on("b", pipe)
    assert len(mixer._table_offsets) == 1
    for note in range(36, 96):
        mixer.note_on(("p", note), flute(note))
    assert len(mixer._table_offsets) == 61
    assert mixer.active_count == 62
    out = mixer.process(512)
    assert np.all(np.isfinite(out))
    assert np.abs(out).max() <= 1.0


def test_release_all():
    mixer = Mixer(SR, 8, release_ms=60.0)
    for key in range(5):
        mixer.note_on(key, flute(60 + key))
    mixer.process(256)
    mixer.release_all()
    assert not any(mixer.is_sounding(k) for k in range(5))
    mixer.process(int(0.07 * SR))
    assert mixer.active_count == 0


def test_process_reuses_buffer():
    mixer = Mixer(SR, 8)
    mixer.note_on("a", flute())
    first = mixer.process(512)
    second = mixer.process(512)
    assert np.shares_memory(first, second)
    assert mixer.process(4096).shape == (4096,)


def test_set_master_scales_output():
    loud = Mixer(SR, 4, seed=5)  # same seed: the same random start phase
    quiet = Mixer(SR, 4, seed=5)
    quiet.set_master(0.5)
    for mixer in (loud, quiet):
        mixer.note_on("a", flute())
    a = loud.process(4800).copy()
    b = quiet.process(4800).copy()
    assert np.allclose(b, a * 0.5, atol=1e-4)


CHORD = (48, 52, 55, 60, 64)  # C3 E3 G3 C4 E4
STOPS = [(FluePrincipalPipe, Fraction(8)), (FluePrincipalPipe, Fraction(4)),
         (FluePrincipalPipe, Fraction(16)), (FluePrincipalPipe, Fraction(2)),
         (FlueFlutePipe, Fraction(8)), (FlueFlutePipe, Fraction(4)),
         (FlueFlutePipe, Fraction(8, 3)), (FlueStringPipe, Fraction(8)),
         (FlueStringPipe, Fraction(8)), (ReedPipe, Fraction(8)),
         (ReedPipe, Fraction(16)), (ReedPipe, Fraction(4)),
         (MixturePipe, Fraction(2)), (MixturePipe, Fraction(1)),
         (FluePrincipalPipe, Fraction(8)), (FlueFlutePipe, Fraction(2)),
         (FlueStringPipe, Fraction(4)), (ReedPipe, Fraction(8)),
         (FluePrincipalPipe, Fraction(4)), (FlueFlutePipe, Fraction(16))]


def _pre_limiter(mixer, frames=SR // 2):
    """Settled output with the tanh limiter undone (master 1.0)."""
    mixer.process(SR // 10)  # past the attack
    out = mixer.process(frames).astype(np.float64)
    assert np.abs(out).max() < 1.0
    return np.arctanh(out)


def test_full_chord_stays_below_limiter_and_single_pipe_is_audible():
    # 100 pipes: a 5-note chord on 20 stops (the same pitch on several of
    # them). Documented bounds before the limiter at master 1.0: RMS < 0.5,
    # peak < 1.5; one pipe alone RMS > 0.01 (about -40 dBFS).
    mixer = Mixer(SR, 256, seed=7)
    for stop, (cls, footage) in enumerate(STOPS):
        for note in CHORD:
            mixer.note_on((stop, note), cls(note, footage, SR))
    assert mixer.active_count == 100
    chord = _pre_limiter(mixer)
    rms = float(np.sqrt(np.mean(chord ** 2)))
    assert rms < 0.5
    assert np.abs(chord).max() < 1.5

    single = Mixer(SR, 16, seed=7)
    single.note_on("a", FluePrincipalPipe(60, Fraction(8), SR))
    alone = _pre_limiter(single)
    assert float(np.sqrt(np.mean(alone ** 2))) > 0.01


def test_same_pitch_on_many_stops_does_not_add_coherently():
    mixer = Mixer(SR, 64, seed=3)
    for stop in range(10):
        mixer.note_on(stop, FluePrincipalPipe(60, Fraction(8), SR))
    ten = _pre_limiter(mixer)
    one_mixer = Mixer(SR, 4, seed=3)
    one_mixer.note_on(0, FluePrincipalPipe(60, Fraction(8), SR))
    one = _pre_limiter(one_mixer)
    rms = lambda x: float(np.sqrt(np.mean(x ** 2)))  # noqa: E731
    # Coherent (all phase 0) would be 10x; random phases give about sqrt(10).
    assert rms(ten) < 6.0 * rms(one)


def test_initial_phases_are_random_but_seedable():
    def phases(seed):
        mixer = Mixer(SR, 8, seed=seed)
        for key in range(4):
            mixer.note_on(key, flute())
        return mixer._phase[:4].copy()

    assert np.array_equal(phases(1), phases(1))
    assert not np.array_equal(phases(1), phases(2))
    assert len(set(phases(1).tolist())) == 4
    assert np.all((phases(1) >= 0.0) & (phases(1) < 1.0))


def test_set_max_polyphony_lower_steals_and_higher_grows():
    mixer = Mixer(SR, 4)
    for key in range(4):
        mixer.note_on(key, flute(60 + key))
    mixer.set_max_polyphony(2)
    assert mixer.active_count == 2
    assert mixer.is_sounding(2) and mixer.is_sounding(3)
    mixer.set_max_polyphony(20)
    for key in range(4, 20):
        mixer.note_on(key, flute(60 + key))
    assert mixer.active_count == 18
    assert np.all(np.isfinite(mixer.process(256)))


def _timed_chord(mixer, pipes, rounds=3):
    """Best-of-``rounds`` time of ``note_on`` for one key per pipe."""
    import time

    best = float("inf")
    for r in range(rounds):
        mixer.release_all()
        mixer.process(int(0.07 * SR))  # every release finished: slots free
        start = time.perf_counter()
        for i, pipe in enumerate(pipes):
            mixer.note_on((r, i), pipe)
        best = min(best, time.perf_counter() - start)
    return best


def test_chord_at_large_capacity_is_not_much_slower():
    # Loose timing smoke check; the scaling guard is the scan-count test.
    pipes = [flute(36 + i % 60, footage=Fraction(2 ** (i // 60))) for i in range(200)]
    small = Mixer(SR, 256, seed=0)
    large = Mixer(SR, 16384, seed=0)
    for mixer in (small, large):  # warm up: tables, numba, caches
        for i, pipe in enumerate(pipes):
            mixer.note_on(("warm", i), pipe)
        mixer.process(256)
    t_small = _timed_chord(small, pipes)
    t_large = _timed_chord(large, pipes)
    assert large.active_count == 200
    assert t_large < 5 * t_small


def test_lowering_polyphony_with_many_pipes_is_fast():
    # Loose timing smoke check (and steal order); the scaling guard is
    # test_lowering_polyphony_makes_constant_scans.
    import time

    pipes = [flute(36 + n) for n in range(60)]
    mixer = Mixer(SR, 16384, seed=0)
    for key in range(16000):
        mixer.note_on(key, pipes[key % 60])
    assert mixer.active_count == 16000
    start = time.perf_counter()
    mixer.set_max_polyphony(8)
    elapsed = time.perf_counter() - start
    assert elapsed < 0.5
    assert mixer.active_count <= 8
    assert [k for k in range(16000) if mixer.is_sounding(k)] == list(range(15992, 16000))


# Not np.nonzero: flatnonzero calls it, which would count one scan twice.
_SCANS = ("flatnonzero", "count_nonzero", "argmin", "argsort")


@pytest.fixture
def scan_calls(monkeypatch):
    """Count the numpy whole-array scans the mixer makes (deterministic,
    unlike timing): a list that grows by one per call."""
    import sound.mixer

    calls = []
    for name in _SCANS:
        original = getattr(sound.mixer.np, name)

        def counted(*args, _original=original, _name=name, **kwargs):
            calls.append(_name)
            return _original(*args, **kwargs)

        monkeypatch.setattr(sound.mixer.np, name, counted)
    return calls


def test_chord_at_large_capacity_makes_no_per_note_scans(scan_calls):
    pipes = [flute(36 + n) for n in range(60)]
    mixer = Mixer(SR, 16384, release_ms=1.0, seed=0)
    # Use every one of the 32768 slots once, so the kernel has to free them
    # and the next chord must pick up the slots the kernel freed.
    for batch in range(2):
        for i in range(16384):
            mixer.note_on((batch, i), pipes[i % 60])
        mixer.release_all()
        mixer.process(256)
        assert mixer.active_count == 0
    scan_calls.clear()
    for i in range(200):
        mixer.note_on(("chord", i), pipes[i % 60])
    assert mixer.active_count == 200
    assert all(mixer.is_sounding(("chord", i)) for i in range(200))
    assert len(scan_calls) <= 1  # at most one refill after the render pass


def test_lowering_polyphony_makes_constant_scans(scan_calls):
    pipes = [flute(36 + n) for n in range(60)]
    mixer = Mixer(SR, 16384, seed=0)
    for key in range(16000):
        mixer.note_on(key, pipes[key % 60])
    scan_calls.clear()
    mixer.set_max_polyphony(8)
    assert mixer.active_count == 8
    assert len(scan_calls) <= 4  # not one per steal (15992 steals)


def test_bookkeeping_survives_kernel_freeing_slots():
    pipes = [flute(36 + n) for n in range(60)]
    mixer = Mixer(SR, 300, release_ms=60.0, seed=0)
    for batch in ("a", "b"):  # 600 slots used once each, then freed by the kernel
        for i in range(300):
            mixer.note_on((batch, i), pipes[i % 60])
        mixer.process(256)
        mixer.release_all()
        mixer.process(int(0.07 * SR))
        assert mixer.active_count == 0
    for i in range(300):
        mixer.note_on(("c", i), pipes[i % 60])
    assert mixer.active_count == 300
    assert all(mixer.is_sounding(("c", i)) for i in range(300))
    assert np.all(np.isfinite(mixer.process(256)))
    assert mixer.active_count == 300
