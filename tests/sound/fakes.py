"""Test doubles for the sound package."""
from __future__ import annotations

import itertools
import threading
from types import SimpleNamespace

import numpy as np

from sound.native_mixer import DEFAULT_GAIN


class RecordingMixer:
    """Records calls and tracks which keys sound, without any audio."""

    def __init__(self, sample_rate: int, max_polyphony: int):
        self.sample_rate = sample_rate
        self.max_polyphony = max_polyphony
        self.master = 1.0
        self.calls: list[tuple] = []
        self.sounding: dict = {}
        self.closed = False
        self.tremolo_rates: dict = {}
        self.tremolo_depths: dict = {}
        self.removed: list = []  # the predicates given to remove_sources
        self.gains: dict = {}
        self.pans: dict = {}
        self.placements: dict = {}

    def note_on(self, key, pipe, gain: float = DEFAULT_GAIN, pan: float = 0.0) -> None:
        self.calls.append(("on", key, pipe))
        self.gains[key] = gain
        self.pans[key] = pan
        self.sounding[key] = pipe

    def note_off(self, key) -> None:
        self.calls.append(("off", key))
        self.sounding.pop(key, None)

    def release_all(self) -> None:
        self.calls.append(("release_all",))
        self.sounding.clear()

    def remove_sources(self, predicate) -> int:
        self.calls.append(("remove_sources",))
        self.removed.append(predicate)
        return 0

    def close(self) -> None:
        self.calls.append(("close",))
        self.closed = True

    def prepare(self, pipe) -> None:
        self.calls.append(("prepare", pipe))

    def set_param_block(self, block, values, glide: bool = True) -> None:
        self.calls.append(("set_param_block", block, tuple(values), glide))

    def set_modulation(self, keyboard_id, swell, tremolo, **extra) -> None:
        self.calls.append(("set_modulation", keyboard_id, swell, tremolo))
        self.tremolo_rates[keyboard_id] = extra.get("tremolo_rate_hz")
        self.tremolo_depths[keyboard_id] = extra.get("tremolo_depth_cents")

    def set_pan(self, key, pan: float) -> None:
        self.calls.append(("set_pan", key, pan))
        self.pans[key] = pan

    def set_release_limit(self, key, release_limit_ms: float) -> None:
        self.calls.append(("set_release_limit", key, release_limit_ms))

    def set_placement(self, keyboard_id, cues) -> None:
        self.calls.append(("set_placement", keyboard_id, cues))
        self.placements[keyboard_id] = cues

    def release_bus(self, keyboard_id) -> None:
        self.calls.append(("release_bus", keyboard_id))

    def set_master(self, value: float) -> None:
        self.master = value

    def set_treble(self, hz: float, cut_db: float) -> None:
        self.treble = (hz, cut_db)

    def set_reverb(self, left, right) -> None:
        self.calls.append(("set_reverb", len(left), len(right)))

    def clear_reverb(self) -> None:
        self.calls.append(("clear_reverb",))

    def set_reverb_width(self, width: float) -> None:
        self.calls.append(("set_reverb_width", width))

    def set_mix(self, dry: float, room: float) -> None:
        self.calls.append(("set_mix", dry, room))

    def set_max_polyphony(self, n: int) -> None:
        self.max_polyphony = n

    def is_sounding(self, key) -> bool:
        return key in self.sounding

    def frequency(self, key) -> float:
        return self.sounding[key].frequency


class MixerFactory:
    def __init__(self):
        self.created: list[RecordingMixer] = []

    def __call__(self, sample_rate: int, max_polyphony: int) -> RecordingMixer:
        mixer = RecordingMixer(sample_rate, max_polyphony)
        self.created.append(mixer)
        return mixer

    @property
    def mixer(self) -> RecordingMixer:
        return self.created[-1]


class RecordingLoader:
    """Stands in for ``SampleLoader``: records jobs and cancels."""

    def __init__(self):
        self.jobs: list = []
        self.cancels = 0
        self.stopped = False

    def submit(self, job) -> None:
        self.jobs.append(job)

    def cancel(self) -> None:
        self.cancels += 1

    def stop(self, timeout: float = 2.0) -> None:
        self.stopped = True


