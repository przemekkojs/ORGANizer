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

from sound.expression import (DEFAULT_SWELL_DEPTH_DB, DEFAULT_SWELL_SHAPE,
                              DEFAULT_TREMOLO, OPEN_SWELL, swell_params,
                              tremolo_depths)
import numpy as np

from sound.sources import PcmData, SourceRef, SynthData, TableData
from sound.spatial import NEUTRAL_CUES, BusCues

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
BUS_LOW_SHELF = 9
BUS_HIGH_SHELF = 10
BUS_DELAY = 11
BUS_SEND = 12

Key = tuple[str, int, int]
Uploader = Callable[[Any, object], int]  # (engine, data) -> source id


def _upload_table(engine, data: TableData) -> int:
    return engine.add_table(data.table, data.attack_ms, data.release_ms)


def _upload_synth(engine, data: SynthData) -> int:
    # The live parameter block is numbered by the voice.
    return engine.add_synth(data.tables, data.statics, data.block, data.sample_rate,
                            data.block)


def _upload_pcm(engine, data: PcmData) -> int:
    return engine.add_pcm(data.samples, data.sample_rate, data.loop, data.release_ms,
                          data.voice)


UPLOADERS: dict[type, Uploader] = {
    TableData: _upload_table,
    SynthData: _upload_synth,
    PcmData: _upload_pcm,
    # A preloaded engine source: its owner (the sample loader) frees it.
    SourceRef: lambda _engine, data: data.source_id,
}


def register_uploader(kind: type, upload: Uploader) -> None:
    UPLOADERS[kind] = upload


def _clamp_pan(pan: float) -> float:
    return max(-1.0, min(1.0, pan))


class NativeMixer:
    # Shared by every mixer of the process: a mixer that replaces another on
    # the same engine must not reuse a handle that is still releasing.
    _handles = itertools.count(1)

    def __init__(self, engine, sample_rate: int, max_polyphony: int) -> None:
        self._engine = engine
        self.sample_rate = int(sample_rate)
        self._held: dict[Key, tuple[int, ...]] = {}
        self._layer_pans: dict[Key, tuple[float, ...]] = {}  # of the held keys
        self._sources: dict[Hashable, int] = {}
        self._buses: dict[str, int] = {}
        engine.set_sample_rate(self.sample_rate)
        engine.set_max_polyphony(int(max_polyphony))
        # Bus state lives in the engine and outlives a replaced mixer.
        for bus in range(MAX_BUSES):
            self._reset_bus(bus)

    def note_on(self, key: Key, pipe, gain: float = DEFAULT_GAIN, pan: float = 0.0) -> None:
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
                               gain * layer.gain, _clamp_pan(layer.pan + pan),
                               layer.release_limit_ms,
                               **({} if layer.lfo else {"lfo": False}))
            handles.append(handle)
        self._held[key] = tuple(handles)
        self._layer_pans[key] = tuple(layer.pan for layer, _source_id in layers)

    def set_pan(self, key: Key, pan: float) -> None:
        """Move a held key's pipe; released instances keep their place."""
        for handle, layer_pan in zip(self._held.get(key, ()), self._layer_pans.get(key, ())):
            self._engine.set_pan(handle, _clamp_pan(layer_pan + pan))

    def set_release_limit(self, key: Key, release_limit_ms: float) -> None:
        """New release limit (0 = full) of a held key, heard when it is released."""
        for handle in self._held.get(key, ()):
            self._engine.set_release_limit(handle, release_limit_ms)

    def set_placement(self, keyboard_id: str, cues: BusCues) -> None:
        self._set_cues(self.bus_for(keyboard_id), cues)

    def _set_cues(self, bus: int, cues: BusCues) -> None:
        for param, value in (
                (BUS_GAIN, cues.gain),
                (BUS_LOW_SHELF, cues.low_db),
                (BUS_HIGH_SHELF, cues.high_db),
                (BUS_DELAY, cues.delay_ms),
                (BUS_SEND, cues.send)):
            self._engine.set_bus_param(bus, param, value)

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
        self._layer_pans.pop(key, None)
        for handle in self._held.pop(key, ()):
            self._engine.release(handle)

    def release_all(self) -> None:
        self._engine.release_all()
        self._held.clear()
        self._layer_pans.clear()

    def set_master(self, value: float) -> None:
        self._engine.set_master(value)

    def set_treble(self, hz: float, cut_db: float) -> None:
        self._engine.set_treble(float(hz), float(cut_db))

    def set_max_polyphony(self, n: int) -> None:
        self._engine.set_max_polyphony(int(n))

    def set_reverb(self, left, right) -> None:
        """Install the room impulse (pass the same array twice for mono)."""
        self._engine.set_reverb(np.ascontiguousarray(left, dtype=np.float32),
                                np.ascontiguousarray(right, dtype=np.float32))

    def clear_reverb(self) -> None:
        self._engine.clear_reverb()

    def set_reverb_width(self, width: float) -> None:
        """0 mono, 1 unchanged, up to 2."""
        self._engine.set_reverb_width(float(width))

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
                       tremolo_rate_hz: float | None = None,
                       tremolo_depth_cents: float | None = None,
                       swell_depth_db: float | None = None,
                       swell_shape: str | None = None, **_extra) -> None:
        bus = self.bus_for(keyboard_id)
        self._set_swell(bus, swell_params(
            swell,
            DEFAULT_SWELL_DEPTH_DB if swell_depth_db is None else swell_depth_db,
            DEFAULT_SWELL_SHAPE if swell_shape is None else swell_shape))
        self._engine.set_bus_param(bus, BUS_TREMOLO_ON, float(bool(tremolo)))
        rate = DEFAULT_TREMOLO.rate_hz if tremolo_rate_hz is None else tremolo_rate_hz
        self._engine.set_bus_param(bus, BUS_TREMOLO_RATE, float(rate))
        # Always all three, so a reset restores the defaults.
        for param, value in zip(
                (BUS_TREMOLO_PITCH, BUS_TREMOLO_AMP, BUS_TREMOLO_TONE),
                tremolo_depths(tremolo_depth_cents)):
            self._engine.set_bus_param(bus, param, value)

    def _set_swell(self, bus: int, params) -> None:
        self._engine.set_bus_param(bus, BUS_SWELL_GAIN, params.gain)
        self._engine.set_bus_param(bus, BUS_SWELL_CUTOFF, params.cutoff_hz)
        self._engine.set_bus_param(bus, BUS_SWELL_WET, params.wet)

    def _reset_bus(self, bus: int) -> None:
        self._set_cues(bus, NEUTRAL_CUES)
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
