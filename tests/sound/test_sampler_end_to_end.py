"""Sampler mode end to end: real loader, core, NativeMixer and Rust engine.

No audio device: audio is pulled with ``engine.render``.
"""
import queue
import time

import numpy as np
import pytest

from sound.core import SoundEngineCore
from sound.native_mixer import NativeMixer
from sound.protocol import (
    DrawnState, FullSync, KeyboardsChanged, NoteEvent, SamplerConfig, SamplerStatus,
    TuningChanged, VoiceAdded, VoiceSample,
)
from sound.sample_loader import SampleLoader
from tests.sound.conftest import mini_library  # noqa: F401
from tests.sound.fakes import FakeProbe

SR = 48000
BLOCK = 512


class SlowAdd:
    """The real engine, with ``add_sample`` slowed so the loader's periodic
    memory check runs before the (tiny) mini set is fully loaded."""

    def __init__(self, engine, delay):
        self._engine = engine
        self._delay = delay

    def add_sample(self, *args):
        time.sleep(self._delay)
        return self._engine.add_sample(*args)

    def __getattr__(self, name):
        return getattr(self._engine, name)


class Rig:
    def __init__(self, native, library, probe=None, voices=("Principal 8",), delay=0.0):
        self.engine = native.Engine(SR, 256, threads=1, seed=1)
        loader_engine = SlowAdd(self.engine, delay) if delay else self.engine
        self.events = queue.SimpleQueue()
        self.reports = []
        self.loader = SampleLoader(loader_engine, self.events.put, self.reports.append,
                                   probe=probe or FakeProbe())
        self.core = SoundEngineCore(
            lambda rate, poly: NativeMixer(self.engine, rate, poly),
            sampler=self.loader, report=self.reports.append)
        self.library = library
        self.names = voices

    def sync(self, mode="sampler", bits=16, limit=95):
        refs = [self.library.refs[n] for n in self.names]
        ids = tuple(range(1, len(refs) + 1))
        voices = tuple(
            VoiceAdded(i, r.name, r.voice_type, r.footage or "8",
                       VoiceSample(r.voice_id, r.rel_path))
            for i, r in zip(ids, refs))
        self.core.handle(SamplerConfig(str(self.library.library.root), bits, limit))
        self.core.handle(FullSync(
            voices, KeyboardsChanged((("GO", 1, ids),)), DrawnState(frozenset(ids)),
            mode=mode))

    def pump(self, until, timeout=20.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.core.flush_pending()
            while True:
                try:
                    self.core.handle(self.events.get_nowait())
                except queue.Empty:
                    break
            self.engine.flush()
            self.engine.render(np.zeros((BLOCK, 2), np.float32))  # drains remove commands
            if until():
                return True
            time.sleep(0.01)
        return False

    def status(self):
        found = [r for r in self.reports if isinstance(r, SamplerStatus)]
        return found[-1] if found else None

    def loaded(self):
        status = self.status()
        return status is not None and not any(r == "loading" for _, r in status.voices)

    def render(self, seconds):
        blocks = []
        for _ in range(int(seconds * SR) // BLOCK):
            out = np.zeros((BLOCK, 2), np.float32)
            self.engine.flush()
            self.engine.render(out)
            blocks.append(out)
        return np.concatenate(blocks)

    def close(self):
        self.loader.stop()
        self.engine.close()


def peak_hz(samples):
    window = np.hanning(len(samples))
    spectrum = np.abs(np.fft.rfft(samples * window))
    return float(np.argmax(spectrum)) * SR / len(samples)


@pytest.fixture
def rig(native, mini_library):  # noqa: F811
    r = Rig(native, mini_library)
    yield r
    r.close()


def test_sampled_voice_plays_at_the_recorded_pitch_and_releases(rig):
    rig.sync()
    assert rig.pump(rig.loaded)
    assert rig.status().voices == ()
    rig.core.handle(NoteEvent(1, 57, True))
    audio = rig.render(1.5)
    assert np.abs(audio).max() > 0.001
    # The mini set's recorded tone is quantised to its loop length, so it is
    # only near its nominal 220 Hz; exact tracking is the tuning test's ratio.
    assert abs(peak_hz(audio[SR // 2:, 0]) - 220.0) <= 220.0 * 0.07
    rig.core.handle(NoteEvent(1, 57, False))
    tail = rig.render(0.6)
    assert np.abs(tail[-2048:]).max() < 1e-4
    assert rig.engine.stats().active == 0


def test_tuning_change_shifts_pitch_without_reloading(rig):
    rig.sync()
    assert rig.pump(rig.loaded)
    before = rig.engine.stats().source_bytes
    rig.core.handle(NoteEvent(1, 57, True))
    base = peak_hz(rig.render(1.5)[SR // 2:, 0])
    rig.core.handle(NoteEvent(1, 57, False))
    rig.render(0.6)
    rig.core.handle(TuningChanged(415.0, "equal"))
    rig.engine.flush()
    assert rig.pump(rig.loaded)
    rig.core.handle(NoteEvent(1, 57, True))
    shifted = peak_hz(rig.render(1.5)[SR // 2:, 0])
    assert abs(shifted - base * 415 / 440) <= 1.5
    assert rig.engine.stats().source_bytes == before


def test_24_bit_reload_and_mode_switch_free_memory(rig):
    rig.sync()
    assert rig.pump(rig.loaded)
    bytes16 = rig.engine.stats().source_bytes
    assert bytes16 > 0
    rig.sync(bits=24)
    assert rig.pump(lambda: rig.engine.stats().source_bytes > bytes16 * 1.3)
    assert rig.pump(rig.loaded)
    assert rig.engine.stats().source_bytes > bytes16 * 1.3  # 24 bit packs 3 bytes
    rig.sync(mode="synth")
    assert rig.pump(lambda: rig.engine.stats().source_bytes == 0)


def test_abort_on_limit_frees_memory(native, mini_library):  # noqa: F811
    probe = FakeProbe(total=1 << 30, available=lambda calls: (1 << 30) if calls <= 3 else 0)
    rig = Rig(native, mini_library, probe=probe,
              voices=("Principal 8", "Bourdon 16", "Octave 4"), delay=0.1)
    try:
        rig.sync()
        assert rig.pump(lambda: any(
            getattr(r, "status", "") in ("aborted", "refused") for r in rig.reports))
        assert rig.pump(lambda: rig.engine.stats().source_bytes == 0)
    finally:
        rig.close()
