"""NativeMixer against a fake engine (no Rust)."""
import itertools
from fractions import Fraction

import numpy as np
import pytest

from sound import native_mixer
from sound.native_mixer import MAX_BUSES, NativeMixer, register_uploader
from sound.pipes import FluePrincipalPipe
from sound.sources import Layer, TableData
from sound.spatial import BusCues
from tests.sound.fakes import FakeNativeEngine

SR = 48000
KEY = ("GO", 1, 60)


@pytest.fixture(autouse=True)
def fresh_handles(monkeypatch):
    """Handles are unique per process; restart them so tests can name them."""
    monkeypatch.setattr(NativeMixer, "_handles", itertools.count(1))


def make(polyphony=256):
    engine = FakeNativeEngine()
    return engine, NativeMixer(engine, SR, polyphony)


def pipe(note=60, voice_id=1):
    return FluePrincipalPipe(note, Fraction(8), SR, voice_id=voice_id)


def test_init_configures_the_engine():
    engine, mixer = make(64)
    assert engine.calls[:2] == [("set_sample_rate", (SR,)), ("set_max_polyphony", (64,))]
    start = len(engine.calls)
    mixer.set_master(0.5)
    mixer.set_max_polyphony(8)
    assert engine.calls[start:] == [("set_master", (0.5,)), ("set_max_polyphony", (8,))]
    assert mixer.active_count == 0


def test_table_uploaded_once_per_pipe():
    engine, mixer = make()
    p = pipe()
    mixer.note_on(KEY, p)
    mixer.note_on(("SW", 1, 60), p)
    assert len(engine.named("add_table")) == 1
    assert len(engine.named("start")) == 2
    assert mixer.active_count == 2


def test_note_on_starts_one_handle_per_layer_with_bus_rate_gain():
    engine, mixer = make()
    p = pipe()
    mixer.note_on(KEY, p)
    assert engine.named("start") == [(1, 0, 0, p.frequency / 48000, 0.05, 0.0, 0.0)]
    assert mixer.is_sounding(KEY)


class _TwoLayers:
    audible = True

    def layers(self):
        data = TableData(np.zeros(4, np.float32))
        return (Layer("a", lambda: data, 0.5, gain=0.5, pan=-1.0),
                Layer("b", lambda: data, 0.25, pan=1.0))


def test_every_layer_gets_its_own_handle_and_is_released():
    engine, mixer = make()
    mixer.note_on(KEY, _TwoLayers(), gain=0.1)
    assert engine.named("start") == [(1, 0, 0, 0.5, 0.05, -1.0, 0.0),
                                     (2, 1, 0, 0.25, 0.1, 1.0, 0.0)]
    mixer.note_off(KEY)
    assert engine.named("release") == [(1,), (2,)]


def test_repress_during_release_starts_a_new_handle():
    engine, mixer = make()
    p = pipe()
    mixer.note_on(KEY, p)
    mixer.note_off(KEY)
    assert not mixer.is_sounding(KEY)
    mixer.note_on(KEY, p)
    mixer.note_off(KEY)
    mixer.note_off(KEY)
    assert [args[0] for args in engine.named("start")] == [1, 2]
    assert engine.named("release") == [(1,), (2,)]


def test_note_on_on_a_held_key_restarts_it():
    engine, mixer = make()
    p = pipe()
    mixer.note_on(KEY, p)
    mixer.note_on(KEY, p)
    assert [(name, args[0]) for name, args in engine.calls
            if name in ("start", "release")] == [("start", 1), ("release", 1), ("start", 2)]


def test_handles_are_fresh_across_mixers_of_one_engine():
    engine, mixer = make()
    mixer.note_on(KEY, pipe())
    mixer.close()
    NativeMixer(engine, SR, 256).note_on(KEY, pipe())
    assert [args[0] for args in engine.named("start")] == [1, 2]


def test_release_all_releases_and_forgets():
    engine, mixer = make()
    mixer.note_on(KEY, pipe())
    mixer.release_all()
    mixer.note_off(KEY)
    assert engine.named("release_all") == [()]
    assert engine.named("release") == []
    assert not mixer.is_sounding(KEY)


