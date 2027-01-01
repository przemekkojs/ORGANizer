import multiprocessing
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from sound.entry import run as entry_run
from sound.native import NativeEngineUnavailable
from sound.process import run_sound_process
from sound.protocol import Analysis, AnalysisWatch
from sound.protocol import (
    AudioConfigChanged, DrawnState, Failed, FullSync, KeyboardsChanged, LoadFinished,
    NoteEvent, Ready, SamplerConfig, SamplerStatus, SettingsChanged, Shutdown, Stage,
    Stats, StreamStatus, VoiceAdded, VoiceSample,
)
from sound.settings import DRIVER_WASAPI_EXCLUSIVE, SoundSettings
from tests.sound.fakes import (
    FakeAudioBackend, FakeNativeEngine, make_fake_backend, make_fake_engine,
)

STAGES = [
    Stage("Starting sound process", 0.1),
    Stage("Loading sound engine", 0.3),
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


def recv_non_stats(conn, timeout=5.0):
    """The next message that is not ``Stats``."""
    deadline = time.monotonic() + timeout
    while True:
        msg = recv(conn, max(0.01, deadline - time.monotonic()))
        if not isinstance(msg, Stats):
            return msg


def recv_stats(h):
    """The next ``Stats`` from the harness' engine."""
    while True:
        msg = recv(h.from_engine, 3.0)
        if isinstance(msg, Stats):
            return msg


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
    def __init__(self, backend, settings=None, engine_class=FakeNativeEngine):
        self.backend = backend
        self.settings = settings or SoundSettings(device="Out", buffer_size=256,
                                                  sample_rate=48000)
        self.engines = []

        def engine_factory(sample_rate, max_polyphony):
            engine = engine_class(sample_rate, max_polyphony)
            self.engines.append(engine)
            return engine

        engine_in, self.to_engine = multiprocessing.Pipe(duplex=False)
        self.from_engine, engine_out = multiprocessing.Pipe(duplex=False)
        self.thread = threading.Thread(
            target=run_sound_process,
            args=(engine_in, engine_out, self.settings, lambda: backend, engine_factory),
            daemon=True)
        self.thread.start()

    @property
    def engine(self):
        return self.engines[-1]

    def ready(self, status=None):
        received = [recv(self.from_engine) for _ in range(5)]
        expected = status or StreamStatus(True, None, self.settings.driver)
        assert received == STAGES + [expected, Ready()]

    def send(self, msg):
        self.to_engine.send(msg)

    def pull(self, frames=256):
        callback = self.backend.callback
        if callback is None:
            return None
        out = np.zeros((frames, 2), np.float32)
        callback(out)
        return out

    def play_note(self):
        self.send(SYNC)
        self.send(NoteEvent(1, 60, True))
        buffers = []
        assert wait_until(lambda: buffers and buffers[-1] is not None
                          and np.any(buffers[-1] != 0.0),
                          step=lambda: buffers.append(self.pull()))
        return buffers[-1]

    def stop(self):
        self.send(Shutdown())
        self.thread.join(5.0)
        assert not self.thread.is_alive()


@pytest.fixture
def harness():
    created = []

    def make(backend=None, settings=None, engine_class=FakeNativeEngine):
        h = Harness(backend or FakeAudioBackend(), settings, engine_class)
        created.append(h)
        return h

    yield make
    for h in created:
        if h.thread.is_alive():
            h.stop()


def test_stages_stream_status_then_ready(harness):
    h = harness()
    h.ready()
    assert h.backend.opens == [("Out", 48000, 256)]
    assert h.backend.is_open
    h.stop()


def test_shutdown_closes_backend_then_engine(harness):
    h = harness()
    h.ready()
    h.stop()
    assert not h.backend.is_open
    assert h.backend.closes == 1
    assert h.engine.closed


def test_open_failure_reports_status_and_stays_alive(harness):
    h = harness(FakeAudioBackend(fail_on_open=RuntimeError("no such device")))
    h.ready(StreamStatus(False, "no such device", "shared"))
    time.sleep(0.2)
    assert h.thread.is_alive()
    h.stop()
    assert h.engine.closed


def test_reopen_failure_keeps_process_alive_and_recovers(harness):
    backend = FakeAudioBackend(fail_on_attempts={2: RuntimeError("B is gone")})
    h = harness(backend)
    h.ready()
    assert np.all(h.play_note() == 0.25)
    h.send(AudioConfigChanged("B", 256, "shared"))
    assert recv_non_stats(h.from_engine) == StreamStatus(False, "B is gone", "shared")
    assert h.thread.is_alive() and not backend.is_open
    h.send(AudioConfigChanged("C", 256, "shared"))
    assert recv_non_stats(h.from_engine) == StreamStatus(True, None, "shared")
    assert backend.opens == [("Out", 48000, 256), ("C", 48000, 256)]
    out = h.pull()
    assert out is not None and np.all(out == 0.25)  # no FullSync was sent
    h.stop()


def test_stream_that_stops_after_opening_is_reported_once_and_pumped(harness):
    backend = FakeAudioBackend()
    h = harness(backend, engine_class=_render_threads())
    h.ready()
    time.sleep(0.15)  # a fresh open is not reported dead
    assert backend.is_open and h.engine.render_threads == []
    backend.active = False  # device unplugged
    assert recv_non_stats(h.from_engine) == StreamStatus(
        False, "audio stream stopped", "shared")
    assert not backend.is_open
    assert wait_until(lambda: h.engine.render_threads, timeout=0.5)  # idle pump
    time.sleep(0.2)
    later = []
    while h.from_engine.poll(0):
        later.append(h.from_engine.recv())
    assert all(isinstance(m, Stats) for m in later)  # reported once
    h.send(AudioConfigChanged("Other", 256, "shared"))
    assert recv_non_stats(h.from_engine) == StreamStatus(True, None, "shared")
    assert backend.is_open and backend.active
    h.stop()


def test_render_panic_sends_failed_and_closes_backend_then_engine(harness):
    backend = FakeAudioBackend()
    order = []

    class Panicking(FakeNativeEngine):
        def close(self):
            order.append(("engine", backend.is_open))
            super().close()

    h = harness(backend, engine_class=Panicking)
    h.ready()
    h.engine.poisoned = True
    assert recv_non_stats(h.from_engine) == Failed(
        "sound engine crashed (render panic); see the engine log")
    h.thread.join(5.0)
    assert not h.thread.is_alive()
    assert backend.closes == 1
    assert order == [("engine", False)]  # backend closed first


def test_audio_config_change_reopens_without_touching_the_core(harness):
    h = harness()
    h.ready()
    h.play_note()
    before = len(h.engine.calls)
    h.send(AudioConfigChanged("New", 1024, "shared"))
    assert recv_non_stats(h.from_engine) == StreamStatus(True, None, "shared")
    assert h.backend.opens == [("Out", 48000, 256), ("New", 48000, 1024)]
    assert h.backend.closes == 1
    names = [name for name, _args in h.engine.calls[before:]]
    assert "release_all" not in names and "remove_source" not in names
    h.stop()


def test_audio_config_change_passes_the_new_driver(harness):
    h = harness()
    h.ready()
    h.send(AudioConfigChanged(None, 512, DRIVER_WASAPI_EXCLUSIVE))
    assert recv_non_stats(h.from_engine) == StreamStatus(True, None, DRIVER_WASAPI_EXCLUSIVE)
    assert h.backend.opens[-1] == (None, 48000, 512)
    assert h.backend.last_exclusive is True
    h.stop()


def test_new_sample_rate_reopens_backend(harness):
    h = harness()
    h.ready()
    h.send(SettingsChanged(44100, 256, 0.5))
    assert recv_non_stats(h.from_engine) == StreamStatus(True, None, "shared")
    assert h.backend.opens == [("Out", 48000, 256), ("Out", 44100, 256)]
    assert h.backend.is_open
    assert h.engine.sample_rate == 44100
    # The engine keeps playing at the new rate.
    h.play_note()
    h.stop()


def test_same_sample_rate_does_not_reopen(harness):
    h = harness()
    h.ready()
    h.send(SettingsChanged(48000, 128, 0.5))
    h.play_note()  # later messages prove the settings were handled
    assert len(h.backend.opens) == 1
    assert h.backend.closes == 0
    assert ("set_master", (0.5,)) in h.engine.calls
    h.stop()


def test_settings_reach_the_engine_before_backend_opens(harness):
    backend = FakeAudioBackend()
    seen = []

    class Recording(FakeNativeEngine):
        def set_max_polyphony(self, n):
            seen.append((n, len(backend.opens)))
            super().set_max_polyphony(n)

    h = harness(backend, SoundSettings(device="Out", buffer_size=256,
                                       sample_rate=48000, max_polyphony=96),
                engine_class=Recording)
    h.ready()
    assert (96, 0) in seen
    assert h.engines[0].sample_rate == 48000
    h.stop()


def test_note_after_full_sync_produces_stereo_audio(harness):
    h = harness()
    h.ready()
    assert np.all(h.pull() == 0.0)
    out = h.play_note()
    assert out.dtype == np.float32
    assert out.shape == (256, 2)
    assert np.all(out[:, 0] == 0.25) and np.all(out[:, 1] == 0.25)
    h.stop()


def test_exclusive_driver_is_passed_to_the_backend(harness):
    settings = SoundSettings(device="Out", buffer_size=256, sample_rate=48000,
                             driver=DRIVER_WASAPI_EXCLUSIVE)
    h = harness(settings=settings)
    h.ready(StreamStatus(True, None, DRIVER_WASAPI_EXCLUSIVE))
    assert h.backend.last_exclusive is True
    h.stop()
    h2 = harness()
    h2.ready()
    assert h2.backend.last_exclusive is False
    h2.stop()


def test_missing_native_module_sends_failed(harness):
    text = "The native sound engine could not be imported. Build it with: python tools/build_engine.py"

    class Missing(FakeNativeEngine):
        def __init__(self, *args):
            raise NativeEngineUnavailable(text)

    h = harness(engine_class=Missing)
    received = [recv(h.from_engine) for _ in range(2)]
    assert received == STAGES[:1] + [Failed(text)]
    h.thread.join(5.0)
    assert not h.thread.is_alive()
    assert h.backend.opens == []


def test_core_error_on_the_control_thread_keeps_running(harness):
    h = harness()
    h.ready()
    h.send(KeyboardsChanged((("broken",),)))  # malformed: handle raises
    h.play_note()
    assert h.thread.is_alive()
    h.stop()


def test_render_exception_outputs_silence_and_counts_underrun(harness):
    class FailsOnce(FakeNativeEngine):
        failed = False

        def render(self, out):
            if not FailsOnce.failed:
                FailsOnce.failed = True
                out[...] = 1.0  # partly written before the error
                raise RuntimeError("render broke")
            super().render(out)

    h = harness(engine_class=FailsOnce)
    h.ready()
    out = h.pull()
    assert out.shape == (256, 2) and np.all(out == 0.0)
    h.play_note()
    assert wait_until(lambda: recv_stats(h).underruns >= 1)
    h.stop()


def _render_threads(engine_class=FakeNativeEngine):
    class ThreadRecording(engine_class):
        def __init__(self, *args):
            super().__init__(*args)
            self.render_threads = []

        def render(self, out):
            self.render_threads.append(threading.current_thread())
            super().render(out)
    return ThreadRecording


def test_idle_pump_drains_commands_while_the_stream_is_closed(harness):
    h = harness(FakeAudioBackend(fail_on_open=RuntimeError("no such device")),
                engine_class=_render_threads())
    h.ready(StreamStatus(False, "no such device", "shared"))
    engine = h.engine
    assert wait_until(lambda: engine.render_threads and engine.named("flush"),
                      timeout=0.5)
    assert all(t is h.thread for t in engine.render_threads)
    assert engine.named("render")[0] == (256,)
    h.stop()


def test_idle_pump_runs_after_a_failed_reopen_and_stops_after_recovery(harness):
    backend = FakeAudioBackend(fail_on_attempts={2: RuntimeError("gone")})
    h = harness(backend, engine_class=_render_threads())
    h.ready()
    engine = h.engine
    time.sleep(0.15)
    assert engine.render_threads == []
    h.send(AudioConfigChanged("B", 256, "shared"))
    assert recv_non_stats(h.from_engine) == StreamStatus(False, "gone", "shared")
    assert wait_until(lambda: engine.render_threads, timeout=0.5)
    h.send(AudioConfigChanged("C", 256, "shared"))
    assert recv_non_stats(h.from_engine) == StreamStatus(True, None, "shared")
    time.sleep(0.1)  # a pump turn already under way may finish
    count = len(engine.render_threads)
    time.sleep(0.2)
    assert len(engine.render_threads) == count
    h.stop()


def test_no_idle_pump_while_the_stream_is_open(harness):
    h = harness(engine_class=_render_threads())
    h.ready()
    h.play_note()
    time.sleep(0.3)
    engine = h.engine
    assert engine.render_threads
    assert all(t is threading.current_thread() for t in engine.render_threads)
    assert engine.named("flush")  # flushed on every loop turn
    h.stop()


def test_stats_carry_active_pipes_and_limiter_flag(harness):
    class Limiting(FakeNativeEngine):
        limiter_hits = 0

        def stats(self):
            stats = super().stats()
            return SimpleNamespace(**{**vars(stats), "limiter_hits": self.limiter_hits})

    h = harness(engine_class=Limiting)
    h.ready()
    h.play_note()
    assert wait_until(lambda: recv_stats(h) == Stats(1, 0, False))
    while h.from_engine.poll(0):  # drop ticks buffered while the test waited
        h.from_engine.recv()
    h.engine.limiter_hits = 3
    assert recv_stats(h) == Stats(1, 0, True)
    assert recv_stats(h) == Stats(1, 0, False)  # no new hits since
    h.stop()


def test_limiter_flag_is_set_once_per_rise(harness):
    class Limiting(FakeNativeEngine):
        limiter_hits = 0

        def stats(self):
            stats = super().stats()
            return SimpleNamespace(**{**vars(stats), "limiter_hits": self.limiter_hits})

    h = harness(engine_class=Limiting)
    h.ready()
    first = recv_stats(h)
    assert first == Stats(0, 0, False)
    h.engine.limiter_hits = 3
    flags = [recv_stats(h).limiter_active for _ in range(4)]
    assert flags.count(True) == 1
    assert flags[-1] is False
    h.stop()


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


@pytest.mark.slow
@pytest.mark.parametrize("target", [run_sound_process, entry_run])
def test_real_spawned_process_starts_and_shuts_down(target):
    ctx = multiprocessing.get_context("spawn")
    engine_in, to_engine = ctx.Pipe(duplex=False)
    from_engine, engine_out = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=target,
                       args=(engine_in, engine_out, SoundSettings(),
                             make_fake_backend, make_fake_engine),
                       daemon=True)
    proc.start()
    try:
        received = [recv(from_engine, 120.0) for _ in range(5)]
        assert received == STAGES + [StreamStatus(True, None, "shared"), Ready()]
        to_engine.send(Shutdown())
        proc.join(5.0)
        assert not proc.is_alive()
        assert proc.exitcode == 0
    finally:
        if proc.is_alive():
            proc.kill()
            proc.join()


