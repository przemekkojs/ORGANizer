"""The core's mixer on top of the Rust engine (``organ_engine.Engine``).

Keys are ``(keyboard_id, voice_id, note)``. A key holds one engine handle per
pipe layer while pressed; a released instance finishes on its own, so a
re-press starts new handles. Sources are uploaded once per
``Layer.source_key``, which is ``(kind, voice_id, note, ...)``. Used only from
the engine control thread.
"""
from __future__ import annotations

import itertools
from collections.abc import Callable, Hashable
from typing import Any

from sound.expression import DEFAULT_TREMOLO, OPEN_SWELL, swell_params
import numpy as np

from sound.samples import SourceRef
from sound.sources import SynthData, TableData

# Per-pipe gain: one 8' pipe sounds at about -33 dBFS RMS (0.02-0.04), so a
# large chord stays below the engine's limiter.
DEFAULT_GAIN = 0.05
MAX_BUSES = 8  # organ_engine.MAX_BUSES
# organ_engine.BUS_*
BUS_GAIN = 0
BUS_SWELL_GAIN = 1
BUS_SWELL_CUTOFF = 2
BUS_SWELL_WET = 3
BUS_TREMOLO_ON = 4
BUS_TREMOLO_RATE = 5
BUS_TREMOLO_PITCH = 6
BUS_TREMOLO_AMP = 7
BUS_TREMOLO_TONE = 8

Key = tuple[str, int, int]
Uploader = Callable[[Any, object], int]  # (engine, data) -> source id


def _upload_table(engine, data: TableData) -> int:
    return engine.add_table(data.table, data.attack_ms, data.release_ms)


def _upload_synth(engine, data: SynthData) -> int:
    return engine.add_synth(data.tables, data.statics, data.block, data.sample_rate)


UPLOADERS: dict[type, Uploader] = {
    TableData: _upload_table,
    SynthData: _upload_synth,
    # A preloaded engine source: its owner (the sample loader) frees it.
    SourceRef: lambda _engine, data: data.source_id,
}


def register_uploader(kind: type, upload: Uploader) -> None:
    UPLOADERS[kind] = upload


