"""Python bindings of the Rust sound core (skipped without a build)."""
import sys
import threading
import time
from fractions import Fraction

import numpy as np
import pytest

from sound import native as native_loader
from sound import native_mixer
from sound.native_mixer import DEFAULT_GAIN, NativeMixer
from sound.pipes import (
    FlueFlutePipe, FluePrincipalPipe, FlueStringPipe, MixturePipe, ReedPipe,
    additive_table,
)

RATE = 48000


def make_engine(native, polyphony=256, **kwargs):
    return native.Engine(RATE, polyphony, **kwargs)


def sine(engine):
    return engine.add_table(additive_table({1: 1.0}))


def test_constants(native):
    assert native.MAX_POLYPHONY == 16384 and native.MAX_BUSES == 8 and native.BUS_GAIN == 0
    assert native.MAX_BUSES == native_mixer.MAX_BUSES
    assert native.SLOT_CAPACITY == 32768 and native.MAX_SOURCES == 262144
    assert isinstance(native.SOURCE_HASH, str)


def test_render_writes_stereo_440(native):
    engine = make_engine(native, seed=7)
    try:
        sid = sine(engine)
        engine.start(1, sid, 0, 440 / RATE, 0.05)
        engine.render(np.zeros((RATE // 10, 2), np.float32))  # past the attack
        out = np.zeros((RATE, 2), np.float32)
        engine.render(out)
        spectrum = np.abs(np.fft.rfft(out[:, 0]))
        assert int(np.argmax(spectrum)) == 440  # 1 Hz bins over one second
        assert np.abs(out).max() > 0.01
        assert np.array_equal(out[:, 0], out[:, 1])
    finally:
        engine.close()


def test_render_accepts_mono(native):
    engine = make_engine(native)
    try:
        sid = sine(engine)
        engine.start(1, sid, 0, 440 / RATE, 0.05)
        out = np.zeros((4800, 1), np.float32)
        engine.render(out)
        assert np.abs(out).max() > 0.0
    finally:
        engine.close()


def test_render_rejects_bad_buffers(native):
    engine = make_engine(native)
    try:
        read_only = np.zeros((64, 2), np.float32)
        read_only.flags.writeable = False
        bad = [
            np.zeros((64, 2), np.float64),
            read_only,
            np.zeros(128, np.float32),
            np.zeros((64, 3), np.float32),
            np.zeros((64, 4), np.float32)[:, ::2],
            np.zeros((2, 64), np.float32).T,
        ]
        for out in bad:
            with pytest.raises(ValueError):
                engine.render(out)
        with pytest.raises(ValueError):
            engine.render(bytearray(64))
    finally:
        engine.close()


def test_render_releases_the_gil(native):
    engine = make_engine(native, polyphony=1024)
    try:
        sid = sine(engine)
        for handle in range(1, 501):
            engine.start(handle, sid, 0, (110 + handle) / RATE, 0.001)
        engine.flush()
        counter = 0
        running = True

        def count():
            nonlocal counter
            while running:
                counter += 1
                time.sleep(0.0001)  # hands the GIL back on every pass

        # No forced GIL switches during the test: the counter can only run
        # while the main thread has released the GIL, i.e. inside render().
        interval = sys.getswitchinterval()
        sys.setswitchinterval(30.0)
        thread = threading.Thread(target=count)
        thread.start()
        try:
            out = np.zeros((4096, 2), np.float32)
            before = counter
            for _ in range(200):
                engine.render(out)
            advanced = counter - before
        finally:
            running = False
            thread.join()
            sys.setswitchinterval(interval)
        assert advanced > 0
        assert engine.stats().active == 500
    finally:
        engine.close()


def test_release_then_active_drops_to_zero(native):
    engine = make_engine(native)
    try:
        sid = sine(engine)
        for handle in (1, 2, 3):
            engine.start(handle, sid, 0, 440 / RATE, 0.05)
        out = np.zeros((1024, 2), np.float32)
        engine.render(out)
        assert engine.stats().active == 3
        engine.release(1)
        engine.release_all()
        for _ in range(10):  # 60 ms release = 2880 frames
            engine.render(out)
        assert engine.stats().active == 0
    finally:
        engine.close()


def test_handle_zero_and_bad_bus_raise(native):
    engine = make_engine(native)
    try:
        sid = sine(engine)
        with pytest.raises(ValueError):
            engine.start(0, sid, 0, 440 / RATE, 0.05)
        with pytest.raises(ValueError):
            engine.start(1, sid, native.MAX_BUSES, 440 / RATE, 0.05)
        with pytest.raises(ValueError):
            engine.set_bus_param(native.MAX_BUSES, native.BUS_GAIN, 1.0)
        with pytest.raises(ValueError):
            engine.set_bus_param(0, 99, 1.0)
        engine.set_bus_param(0, native.BUS_GAIN, 0.5)
        assert engine.stats().rejected == 0
    finally:
        engine.close()


def test_bus_param_constants(native):
    assert [native.BUS_GAIN, native.BUS_SWELL_GAIN, native.BUS_SWELL_CUTOFF, native.BUS_SWELL_WET,
            native.BUS_TREMOLO_ON, native.BUS_TREMOLO_RATE, native.BUS_TREMOLO_PITCH,
            native.BUS_TREMOLO_AMP, native.BUS_TREMOLO_TONE] == list(range(9))


def test_set_bus_param_rejects_unknown_param(native):
    engine = make_engine(native)
    try:
        engine.set_bus_param(0, native.BUS_TREMOLO_TONE, 0.5)
        with pytest.raises(ValueError):
            engine.set_bus_param(0, 13, 1.0)
    finally:
        engine.close()


@pytest.mark.parametrize("rate, gain, pan", [
    (float("nan"), 0.05, 0.0), (float("inf"), 0.05, 0.0),
    (440 / RATE, float("nan"), 0.0), (440 / RATE, float("inf"), 0.0),
    (440 / RATE, 0.05, float("nan")), (440 / RATE, 0.05, float("-inf")),
])
def test_non_finite_start_params_raise(native, rate, gain, pan):
    engine = make_engine(native)
    try:
        sid = sine(engine)
        with pytest.raises(ValueError, match="finite"):
            engine.start(1, sid, 0, rate, gain, pan)
    finally:
        engine.close()


def test_add_table_rejects_non_power_of_two(native):
    engine = make_engine(native)
    try:
        with pytest.raises(ValueError):
            engine.add_table(np.zeros(1000, np.float32))
        with pytest.raises(ValueError):
            engine.add_table(np.zeros(1, np.float32))
        with pytest.raises(ValueError):
            engine.add_table(np.zeros((32, 2), np.float32))
        with pytest.raises(ValueError):
            engine.add_table(np.zeros(256, np.float64))
        with pytest.raises(ValueError):
            engine.add_table(np.zeros(512, np.float32)[::2])
        before = engine.stats()
        sid = engine.add_table(np.zeros(256, np.float32), attack_ms=0.0, release_ms=10.0)
        after = engine.stats()
        assert isinstance(sid, int)
        assert (after.sources, after.source_bytes - before.source_bytes) == (1, 1024)
        engine.remove_source(sid)
    finally:
        engine.close()


def test_close_is_idempotent_and_blocks_later_calls(native):
    engine = make_engine(native)
    sid = sine(engine)
    engine.close()
    engine.close()
    calls = [
        lambda: engine.add_table(np.zeros(64, np.float32)),
        lambda: engine.remove_source(sid),
        lambda: engine.start(1, sid, 0, 0.01, 0.05),
        lambda: engine.release(1),
        engine.release_all,
        lambda: engine.set_master(0.5),
        lambda: engine.set_max_polyphony(8),
        lambda: engine.set_sample_rate(44100),
        lambda: engine.set_bus_param(0, 0, 1.0),
        engine.flush,
        lambda: engine.render(np.zeros((64, 2), np.float32)),
        engine.stats,
    ]
    for call in calls:
        with pytest.raises(RuntimeError, match="engine closed"):
            call()


def test_stats_render_ns_max_resets_on_read(native):
    engine = make_engine(native, threads=1)
    try:
        sid = sine(engine)
        engine.start(1, sid, 0, 440 / RATE, 0.05)
        engine.render(np.zeros((4096, 2), np.float32))
        stats = engine.stats()
        assert stats.render_ns_max > 0 and stats.render_ns_last > 0
        assert stats.threads == 1
        assert engine.stats().render_ns_max == 0
        with pytest.raises(AttributeError):
            stats.active = 5
    finally:
        engine.close()


def test_control_calls_and_seedless_engine(native):
    engine = make_engine(native)
    try:
        engine.set_master(0.5)
        engine.set_max_polyphony(64)
        engine.set_sample_rate(44100)
        engine.flush()
        stats = engine.stats()
        assert stats.backlog == 0 and stats.sources == 0 and stats.threads >= 1
    finally:
        engine.close()


def test_create_engine_builds_a_native_engine(native):
    engine = native_loader.create_engine(RATE, 128)
    try:
        assert isinstance(engine, native.Engine)
    finally:
        engine.close()


def test_native_mixer_principal_level_matches_the_old_kernel(native):
    engine = make_engine(native, seed=3)
    try:
        mixer = NativeMixer(engine, RATE, 256)
        pipe = FluePrincipalPipe(60, Fraction(8), RATE)
        mixer.note_on(("GO", 1, 60), pipe)
        engine.render(np.zeros((RATE // 10, 2), np.float32))  # past the attack
        out = np.zeros((RATE, 2), np.float32)
        engine.render(out)

        assert rms(out[:, 0]) == pytest.approx(0.05 * rms(pipe.make_sound()), rel=0.02)
    finally:
        engine.close()


def test_native_mixer_repress_during_release_sounds_two_instances(native):
    engine = make_engine(native)
    try:
        mixer = NativeMixer(engine, RATE, 256)
        pipe = FluePrincipalPipe(60, Fraction(8), RATE)
        key = ("GO", 1, 60)
        out = np.zeros((480, 2), np.float32)  # 10 ms of the 60 ms release
        mixer.note_on(key, pipe)
        engine.render(out)
        mixer.note_off(key)
        engine.render(out)
        mixer.note_on(key, pipe)
        engine.render(out)
        assert engine.stats().active == 2
    finally:
        engine.close()


EIGHT = Fraction(8)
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


def render_pipes(native, pipes, seed, gain=DEFAULT_GAIN):
    """Half a second of settled left channel and the limiter hits so far."""
    engine = make_engine(native, seed=seed)
    try:
        mixer = NativeMixer(engine, RATE, 256)
        for i, pipe in enumerate(pipes):
            mixer.note_on(("kb", i, pipe.note), pipe, gain)
        engine.render(np.zeros((RATE // 10, 2), np.float32))  # past the attack
        out = np.zeros((RATE // 2, 2), np.float32)
        engine.render(out)
        stats = engine.stats()
        assert stats.active == len(pipes)
        return out[:, 0].astype(np.float64), stats.limiter_hits
    finally:
        engine.close()


def rms(x):
    return float(np.sqrt(np.mean(np.square(x, dtype=np.float64))))


def principals(count):
    return [FluePrincipalPipe(60, EIGHT, RATE) for _ in range(count)]


def test_same_pitch_on_many_stops_does_not_add_coherently(native):
    ten, _ = render_pipes(native, principals(10), seed=3)
    one, _ = render_pipes(native, principals(1), seed=3)
    # Coherent (all phase 0) would be 10x; random phases give about sqrt(10).
    assert rms(ten) < 6.0 * rms(one)


def test_initial_phases_are_random_but_seedable(native):
    first, _ = render_pipes(native, principals(4), seed=1)
    again, _ = render_pipes(native, principals(4), seed=1)
    other, _ = render_pipes(native, principals(4), seed=2)
    assert np.array_equal(first, again)
    assert not np.allclose(first, other, atol=1e-3)


def test_full_chord_stays_within_bounds_and_single_pipe_is_audible(native):
    # 100 pipes: a 5-note chord on 20 stops. The old documented bounds before
    # the limiter at master 1.0: RMS < 0.5, peak < 1.5; one pipe alone RMS
    # > 0.01 (about -40 dBFS). Rendered at a tenth of the gain, so the limiter
    # stays out of the way, then scaled back. (At the full gain the chord's
    # peaks, about 0.93-1.07, do touch the -1 dBFS limiter.)
    chord = [cls(note, footage, RATE) for cls, footage in STOPS for note in CHORD]
    quiet, hits = render_pipes(native, chord, seed=7, gain=DEFAULT_GAIN / 10)
    assert hits == 0
    assert rms(quiet) * 10 < 0.5
    assert np.abs(quiet).max() * 10 < 1.5
    alone, _ = render_pipes(native, principals(1), seed=7)
    assert rms(alone) > 0.01


def test_bus_constants_match_the_native_module(native):
    names = ["BUS_GAIN", "BUS_SWELL_GAIN", "BUS_SWELL_CUTOFF", "BUS_SWELL_WET",
             "BUS_TREMOLO_ON", "BUS_TREMOLO_RATE", "BUS_TREMOLO_PITCH",
             "BUS_TREMOLO_AMP", "BUS_TREMOLO_TONE"]
    for name in names:
        assert getattr(native_mixer, name) == getattr(native, name)


def render_modulated(native, swell, tremolo):
    """One second of a settled 220 Hz flute on keyboard GO."""
    engine = make_engine(native, seed=5)
    try:
        mixer = NativeMixer(engine, RATE, 256)
        mixer.set_modulation("GO", swell, tremolo)
        mixer.note_on(("GO", 1, 57), FlueFlutePipe(57, EIGHT, RATE))
        engine.render(np.zeros((RATE // 2, 2), np.float32))
        out = np.zeros((RATE, 2), np.float32)
        engine.render(out)
        return out[:, 0].astype(np.float64)
    finally:
        engine.close()


def test_closed_swell_is_12_db_quieter_in_the_real_engine(native):
    closed = rms(render_modulated(native, 0, False))
    opened = rms(render_modulated(native, None, False))
    assert 20 * np.log10(closed / opened) == pytest.approx(-12, abs=1)


def test_tremolo_reaches_the_real_engine(native):
    x = render_modulated(native, None, True)
    i = np.flatnonzero((x[:-1] < 0) & (x[1:] >= 0))
    crossings = i - x[i] / (x[i + 1] - x[i])
    cents = 1200 * np.log2(RATE / np.diff(crossings) / 220.0)
    assert np.abs(cents).max() > 5


def test_param_block_constants_and_validation(native):
    import array
    assert native.PARAM_BLOCK_LEN == 16 and native.MAX_PARAM_BLOCKS == 272
    engine = make_engine(native)
    try:
        engine.set_param_block(0, array.array("f", [1.0] * 16), False)
        engine.set_param_block(271, array.array("f", [1.0, 2.0]))
        with pytest.raises(ValueError):
            engine.set_param_block(0, array.array("f", [1.0] * 17))
        with pytest.raises(ValueError):
            engine.set_param_block(272, array.array("f", [1.0]))
    finally:
        engine.close()


def _synth_args(native, value=0.1):
    import numpy as np
    tables = np.full((native.SYNTH_BANDS, native.SYNTH_TABLE_LEN), 0.0, dtype=np.float32)
    k = np.arange(native.SYNTH_TABLE_LEN)
    tables[0] = (0.5 * np.sin(2 * np.pi * k / native.SYNTH_TABLE_LEN)).astype(np.float32)
    statics = np.zeros(native.SYNTH_STATIC_LEN, dtype=np.float32)
    statics[0:4] = 0.005
    statics[9] = 0.05
    statics[11], statics[12] = 660.0, 6.0
    statics[13] = 0.02
    statics[15], statics[16] = 880.0, 1.5
    return tables, statics


def test_synth_constants(native):
    assert native.SYNTH_BANDS == 4
    assert native.SYNTH_TABLE_LEN == 2048
    assert native.SYNTH_STATIC_LEN == 23
    assert native.SYNTH_LIVE_LEN == 12


def test_add_synth_validates_shapes(native):
    import numpy as np
    engine = make_engine(native)
    try:
        tables, statics = _synth_args(native)
        with pytest.raises(ValueError):
            engine.add_synth(tables[:3], statics, 0, 48000)
        with pytest.raises(ValueError):
            engine.add_synth(tables, statics[:22], 0, 48000)
        with pytest.raises(ValueError):
            engine.add_synth(tables, statics, native.MAX_PARAM_BLOCKS, 48000)
        bad = statics.copy()
        bad[0] = np.nan
        with pytest.raises(ValueError):
            engine.add_synth(tables, bad, 0, 48000)
        with pytest.raises(ValueError):
            engine.add_synth(np.asfortranarray(tables), statics, 0, 48000)
        assert engine.add_synth(tables, statics, 0, 48000) >= 0
    finally:
        engine.close()


def test_add_synth_renders_stereo(native):
    import numpy as np
    engine = make_engine(native)
    try:
        tables, statics = _synth_args(native)
        sid = engine.add_synth(tables, statics, 5, 48000)
        engine.set_param_block(5, np.array([1, 1, 1, 1, 1, 0, 1, 1, 1, 1, 1, 1], dtype=np.float32), False)
        engine.start(1, sid, 0, 220.0 / RATE, 0.5)
        out = np.zeros((4800, 2), dtype=np.float32)
        engine.render(out)
        assert np.isfinite(out).all() and np.abs(out).max() > 0.01
        assert engine.stats().active == 1
    finally:
        engine.close()


# -- synth voices through the real engine ----------------------------------

def _synth_core(native, voices, keyboards=(("K", 1, (1,)),), rate=48000):
    import numpy as np
    from sound.core import SoundEngineCore
    from sound.native_mixer import NativeMixer
    from sound.protocol import DrawnState, KeyboardsChanged, SettingsChanged
    engine = native.Engine(rate, 512, threads=1, seed=3)
    core = SoundEngineCore(lambda r, p: NativeMixer(engine, r, p))
    core.handle(SettingsChanged(rate, 512, 1.0))
    for v in voices:
        core.handle(v)
    core.handle(KeyboardsChanged(tuple(keyboards)))
    core.handle(DrawnState(frozenset(v.voice_id for v in voices)))
    return engine, core


def _render(engine, seconds, rate=48000):
    import numpy as np
    out = np.zeros((int(seconds * rate), 2), dtype=np.float32)
    for i in range(0, len(out), 512):
        engine.render(out[i:i + 512])
    return out


def _peak_hz(x, lo, hi, rate=48000):
    import numpy as np
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    freqs = np.fft.rfftfreq(len(x), 1 / rate)
    sel = (freqs >= lo) & (freqs <= hi)
    return freqs[sel][np.argmax(spec[sel])]


def test_principal_sounds_at_the_tempered_pitch(native):
    from sound.protocol import NoteEvent, VoiceAdded
    engine, core = _synth_core(native, [VoiceAdded(1, "P", "principal", "8", synth=(("width", 0.0),))])
    try:
        core.handle(NoteEvent(1, 69, True))
        _render(engine, 0.5)
        x = _render(engine, 1.0)[:, 0]
        assert _peak_hz(x, 400, 480) == pytest.approx(440.0, abs=0.5)
    finally:
        engine.close()


def _band_energy(x, lo, rate=48000):
    import numpy as np
    spec = np.abs(np.fft.rfft(x)) ** 2
    freqs = np.fft.rfftfreq(len(x), 1 / rate)
    return float(spec[freqs > lo].sum())


def test_brightness_raises_upper_energy(native):
    import numpy as np
    from sound.protocol import NoteEvent, VoiceAdded
    results = {}
    for b in (0.0, 1.0):
        engine, core = _synth_core(
            native, [VoiceAdded(1, "P", "principal", "8", synth=(("brightness", b), ("noise", 0.0)))])
        try:
            core.handle(NoteEvent(1, 48, True))
            _render(engine, 0.5)
            x = _render(engine, 1.0)[:, 0]
            results[b] = (_band_energy(x, 2000), float(np.sqrt(np.mean(x ** 2))))
        finally:
            engine.close()
    db = 10 * np.log10(results[1.0][0] / results[0.0][0])
    assert db > 5, db  # 5.3: the default treble shelf takes off what lies above 3 kHz
    assert abs(20 * np.log10(results[1.0][1] / results[0.0][1])) < 1.5


def test_mixture_sounds_its_ranks(native):
    from sound.protocol import NoteEvent, VoiceAdded
    engine, core = _synth_core(native, [VoiceAdded(1, "M", "mixture", "2", synth=(("width", 0.0),))])
    try:
        core.handle(NoteEvent(1, 48, True))
        _render(engine, 0.5)
        x = _render(engine, 1.0)[:, 0]
        for h in (4, 6, 8, 12):
            want = 130.81 * h
            assert _peak_hz(x, want * 0.98, want * 1.02) == pytest.approx(want, rel=0.01)
    finally:
        engine.close()


def test_live_change_on_a_held_note_does_not_retrigger(native):
    from sound.protocol import NoteEvent, VoiceAdded, VoiceChanged
    engine, core = _synth_core(native, [VoiceAdded(1, "P", "principal", "8")])
    try:
        core.handle(NoteEvent(1, 60, True))
        _render(engine, 0.3)
        before = engine.stats()
        core.handle(VoiceChanged(1, "P", "principal", "8", synth=(("brightness", 0.9),)))
        _render(engine, 0.2)
        after = engine.stats()
        assert after.active == before.active == 1
        assert after.sources == before.sources
    finally:
        engine.close()


# -- reverb through the real engine ----------------------------------------

def _reverb_core(native, reverb):
    from sound.protocol import ReverbChanged, VoiceAdded
    engine, core = _synth_core(native, [VoiceAdded(1, "P", "principal", "8")])
    core.handle(ReverbChanged(*reverb))
    return engine, core


def _tail_rms(native, reverb):
    import numpy as np
    from sound.protocol import NoteEvent
    engine, core = _reverb_core(native, reverb)
    try:
        core.handle(NoteEvent(1, 60, True))
        _render(engine, 1.0)
        core.handle(NoteEvent(1, 60, False))
        _render(engine, 0.6)
        x = _render(engine, 0.5)
        return float(np.sqrt(np.mean(x ** 2)))
    finally:
        engine.close()


def test_reverb_leaves_a_tail_after_note_off(native):
    dry = _tail_rms(native, ("none", 100, 0))
    wet = _tail_rms(native, ("builtin:large", 100, 100))
    assert wet > 10 * dry and wet > 1e-4


def test_default_reverb_levels_do_not_engage_the_limiter_on_tutti(native):
    from sound.protocol import NoteEvent
    engine, core = _reverb_core(native, ("builtin:large", 100, 35))
    try:
        for note in range(36, 84, 2):
            core.handle(NoteEvent(1, note, True))
        _render(engine, 3.0)
        stats = engine.stats()
        assert stats.limiter_hits == 0, stats.output_peak_milli
    finally:
        engine.close()


def test_a_library_room_leaves_a_tail(native, tmp_path):
    import numpy as np
    from sound.protocol import NoteEvent, ReverbChanged, SamplerConfig, VoiceAdded
    from tests.voicelib.builders import write_wav
    from voicelib.reverbs import ReverbLibrary
    n = 48000
    ir = np.random.default_rng(5).standard_normal(n) * np.exp(-6.9 * np.arange(n) / n)
    ReverbLibrary(tmp_path / "lib").import_wav(
        write_wav(tmp_path / "ir.wav", ir.tolist(), sample_rate=48000), "Chapel")
    engine, core = _synth_core(native, [VoiceAdded(1, "P", "principal", "8")])
    try:
        core.handle(SamplerConfig(str(tmp_path / "lib"), 16, 75))
        core.handle(ReverbChanged("library:chapel", 100, 100))
        core.handle(NoteEvent(1, 60, True))
        _render(engine, 1.0)
        core.handle(NoteEvent(1, 60, False))
        _render(engine, 0.4)
        tail = _render(engine, 0.3)
        assert float(np.sqrt(np.mean(tail ** 2))) > 1e-4
    finally:
        engine.close()


def test_set_pan_rejects_non_finite(native):
    engine = make_engine(native)
    try:
        engine.set_pan(1, 0.5)  # an unknown handle is ignored
        with pytest.raises(ValueError, match="finite"):
            engine.set_pan(1, float("nan"))
    finally:
        engine.close()


@pytest.mark.parametrize("limit", [float("nan"), float("inf"), -1.0])
def test_release_limit_must_be_finite_and_not_negative(native, limit):
    engine = make_engine(native)
    try:
        sid = sine(engine)
        engine.set_release_limit(1, 100.0)  # an unknown handle is ignored
        with pytest.raises(ValueError, match="release_limit_ms"):
            engine.set_release_limit(1, limit)
        with pytest.raises(ValueError, match="release_limit_ms"):
            engine.start(1, sid, 0, 440 / RATE, 0.05, 0.0, limit)
    finally:
        engine.close()


def test_bus_constants_match_the_build(native):
    from sound import native_mixer

    names = [name for name in dir(native_mixer) if name.startswith("BUS_")]
    assert len(names) == 13
    for name in names:
        assert getattr(native, name) == getattr(native_mixer, name), name