def test_inaudible_pipe_starts_nothing():
    engine, mixer = make()
    mixer.note_on(KEY, FluePrincipalPipe(127, Fraction(1, 2), SR))
    assert engine.named("add_table") == [] and engine.named("start") == []
    assert not mixer.is_sounding(KEY)


def test_buses_follow_first_use_and_cap_at_last_bus():
    engine, mixer = make()
    p = pipe()
    for i in range(9):
        mixer.note_on((f"kb{i}", 1, 60), p)
    buses = [args[2] for args in engine.named("start")]
    assert buses == [0, 1, 2, 3, 4, 5, 6, 7, 7]
    assert mixer.bus_for("kb0") == 0 and mixer.bus_for("kb8") == MAX_BUSES - 1 == 7


def test_close_releases_and_removes_every_uploaded_source():
    engine, mixer = make()
    mixer.note_on(KEY, pipe())
    mixer.note_on(("GO", 1, 62), pipe(62))
    mixer.note_off(KEY)
    mixer.close()
    assert engine.named("release_all") == [()]
    assert sorted(engine.named("remove_source")) == [(0,), (1,)]
    assert not mixer.is_sounding(("GO", 1, 62))
    mixer.close()
    assert len(engine.named("remove_source")) == 2
    assert engine.named("close") == []  # the engine is not the mixer's to close


def test_unknown_source_data_type_raises_type_error():
    engine, mixer = make()

    class Odd:
        audible = True

        def layers(self):
            return (Layer("odd", lambda: object(), 0.1),)

    with pytest.raises(TypeError):
        mixer.note_on(KEY, Odd())
    assert engine.named("start") == [] and not mixer.is_sounding(KEY)


def test_register_uploader_adds_a_source_type(monkeypatch):
    monkeypatch.setattr(native_mixer, "UPLOADERS", dict(native_mixer.UPLOADERS))
    engine, mixer = make()

    class Data:
        pass

    class Custom:
        audible = True

        def layers(self):
            return (Layer("c", Data, 0.1),)

    register_uploader(Data, lambda eng, data: 99)
    mixer.note_on(KEY, Custom())
    assert engine.named("start")[0][1] == 99


def test_remove_sources_removes_only_matching_keys():
    engine, mixer = make()
    one, two = pipe(voice_id=1), pipe(voice_id=2)
    mixer.note_on(("GO", 1, 60), one)
    mixer.note_on(("GO", 2, 60), two)
    assert mixer.remove_sources(lambda k: k[1] == 1) == 1
    assert engine.named("remove_source") == [(0,)]
    mixer.note_on(("GO", 1, 60), one)
    mixer.note_on(("GO", 2, 60), two)
    assert len(engine.named("add_table")) == 3
    assert engine.named("start")[-2][1] == 2  # re-uploaded under a new id


DEFAULTS = {0: 1.0, 1: 1.0, 2: 20000.0, 3: 0.0, 4: 0.0, 5: 5.6, 6: 10.0, 7: 0.18, 8: 0.15,
            9: 0.0, 10: 0.0, 11: 0.0, 12: 1.0}


def bus_params(calls):
    return {(bus, param): value for bus, param, value in calls}


def test_new_mixer_resets_every_bus():
    engine, _ = make()
    calls = engine.named("set_bus_param")
    assert len(calls) == MAX_BUSES * len(DEFAULTS)
    assert bus_params(calls) == {(bus, param): value for bus in range(MAX_BUSES)
                                 for param, value in DEFAULTS.items()}


def test_set_modulation_sends_swell_and_tremolo_for_the_keyboard_bus():
    engine, mixer = make()
    assert mixer.bus_for("GO") == 0 and mixer.bus_for("SW") == 1
    start = len(engine.named("set_bus_param"))
    mixer.set_modulation("SW", 0, True, tremolo_rate_hz=6.0)
    assert engine.named("set_bus_param")[start:] == [
        (1, 1, pytest.approx(10 ** (-12 / 20))),
        (1, 2, pytest.approx((20000 * 1500) ** 0.5)), (1, 3, 1.0), (1, 4, 1.0),
        (1, 5, 6.0), (1, 6, 10.0), (1, 7, pytest.approx(0.18)),
        (1, 8, pytest.approx(0.15))]


