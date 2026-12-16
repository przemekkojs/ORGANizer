"""Python bindings of the Rust sound core (skipped without a build)."""
import sys
import threading
import time
from fractions import Fraction

import numpy as np
import pytest

from sound import native as native_loader
from sound.native_mixer import NativeMixer
from sound.pipes import FluePrincipalPipe, additive_table

RATE = 48000


def make_engine(native, polyphony=256, **kwargs):
    return native.Engine(RATE, polyphony, **kwargs)


def sine(engine):
    return engine.add_table(additive_table({1: 1.0}))


def test_constants(native):
    assert native.MAX_POLYPHONY == 16384 and native.MAX_BUSES == 8 and native.BUS_GAIN == 0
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

        def rms(x):
            return float(np.sqrt(np.mean(np.square(x, dtype=np.float64))))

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