class _FakeWasapiSettings:
    def __init__(self, exclusive=False):
        self.exclusive = exclusive


class _FakeStream:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.active = False

    def start(self):
        self.active = True

    def stop(self):
        pass

    def close(self):
        pass


def _fake_sd(hostapis, max_output_channels=2):
    class FakeSd:
        WasapiSettings = _FakeWasapiSettings
        streams = []

        @staticmethod
        def query_hostapis():
            return hostapis

        @staticmethod
        def query_devices(device=None, kind=None):
            return {"name": "Speakers", "hostapi": 0,
                    "max_output_channels": max_output_channels}

        @staticmethod
        def OutputStream(**kwargs):
            s = _FakeStream(**kwargs)
            FakeSd.streams.append(s)
            return s
    return FakeSd


def _open_with(monkeypatch, sd, exclusive, render=None):
    import sys
    from sound.process import SoundDeviceBackend
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    backend = SoundDeviceBackend()
    backend.open(None, 48000, 256, render or (lambda out: None), exclusive=exclusive)
    return backend, sd.streams[-1].kwargs


def test_backend_passes_wasapi_exclusive_settings(monkeypatch):
    sd = _fake_sd([{"name": "Windows WASAPI", "default_output_device": 0}])
    _backend, kwargs = _open_with(monkeypatch, sd, True)
    assert isinstance(kwargs["extra_settings"], _FakeWasapiSettings)
    assert kwargs["extra_settings"].exclusive is True
    assert kwargs["device"] == 0
    assert _open_with(monkeypatch, sd, False)[1]["extra_settings"] is None