def test_swell_depth_and_shape_reach_the_bus():
    engine, mixer = make()
    mixer.bus_for("SW")
    start = len(engine.named("set_bus_param"))
    mixer.set_modulation("SW", 0, False, swell_depth_db=24.0, swell_shape="linear")
    sent = bus_params(engine.named("set_bus_param")[start:])
    assert sent[(0, 1)] == pytest.approx(10 ** (-24 / 20))
    assert sent[(0, 2)] == pytest.approx(1500.0)


def test_tremolo_rate_is_sent_with_the_modulation():
    engine, mixer = make()
    start = len(engine.named("set_bus_param"))
    mixer.set_modulation("SW", None, True, 6.5)
    assert (0, 5, 6.5) in engine.named("set_bus_param")[start:]


def test_missing_rate_sends_the_default():
    from sound.expression import DEFAULT_TREMOLO
    engine, mixer = make()
    start = len(engine.named("set_bus_param"))
    mixer.set_modulation("SW", None, True)
    assert (0, 5, DEFAULT_TREMOLO.rate_hz) in engine.named("set_bus_param")[start:]


@pytest.mark.parametrize("depth,expected", [
    (None, (10.0, 0.18, 0.15)),
    (5, (5.0, 0.09, 0.075)),
    (20, (20.0, 0.36, 0.30)),
    (100, (100.0, 0.36, 0.30)),
])
def test_tremolo_depth_sends_pitch_amp_and_tone(depth, expected):
    engine, mixer = make()
    start = len(engine.named("set_bus_param"))
    mixer.set_modulation("SW", None, True, tremolo_depth_cents=depth)
    sent = bus_params(engine.named("set_bus_param")[start:])
    assert [sent[(0, 6)], sent[(0, 7)], sent[(0, 8)]] == pytest.approx(list(expected))


def test_released_bus_is_reset_and_reused_lowest_first():
    engine, mixer = make()
    for i in range(MAX_BUSES):
        assert mixer.bus_for(f"kb{i}") == i
    mixer.set_modulation("kb2", 0, True)
    mixer.set_modulation("kb5", 0, True)
    start = len(engine.named("set_bus_param"))
    mixer.release_bus("kb5")
    mixer.release_bus("kb2")
    mixer.release_bus("unknown")
    assert bus_params(engine.named("set_bus_param")[start:]) == {
        (bus, param): value for bus in (2, 5) for param, value in DEFAULTS.items()}
    assert mixer.bus_for("new") == 2 and mixer.bus_for("newer") == 5


def test_shared_last_bus_is_not_reset_while_in_use():
    engine, mixer = make()
    for i in range(MAX_BUSES + 1):
        mixer.bus_for(f"kb{i}")
    start = len(engine.named("set_bus_param"))
    mixer.release_bus("kb8")
    assert engine.named("set_bus_param")[start:] == []


def synth_pipe(note=60, voice_id=1):
    from sound.synth.pipe import SynthPipe
    from sound.tuning import EQUAL_440
    return SynthPipe(voice_id, "principal", Fraction(8), note, EQUAL_440, SR, 4)


def test_synth_data_is_uploaded_with_add_synth():
    engine, mixer = make()
    mixer.note_on(KEY, synth_pipe(voice_id=7))
    ((tables, statics, block, rate, _voice),) = engine.named("add_synth")
    assert tables.shape == (4, 2048) and statics.shape == (23,)
    assert (block, rate) == (7, SR)
    assert len(engine.named("start")) == 1


def test_prepare_uploads_without_starting():
    engine, mixer = make()
    p = synth_pipe()
    mixer.prepare(p)
    assert len(engine.named("add_synth")) == 1 and engine.named("start") == []
    mixer.note_on(KEY, p)
    assert len(engine.named("add_synth")) == 1  # cached, not uploaded twice
    assert len(engine.named("start")) == 1
    mixer.set_param_block(3, [1.0, 2.0], glide=False)
    assert engine.named("set_param_block")[-1] == (3, (1.0, 2.0), False)


def test_synth_keys_follow_the_plan_1_convention():
    engine, mixer = make()
    (layer,) = synth_pipe(note=62, voice_id=4).layers()
    assert layer.source_key[:3] == ("synth", 4, 62)
    mixer.note_on(("GO", 4, 62), synth_pipe(note=62, voice_id=4))
    mixer.note_on(("GO", 5, 62), synth_pipe(note=62, voice_id=5))
    assert mixer.remove_sources(lambda k: k[1] == 4) == 1
    assert len(engine.named("remove_source")) == 1


