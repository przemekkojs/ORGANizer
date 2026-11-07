from fractions import Fraction

import numpy as np

from sound.mixer import Mixer
from sound.pipes import FlueFlutePipe, FluePrincipalPipe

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
    loud = Mixer(SR, 4)
    quiet = Mixer(SR, 4)
    quiet.set_master(0.5)
    for mixer in (loud, quiet):
        mixer.note_on("a", flute())
    a = loud.process(4800).copy()
    b = quiet.process(4800).copy()
    assert np.allclose(b, a * 0.5, atol=1e-4)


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