def test_backend_exclusive_without_wasapi_raises(monkeypatch):
    sd = _fake_sd([{"name": "MME", "default_output_device": 0}])
    with pytest.raises(RuntimeError, match="WASAPI is not available"):
        _open_with(monkeypatch, sd, True)


@pytest.mark.parametrize("available, expected", [(1, 1), (2, 2), (8, 2)])
def test_backend_opens_at_most_two_channels(monkeypatch, available, expected):
    sd = _fake_sd([{"name": "MME", "default_output_device": 0}], available)
    _backend, kwargs = _open_with(monkeypatch, sd, False)
    assert kwargs["channels"] == expected
    assert kwargs["dtype"] == "float32"


def test_backend_callback_renders_into_outdata_in_place(monkeypatch):
    got = []
    sd = _fake_sd([{"name": "MME", "default_output_device": 0}])
    backend, kwargs = _open_with(monkeypatch, sd, False,
                                 render=lambda out: (got.append(out), out.fill(0.5)))
    outdata = np.zeros((256, 2), np.float32)
    kwargs["callback"](outdata, 256, None, SimpleNamespace(output_underflow=False))
    assert len(got) == 1 and got[0] is outdata
    assert np.all(outdata == 0.5)
    assert backend.underruns == 0


def test_backend_is_active_follows_the_stream(monkeypatch):
    sd = _fake_sd([{"name": "MME", "default_output_device": 0}])
    import sys
    from sound.process import SoundDeviceBackend
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    backend = SoundDeviceBackend()
    assert backend.is_active() is False
    backend.open(None, 48000, 256, lambda out: None)
    stream = sd.streams[-1]
    stream.active = True
    assert backend.is_active() is True
    stream.active = False  # PortAudio stopped it (device gone)
    assert backend.is_active() is False
    backend.close()
    assert backend.is_active() is False