def test_source_refs_are_neither_uploaded_nor_removed():
    from sound.samples import SourceRef
    from sound.sampler_voice import SampledPipe
    engine, mixer = make()
    layer = Layer(("sample", 41), lambda: SourceRef(41), 1.25, 0.5)
    mixer.note_on(KEY, SampledPipe(60, (layer,)))
    assert engine.named("add_table") == []
    start = engine.named("start")[-1]
    assert start[1] == 41 and start[3] == 1.25
    mixer.close()
    assert engine.named("remove_source") == []


def test_reverb_calls_reach_the_engine():
    engine, mixer = make()
    start = len(engine.calls)
    mixer.set_reverb(np.zeros(4, dtype=np.float64), np.zeros(4, dtype=np.float32))
    mixer.set_mix(1.0, 0.35)
    mixer.clear_reverb()
    names = [c[0] for c in engine.calls[start:]]
    assert names == ["set_reverb", "set_mix", "clear_reverb"]
    assert engine.calls[start] == ("set_reverb", (4, 4))
    assert engine.calls[start + 1][1] == (1.0, 0.35)


def test_note_on_adds_the_pipe_pan_to_the_layer_pan():
    engine, mixer = make()
    mixer.note_on(KEY, _TwoLayers(), gain=0.1, pan=0.5)
    assert [args[5] for args in engine.named("start")] == [-0.5, 1.0]  # clamped


def test_set_pan_moves_every_layer_of_a_held_key_only():
    engine, mixer = make()
    mixer.note_on(KEY, _TwoLayers())
    mixer.set_pan(KEY, 0.25)
    assert engine.named("set_pan") == [(1, -0.75), (2, 1.0)]
    mixer.note_off(KEY)
    mixer.set_pan(KEY, 0.5)
    assert len(engine.named("set_pan")) == 2


def test_note_on_passes_the_release_limit_of_each_layer():
    from sound.samples import SourceRef
    from sound.sampler_voice import SampledPipe
    engine, mixer = make()
    layers = (Layer(("sample", 41), lambda: SourceRef(41), 1.0, release_limit_ms=250.0),
              Layer(("sample", 42), lambda: SourceRef(42), 1.0))
    mixer.note_on(KEY, SampledPipe(60, layers))
    assert [args[6] for args in engine.named("start")] == [250.0, 0.0]


def test_set_release_limit_reaches_every_layer_of_a_held_key_only():
    engine, mixer = make()
    mixer.note_on(KEY, _TwoLayers())
    mixer.set_release_limit(KEY, 300.0)
    assert engine.named("set_release_limit") == [(1, 300.0), (2, 300.0)]
    mixer.note_off(KEY)
    mixer.set_release_limit(KEY, 500.0)
    mixer.set_release_limit(("SW", 9, 60), 500.0)
    assert len(engine.named("set_release_limit")) == 2


def test_set_placement_drives_the_bus_and_release_bus_resets_it():
    engine, mixer = make()
    start = len(engine.named("set_bus_param"))
    mixer.set_placement("GO", BusCues(1.5, 4.0, -2.0, 8.0, 1.5, 35.0))
    bus = mixer.bus_for("GO")
    assert engine.named("set_bus_param")[start:] == [
        (bus, native_mixer.BUS_GAIN, 1.5), (bus, native_mixer.BUS_LOW_SHELF, 4.0),
        (bus, native_mixer.BUS_HIGH_SHELF, -2.0), (bus, native_mixer.BUS_DELAY, 8.0),
        (bus, native_mixer.BUS_SEND, 1.5)]
    mixer.release_bus("GO")
    reset = dict((param, value) for b, param, value in engine.named("set_bus_param")[start:]
                 if b == bus)
    assert (reset[native_mixer.BUS_GAIN], reset[native_mixer.BUS_LOW_SHELF],
            reset[native_mixer.BUS_HIGH_SHELF], reset[native_mixer.BUS_DELAY],
            reset[native_mixer.BUS_SEND]) == (1.0, 0.0, 0.0, 0.0, 1.0)