class FakeNativeEngine:
    """The ``organ_engine.Engine`` API without Rust; records every call."""

    def __init__(self, sample_rate: int = 48000, max_polyphony: int = 256,
                 threads: int = 0, seed: int | None = None):
        self.sample_rate = sample_rate
        self.max_polyphony = max_polyphony
        self.calls: list[tuple] = []
        self.poisoned = False
        self.closed = False
        self._held: set[int] = set()
        self.dry_handles: set[int] = set()  # started with lfo=False
        self._source_ids = itertools.count(0)
        self._sources: set[int] = set()
        self.lock_code: int | None = None
        self.fail_paths: set[str] = set()
        self.source_bytes = 0
        self._source_sizes: dict[int, int] = {}
        self._pending_free: list[int] = []
        self._lock = threading.Lock()

    def _record(self, method: str, *args) -> None:
        self.calls.append((method, args))

    def named(self, method: str) -> list[tuple]:
        return [args for name, args in self.calls if name == method]

    def add_table(self, data, attack_ms: float = 8.0, release_ms: float = 60.0) -> int:
        self._record("add_table", data, attack_ms, release_ms)
        source_id = next(self._source_ids)
        self._sources.add(source_id)
        return source_id

    def add_synth(self, tables, statics, block: int, sample_rate: int,
                  voice: int | None = None) -> int:
        self._record("add_synth", tables, statics, block, sample_rate, voice)
        source_id = next(self._source_ids)
        self._sources.add(source_id)
        return source_id

    def set_tap(self, on: bool) -> None:
        self._record("set_tap", on)

    def read_tap(self, out) -> int:
        out[:256] = 0.0
        return 256

    def set_param_block(self, block: int, values, glide: bool = True) -> None:
        self._record("set_param_block", block, tuple(float(v) for v in values), glide)

    def set_source_voices(self, moves) -> None:
        self._record("set_source_voices", list(moves))

    def add_sample(self, spec: dict, voice: int = 0) -> tuple[int, int, bool, int]:
        self._record("add_sample", spec, voice)
        if spec["attack_path"] in self.fail_paths:
            raise OSError(f"cannot read {spec['attack_path']}")
        attack = spec["attack_end"] - spec["attack_start"]
        release = (spec["release_end"] - spec["release_start"]) if spec["release_path"] else 0
        channels = max(min(spec["attack_format"][1], 2),
                       min(spec["release_format"][1], 2) if spec["release_format"] else 0)
        short = sum(1 + s["end"] - s["start"] + 3 for s in spec.get("short_releases", ()))
        short += sum(1 + max(n, 2) + 3 for _, _, n in spec.get("loops", ()))
        raw = (1 + attack + 3 + 1 + release + 3 + short) * channels * (spec["storage_bits"] // 8) + 8
        size = -(-raw // 4096) * 4096
        locked = bool(spec["lock"]) and self.lock_code is None
        with self._lock:
            source_id = next(self._source_ids)
            self._sources.add(source_id)
            self._source_sizes[source_id] = size
            self.source_bytes += size
        return source_id, size, locked, self.lock_code or 0

    def remove_source(self, source_id: int) -> None:
        self._record("remove_source", source_id)
        self._sources.discard(source_id)
        self._pending_free.append(source_id)

    def start(self, handle: int, source_id: int, bus: int, rate: float,
              gain: float, pan: float = 0.0, release_limit_ms: float = 0.0,
              lfo: bool = True) -> None:
        self._record("start", handle, source_id, bus, rate, gain, pan, release_limit_ms)
        if not lfo:
            self.dry_handles.add(handle)
        self._held.add(handle)

    def set_pan(self, handle: int, pan: float) -> None:
        self._record("set_pan", handle, pan)

    def set_release_limit(self, handle: int, release_limit_ms: float) -> None:
        self._record("set_release_limit", handle, release_limit_ms)

    def release(self, handle: int) -> None:
        self._record("release", handle)
        self._held.discard(handle)

    def release_all(self) -> None:
        self._record("release_all")
        self._held.clear()

    def set_master(self, value: float) -> None:
        self._record("set_master", value)

    def set_treble(self, hz: float, cut_db: float) -> None:
        self._record("set_treble", hz, cut_db)

    def set_max_polyphony(self, n: int) -> None:
        self._record("set_max_polyphony", n)
        self.max_polyphony = n

    def set_reverb(self, left, right) -> None:
        self._record("set_reverb", len(left), len(right))

    def clear_reverb(self) -> None:
        self._record("clear_reverb")

    def set_reverb_width(self, width: float) -> None:
        self._record("set_reverb_width", width)

    def set_mix(self, dry: float, room: float) -> None:
        self._record("set_mix", dry, room)

    def set_sample_rate(self, rate: int) -> None:
        self._record("set_sample_rate", rate)
        self.sample_rate = rate

    def set_bus_param(self, bus: int, param: int, value: float) -> None:
        self._record("set_bus_param", bus, param, value)

    def flush(self) -> None:
        self._record("flush")
        for source_id in self._pending_free:
            self.source_bytes -= self._source_sizes.pop(source_id, 0)
        self._pending_free.clear()

    def render(self, out: np.ndarray) -> None:
        self._record("render", len(out))
        out[...] = 0.25 if self._held else 0.0

    def stats(self) -> SimpleNamespace:
        self._record("stats")
        return SimpleNamespace(
            active=len(self._held), stolen_total=0, limiter_hits=0, rejected=0,
            render_ns_last=0, render_ns_max=0, backlog=0,
            sources=len(self._sources), source_bytes=self.source_bytes, threads=1,
            output_peak_milli=getattr(self, "output_peak_milli", 0))

    def close(self) -> None:
        self._record("close")
        self.closed = True


def make_fake_engine(sample_rate: int, max_polyphony: int) -> FakeNativeEngine:
    """Module-level factory, so it pickles for spawn."""
    return FakeNativeEngine(sample_rate, max_polyphony)


def wait_for(predicate, timeout: float = 5.0) -> bool:
    """Poll (no Qt) until ``predicate()`` is true."""
    import time
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return predicate()


class FakeProbe:
    """A memory probe; ``available`` may be a number or a callable given the call count."""

    def __init__(self, total: int = 16 << 30, available=None):
        self._total = total
        self._available = available if available is not None else total
        self.available_calls = 0
        self.log: list[str] = []

    def total(self) -> int:
        return self._total

    def available(self) -> int:
        self.available_calls += 1
        self.log.append("available")
        if callable(self._available):
            return self._available(self.available_calls)
        return self._available


class FakeAudioBackend:
    """Audio backend without a device: tests fill buffers via ``callback``
    (the ``render`` given to ``open``, which writes ``(frames, 2)`` in place).

    ``fail_on_open`` fails every open; ``fail_on_attempts`` maps 1-based open
    attempt numbers to the exception that attempt raises. ``opens`` lists the
    successful opens only."""

    def __init__(self, fail_on_open: BaseException | None = None,
                 devices: tuple[str, ...] = ("Fake Output",),
                 fail_on_attempts: dict[int, BaseException] | None = None):
        self.fail_on_open = fail_on_open
        self.fail_on_attempts = dict(fail_on_attempts or {})
        self.devices = list(devices)
        self.attempts = 0
        self.opens: list[tuple] = []
        self.closes = 0
        self.callback = None
        self.is_open = False
        self.active = False
        self.last_exclusive = None
        self.underruns = 0

    def open(self, device, sample_rate, buffer_size, render, exclusive=False) -> None:
        self.attempts += 1
        failure = self.fail_on_attempts.get(self.attempts, self.fail_on_open)
        if failure is not None:
            raise failure
        self.last_exclusive = exclusive
        self.opens.append((device, sample_rate, buffer_size))
        self.callback = render
        self.is_open = True
        self.active = True

    def is_active(self) -> bool:
        """False once a test sets ``active = False`` (the stream died)."""
        return self.is_open and self.active

    def close(self) -> None:
        if self.is_open:
            self.closes += 1
        self.is_open = False
        self.callback = None

    def list_devices(self) -> list[str]:
        return list(self.devices)


def make_fake_backend() -> FakeAudioBackend:
    """Module-level backend factory, importable in a spawned process."""
    return FakeAudioBackend()