def _recording_sd(log, terminate_error=None, init_errors=0):
    """Fake ``sounddevice`` that logs close, PortAudio re-init and device
    resolution in order."""
    sd = _fake_sd([{"name": "MME", "default_output_device": 0}])
    state = {"init_errors": init_errors}

    class Stream(_FakeStream):
        def close(self):
            log.append("close")

    def output_stream(**kwargs):
        s = Stream(**kwargs)
        sd.streams.append(s)
        return s

    def terminate():
        log.append("terminate")
        if terminate_error:
            raise terminate_error

    def initialize():
        log.append("initialize")
        if state["init_errors"]:
            state["init_errors"] -= 1
            raise RuntimeError("Pa_Initialize failed")

    def query_devices(device=None, kind=None):
        log.append("query")
        return {"name": "Speakers", "hostapi": 0, "max_output_channels": 2}

    sd.OutputStream = staticmethod(output_stream)
    sd._terminate = staticmethod(terminate)
    sd._initialize = staticmethod(initialize)
    sd.query_devices = staticmethod(query_devices)
    return sd


def test_backend_reopen_reinitialises_portaudio_after_close(monkeypatch):
    """sounddevice enumerates devices once per PortAudio init: a reopen in
    the same process must re-init after the old stream is closed and before
    the device is resolved (unplug/replug, new Windows default)."""
    log = []
    backend, _ = _open_with(monkeypatch, _recording_sd(log), False)
    assert log == ["terminate", "initialize", "query"]
    log.clear()
    backend.open(None, 48000, 256, lambda out: None)
    assert log == ["close", "terminate", "initialize", "query"]