class NativeMixer:
    # Shared by every mixer of the process: a mixer that replaces another on
    # the same engine must not reuse a handle that is still releasing.
    _handles = itertools.count(1)

    def __init__(self, engine, sample_rate: int, max_polyphony: int) -> None:
        self._engine = engine
        self.sample_rate = int(sample_rate)
        self._held: dict[Key, tuple[int, ...]] = {}
        self._sources: dict[Hashable, int] = {}
        self._buses: dict[str, int] = {}
        engine.set_sample_rate(self.sample_rate)
        engine.set_max_polyphony(int(max_polyphony))
        # Bus state lives in the engine and outlives a replaced mixer.
        for bus in range(MAX_BUSES):
            self._reset_bus(bus)

    def note_on(self, key: Key, pipe, gain: float = DEFAULT_GAIN) -> None:
        if not pipe.audible:
            return
        # Upload first: a failure leaves no half-started key.
        layers = [(layer, self._source(layer)) for layer in pipe.layers()]
        self.note_off(key)
        bus = self.bus_for(key[0])
        handles = []
        for layer, source_id in layers:
            handle = next(self._handles)
            self._engine.start(handle, source_id, bus, layer.rate,
                               gain * layer.gain, layer.pan)
            handles.append(handle)
        self._held[key] = tuple(handles)

    def prepare(self, pipe) -> None:
        """Upload every layer's source without starting it."""
        if not pipe.audible:
            return
        for layer in pipe.layers():
            self._source(layer)

    def set_param_block(self, block: int, values, glide: bool = True) -> None:
        self._engine.set_param_block(int(block), np.asarray(values, dtype=np.float32),
                                     bool(glide))

    def note_off(self, key: Key) -> None:
        for handle in self._held.pop(key, ()):
            self._engine.release(handle)

    def release_all(self) -> None:
        self._engine.release_all()
        self._held.clear()

    def set_master(self, value: float) -> None:
        self._engine.set_master(value)

    def set_max_polyphony(self, n: int) -> None:
        self._engine.set_max_polyphony(int(n))

    def set_reverb(self, left, right) -> None:
        """Install the room impulse (pass the same array twice for mono)."""
        self._engine.set_reverb(np.ascontiguousarray(left, dtype=np.float32),
                                np.ascontiguousarray(right, dtype=np.float32))

    def clear_reverb(self) -> None:
        self._engine.clear_reverb()

    def set_mix(self, dry: float, room: float) -> None:
        """Linear dry and room gains."""
        self._engine.set_mix(float(dry), float(room))

    def is_sounding(self, key: Key) -> bool:
        return key in self._held

    @property
    def active_count(self) -> int:
        return self._engine.stats().active

    def bus_for(self, keyboard_id: str) -> int:
        bus = self._buses.get(keyboard_id)
        if bus is None:
            used = set(self._buses.values())
            # Lowest free bus; past MAX_BUSES keyboards share the last one.
            bus = self._buses[keyboard_id] = next(
                (i for i in range(MAX_BUSES) if i not in used), MAX_BUSES - 1)
        return bus

    def release_bus(self, keyboard_id: str) -> None:
        """Forget a removed keyboard and reset its bus for the next one."""
        bus = self._buses.pop(keyboard_id, None)
        if bus is not None and bus not in self._buses.values():
            self._reset_bus(bus)

    def set_modulation(self, keyboard_id: str, swell: int | None, tremolo: bool,
                       tremolo_rate_hz: float | None = None, **_extra) -> None:
        bus = self.bus_for(keyboard_id)
        self._set_swell(bus, swell_params(swell))
        self._engine.set_bus_param(bus, BUS_TREMOLO_ON, float(bool(tremolo)))
        rate = DEFAULT_TREMOLO.rate_hz if tremolo_rate_hz is None else tremolo_rate_hz
        self._engine.set_bus_param(bus, BUS_TREMOLO_RATE, float(rate))

    def _set_swell(self, bus: int, params) -> None:
        self._engine.set_bus_param(bus, BUS_SWELL_GAIN, params.gain)
        self._engine.set_bus_param(bus, BUS_SWELL_CUTOFF, params.cutoff_hz)
        self._engine.set_bus_param(bus, BUS_SWELL_WET, params.wet)

    def _reset_bus(self, bus: int) -> None:
        self._engine.set_bus_param(bus, BUS_GAIN, 1.0)
        self._set_swell(bus, OPEN_SWELL)
        for param, value in (
                (BUS_TREMOLO_ON, 0.0),
                (BUS_TREMOLO_RATE, DEFAULT_TREMOLO.rate_hz),
                (BUS_TREMOLO_PITCH, DEFAULT_TREMOLO.pitch_cents),
                (BUS_TREMOLO_AMP, DEFAULT_TREMOLO.amp_depth),
                (BUS_TREMOLO_TONE, DEFAULT_TREMOLO.tone_depth)):
            self._engine.set_bus_param(bus, param, value)

    def remove_sources(self, predicate: Callable[[Hashable], bool]) -> int:
        keys = [key for key in self._sources if predicate(key)]
        for key in keys:
            self._engine.remove_source(self._sources.pop(key))
        return len(keys)

    def close(self) -> None:
        """Release everything and free the sources; the engine stays open."""
        self.release_all()
        self.remove_sources(lambda _key: True)

    def _source(self, layer) -> int:
        source_id = self._sources.get(layer.source_key)
        if source_id is None:
            data = layer.build()
            upload = UPLOADERS.get(type(data))
            if upload is None:
                raise TypeError(f"no uploader for source data {type(data).__name__}")
            source_id = upload(self._engine, data)
            if not isinstance(data, SourceRef):  # foreign sources are never removed here
                self._sources[layer.source_key] = source_id
        return source_id
