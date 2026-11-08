import multiprocessing
import threading
import time

import numpy as np
import pytest

from sound.entry import run as entry_run
from sound.process import run_sound_process
from sound.protocol import (
    DrawnState, Failed, FullSync, KeyboardsChanged, NoteEvent, Ready,
    SettingsChanged, Shutdown, Stage, Stats, VoiceAdded,
)
from sound.settings import DRIVER_WASAPI_EXCLUSIVE, SoundSettings
from tests.sound.fakes import FakeAudioBackend, make_fake_backend

STAGES = [
    Stage("Starting sound process", 0.1),
    Stage("Compiling synthesis kernel", 0.3),
    Stage("Opening audio device", 0.8),
]
SYNC = FullSync(
    voices=(VoiceAdded(1, "Principal", "principal", "8"),),
    keyboards=KeyboardsChanged((("GO", 1, (1,)),)),
    drawn=DrawnState(frozenset({1})),
)


def recv(conn, timeout=30.0):
    assert conn.poll(timeout), "no message from the sound process"
    return conn.recv()


def wait_until(condition, timeout=5.0, step=None):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if step is not None:
            step()
        if condition():
            return True
        time.sleep(0.01)
    return False


class Harness:
    def __init__(self, backend, settings=None):
        self.backend = backend
        self.settings = settings or SoundSettings(device="Out", buffer_size=256,
                                                  sample_rate=48000)
        engine_in, self.to_engine = multiprocessing.Pipe(duplex=False)
        self.from_engine, engine_out = multiprocessing.Pipe(duplex=False)
        self.thread = threading.Thread(
            target=run_sound_process,
            args=(engine_in, engine_out, self.settings, lambda: backend),
            daemon=True)
        self.thread.start()

    def ready(self):
        received = [recv(self.from_engine) for _ in range(4)]
        assert received == STAGES + [Ready()]

    def send(self, msg):
        self.to_engine.send(msg)

    def pull(self, frames=256):
        callback = self.backend.callback
        return None if callback is None else np.array(callback(frames), copy=True)

    def stop(self):
        self.send(Shutdown())
        self.thread.join(5.0)
        assert not self.thread.is_alive()


@pytest.fixture
def harness():
    created = []

    def make(backend=None, settings=None):
        h = Harness(backend or FakeAudioBackend(), settings)
        created.append(h)
        return h

    yield make
    for h in created:
        if h.thread.is_alive():
            h.stop()


def test_stages_then_ready_and_backend_opened(harness):
    h = harness()
    h.ready()
    assert h.backend.opens == [("Out", 48000, 256)]
    assert h.backend.is_open
    h.stop()


def test_open_failure_sends_failed_and_returns(harness):
    h = harness(FakeAudioBackend(fail_on_open=RuntimeError("no such device")))
    received = [recv(h.from_engine) for _ in range(4)]
    assert received == STAGES + [Failed("no such device")]
    h.thread.join(5.0)
    assert not h.thread.is_alive()


def test_note_after_full_sync_produces_audio(harness):
    h = harness()
    h.ready()
    assert np.all(h.pull() == 0.0)
    h.send(SYNC)
    h.send(NoteEvent(1, 60, True))
    buffers = []
    assert wait_until(lambda: buffers and np.any(np.abs(buffers[-1]) > 0.0),
                      step=lambda: buffers.append(h.pull()))
    assert buffers[-1].dtype == np.float32
    assert buffers[-1].shape == (256,)
    h.stop()


def test_shutdown_closes_backend_and_ends(harness):
    h = harness()
    h.ready()
    h.stop()
    assert not h.backend.is_open
    assert h.backend.closes == 1


def test_new_sample_rate_reopens_backend(harness):
    h = harness()
    h.ready()
    h.send(SettingsChanged(44100, 256, 0.5))
    assert wait_until(lambda: len(h.backend.opens) == 2, step=h.pull)
    assert h.backend.opens[-1] == ("Out", 44100, 256)
    assert h.backend.is_open
    # The engine keeps playing at the new rate.
    h.send(SYNC)
    h.send(NoteEvent(1, 60, True))
    buffers = []
    assert wait_until(lambda: buffers and buffers[-1] is not None
                      and np.any(np.abs(buffers[-1]) > 0.0),
                      step=lambda: buffers.append(h.pull()))
    h.stop()


def test_same_sample_rate_does_not_reopen(harness):
    h = harness()
    h.ready()
    h.send(SettingsChanged(48000, 128, 0.5))
    # Audio from later messages proves the callback has handled the settings.
    h.send(SYNC)
    h.send(NoteEvent(1, 60, True))
    buffers = []
    assert wait_until(lambda: buffers and buffers[-1] is not None
                      and np.any(np.abs(buffers[-1]) > 0.0),
                      step=lambda: buffers.append(h.pull()))
    assert len(h.backend.opens) == 1
    assert h.backend.closes == 0
    h.stop()


def test_settings_reach_core_before_backend_opens(harness, monkeypatch):
    import sound.process as process_module
    from sound.mixer import Mixer

    created = []
    backend = FakeAudioBackend()

    def recording_mixer(sample_rate, max_polyphony):
        created.append((sample_rate, max_polyphony, len(backend.opens)))
        return Mixer(sample_rate, max_polyphony)

    monkeypatch.setattr(process_module, "Mixer", recording_mixer)
    h = harness(backend, SoundSettings(device="Out", buffer_size=256,
                                       sample_rate=48000, max_polyphony=96))
    h.ready()
    before_open = [c for c in created if c[2] == 0]
    assert before_open and before_open[-1] == (48000, 96, 0)
    h.stop()