def test_backend_terminate_failure_still_initialises_and_opens(monkeypatch):
    """Pa_Terminate fails when PortAudio is already down (an earlier
    re-init failed): initialising again brings it back."""
    log = []
    _open_with(monkeypatch, _recording_sd(log, RuntimeError("not init")), False)
    assert log == ["terminate", "initialize", "query"]


def test_backend_reinit_retries_initialize_once(monkeypatch):
    log = []
    _open_with(monkeypatch, _recording_sd(log, init_errors=1), False)
    assert log == ["terminate", "initialize", "initialize", "query"]


def test_backend_open_reports_portaudio_left_down(monkeypatch):
    log = []
    with pytest.raises(RuntimeError, match="Pa_Initialize failed"):
        _open_with(monkeypatch, _recording_sd(log, init_errors=2), False)
    assert log == ["terminate", "initialize", "initialize"]


def test_backend_callback_counts_underflow_and_render_errors(monkeypatch):
    def broken(out):
        out.fill(1.0)
        raise RuntimeError("boom")

    sd = _fake_sd([{"name": "MME", "default_output_device": 0}])
    backend, kwargs = _open_with(monkeypatch, sd, False, render=broken)
    outdata = np.zeros((64, 2), np.float32)
    kwargs["callback"](outdata, 64, None, SimpleNamespace(output_underflow=True))
    assert np.all(outdata == 0.0)
    assert backend.underruns == 2