def test_callback_error_outputs_silence_and_keeps_running(harness):
    h = harness()
    h.ready()
    h.send(KeyboardsChanged((("broken",),)))  # malformed: handle raises
    silent = []
    assert wait_until(lambda: silent and silent[-1] is not None,
                      step=lambda: silent.append(h.pull()))
    time.sleep(0.05)
    out = h.pull()
    assert out.shape == (256,) and np.all(out == 0.0)
    h.send(SYNC)
    h.send(NoteEvent(1, 60, True))
    buffers = []
    assert wait_until(lambda: buffers and np.any(np.abs(buffers[-1]) > 0.0),
                      step=lambda: buffers.append(h.pull()))
    stats = None
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        msg = recv(h.from_engine, 3.0)
        if isinstance(msg, Stats):
            stats = msg
            break
    assert stats is not None and stats.underruns >= 1
    h.stop()


def test_stats_sent_about_once_per_second(harness):
    h = harness()
    h.ready()
    h.send(SYNC)
    h.send(NoteEvent(1, 60, True))
    assert wait_until(lambda: np.any(np.abs(h.pull()) > 0.0))
    stats = None
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        msg = recv(h.from_engine, 3.0)
        assert isinstance(msg, Stats)
        if msg.active_pipes == 1:
            stats = msg
            break
    assert stats is not None
    assert stats.underruns == 0
    h.stop()


@pytest.mark.slow
@pytest.mark.parametrize("target", [run_sound_process, entry_run])
def test_real_spawned_process_starts_and_shuts_down(target):
    ctx = multiprocessing.get_context("spawn")
    engine_in, to_engine = ctx.Pipe(duplex=False)
    from_engine, engine_out = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=target,
                       args=(engine_in, engine_out, SoundSettings(),
                             make_fake_backend),
                       daemon=True)
    proc.start()
    try:
        received = [recv(from_engine, 120.0) for _ in range(4)]
        assert received == STAGES + [Ready()]
        to_engine.send(Shutdown())
        proc.join(5.0)
        assert not proc.is_alive()
        assert proc.exitcode == 0
    finally:
        if proc.is_alive():
            proc.kill()
            proc.join()


def _exclusive_settings():
    return SoundSettings(device="Out", buffer_size=256, sample_rate=48000,
                         driver=DRIVER_WASAPI_EXCLUSIVE)


def test_exclusive_driver_is_passed_to_the_backend(harness):
    h = harness(settings=_exclusive_settings())
    h.ready()
    assert h.backend.last_exclusive is True
    h.stop()
    h2 = harness()
    h2.ready()
    assert h2.backend.last_exclusive is False
    h2.stop()


def test_exclusive_open_failure_is_reported_as_failed(harness):
    h = harness(FakeAudioBackend(fail_on_open=RuntimeError("busy")),
                _exclusive_settings())
    received = [recv(h.from_engine) for _ in range(4)]
    assert received == STAGES + [Failed("busy")]
    h.thread.join(5.0)


def test_stats_arrive_several_times_per_second(harness):
    h = harness()
    h.ready()
    count = 0
    deadline = time.monotonic() + 1.05
    while time.monotonic() < deadline:
        if h.from_engine.poll(0.05):
            if isinstance(h.from_engine.recv(), Stats):
                count += 1
    assert count >= 3
    h.stop()


class _FakeWasapiSettings:
    def __init__(self, exclusive=False):
        self.exclusive = exclusive


class _FakeStream:
    def __init__(self, **kwargs):
        self.kwargs = kwargs

    def start(self):
        pass

    def stop(self):
        pass

    def close(self):
        pass


def _fake_sd(hostapis):
    class FakeSd:
        WasapiSettings = _FakeWasapiSettings
        streams = []

        @staticmethod
        def query_hostapis():
            return hostapis

        @staticmethod
        def query_devices(device=None, kind=None):
            return {"name": "Speakers", "hostapi": 0, "max_output_channels": 2}

        @staticmethod
        def OutputStream(**kwargs):
            s = _FakeStream(**kwargs)
            FakeSd.streams.append(s)
            return s
    return FakeSd


def _open_with(monkeypatch, sd, exclusive):
    import sys
    from sound.process import SoundDeviceBackend
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    backend = SoundDeviceBackend()
    backend.open(None, 48000, 256, lambda frames: np.zeros(frames), exclusive=exclusive)
    return sd.streams[-1].kwargs


def test_backend_passes_wasapi_exclusive_settings(monkeypatch):
    sd = _fake_sd([{"name": "Windows WASAPI", "default_output_device": 0}])
    kwargs = _open_with(monkeypatch, sd, True)
    assert isinstance(kwargs["extra_settings"], _FakeWasapiSettings)
    assert kwargs["extra_settings"].exclusive is True
    assert kwargs["device"] == 0
    assert _open_with(monkeypatch, sd, False)["extra_settings"] is None


def test_backend_exclusive_without_wasapi_raises(monkeypatch):
    sd = _fake_sd([{"name": "MME", "default_output_device": 0}])
    with pytest.raises(RuntimeError, match="WASAPI is not available"):
        _open_with(monkeypatch, sd, True)