def test_control_thread_runs_idle_when_the_inbox_is_empty(harness, monkeypatch):
    import sound.process as process_module

    seen = []

    class IdleCore(process_module.SoundEngineCore):
        def handle(self, message):
            seen.append(("handle", type(message).__name__))
            super().handle(message)

        def idle(self, budget_s):
            seen.append(("idle", budget_s))
            return False

    monkeypatch.setattr(process_module, "SoundEngineCore", IdleCore)
    h = harness()
    h.ready()
    h.send(SYNC)
    assert wait_until(lambda: ("handle", "FullSync") in seen)
    assert wait_until(lambda: seen.index(("handle", "FullSync")) < len(seen) - 1
                      and ("idle", process_module.IDLE_BUDGET_S) in seen[seen.index(("handle", "FullSync")):])
    h.stop()


def test_control_thread_waits_when_idle_has_no_work(harness, monkeypatch):
    import sound.process as process_module

    count = [0]

    class NoWorkCore(process_module.SoundEngineCore):
        def idle(self, budget_s):
            count[0] += 1
            return False

    monkeypatch.setattr(process_module, "SoundEngineCore", NoWorkCore)
    h = harness()
    h.ready()
    time.sleep(0.5)
    # One pass per 0.05 s wait, never a busy loop.
    assert 1 <= count[0] <= 14
    h.stop()


def _sampler_sync(sample, mode="sampler"):
    return FullSync(
        voices=(VoiceAdded(1, "Principal", "principal", "8", sample),),
        keyboards=KeyboardsChanged((("GO", 1, (1,)),)),
        drawn=DrawnState(frozenset({1})), mode=mode)


def _wait_message(h, kind, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if h.from_engine.poll(0.05):
            msg = h.from_engine.recv()
            if isinstance(msg, kind):
                return msg
    raise AssertionError(f"no {kind.__name__} from the sound process")


def test_loader_reports_reach_the_outbox(harness):
    h = harness()
    h.ready()
    h.send(SamplerConfig("", 16, 75))
    h.send(_sampler_sync(VoiceSample("nope", "imp/nope.voice")))
    assert _wait_message(h, LoadFinished) == LoadFinished(1, "ok", "")
    status = _wait_message(h, SamplerStatus)
    assert status.voices == ((1, "loading"),) or status.voices == ((1, "missing-voice"),)
    h.stop()


def test_idle_pump_frees_loader_sources_while_the_stream_is_closed(harness, mini_library,
                                                                   monkeypatch):
    from sound import sample_loader
    from tests.sound.fakes import FakeProbe
    monkeypatch.setattr(sample_loader, "PsutilProbe", lambda: FakeProbe())  # not this machine's RAM
    h = harness(FakeAudioBackend(fail_on_open=RuntimeError("no such device")))
    h.ready(StreamStatus(False, "no such device", "shared"))
    ref = mini_library.refs["Principal 8"]
    h.send(SamplerConfig(str(mini_library.library.root), 16, 75))
    h.send(_sampler_sync(VoiceSample(ref.voice_id, ref.rel_path)))
    assert _wait_message(h, LoadFinished).status == "ok"
    engine = h.engine
    assert engine.named("add_sample")
    mark = len(engine.calls)
    h.send(_sampler_sync(None, mode="synth"))  # leaving sampler mode frees the bank
    assert wait_until(lambda: [c for c, _ in engine.calls[mark:]].count("remove_source")
                      >= len(engine.named("add_sample")), timeout=2.0)

    def freed():
        names = [c for c, _ in engine.calls[mark:]]
        last_remove = max(i for i, n in enumerate(names) if n == "remove_source")
        return "render" in names[last_remove:] and "flush" in names[last_remove:]

    assert wait_until(freed, timeout=0.5)
    assert engine.source_bytes == 0
    h.stop()


def test_shutdown_stops_the_loader_before_closing_the_engine(harness, monkeypatch):
    order = []
    from sound import sampler_part

    class RecordingSampleLoader(sampler_part.SampleLoader):
        def stop(self, timeout=2.0):
            order.append("loader.stop")
            super().stop(timeout)

    class RecordingEngine(FakeNativeEngine):
        def close(self):
            order.append("engine.close")
            super().close()

    monkeypatch.setattr(sampler_part, "SampleLoader", RecordingSampleLoader)
    h = harness(engine_class=RecordingEngine)
    h.ready()
    h.stop()
    assert order == ["loader.stop", "engine.close"]


def test_stats_carry_the_output_peak(harness):
    h = harness()
    h.ready()
    h.engine.output_peak_milli = 420
    assert wait_until(lambda: recv_stats(h).peak == pytest.approx(0.42))
    h.stop()


def recv_analysis(h, timeout=3.0):
    while True:
        msg = recv(h.from_engine, timeout)
        if isinstance(msg, Analysis):
            return msg


def test_analysis_only_while_watched(harness):
    h = harness()
    h.ready()
    time.sleep(0.2)
    while h.from_engine.poll(0):
        assert not isinstance(h.from_engine.recv(), Analysis)
    h.send(AnalysisWatch(True, False))
    first = recv_analysis(h)
    assert len(first.dry) == 96 and first.wet == ()
    h.send(AnalysisWatch(True, True))
    assert wait_until(lambda: len(recv_analysis(h).wet) == 96)
    h.send(AnalysisWatch(False, False))
    time.sleep(0.2)
    while h.from_engine.poll(0):
        h.from_engine.recv()
    time.sleep(0.2)
    while h.from_engine.poll(0):
        assert not isinstance(h.from_engine.recv(), Analysis)
    assert h.engine.named("set_tap")[-1] == (False,)


def test_no_stream_sends_the_floor(harness):
    h = harness(FakeAudioBackend(fail_on_open=RuntimeError("no device")))
    h.ready(StreamStatus(False, "no device", "shared"))
    h.send(AnalysisWatch(True, False))
    msg = recv_analysis(h)
    assert set(msg.dry) == {-90.0} and (msg.left, msg.right) == (0.0, 0.0)


class BurstyTapEngine(FakeNativeEngine):
    """A big audio buffer: frames arrive in only one analysis tick of three."""

    calls_of_tap = 0

    def read_tap(self, out) -> int:
        self.calls_of_tap += 1
        if self.calls_of_tap % 3:
            return 0
        out[:4096] = 0.5 * np.sin(2 * np.pi * np.arange(4096) / 48)[:, None]  # 1 kHz
        return 4096


def test_spectrum_holds_between_large_buffers(harness):
    h = harness(engine_class=BurstyTapEngine)
    h.ready()
    h.send(AnalysisWatch(True, False))
    wait_until(lambda: max(recv_analysis(h).dry) > -90.0)
    assert all(max(recv_analysis(h).dry) > -90.0 for _ in range(12))
