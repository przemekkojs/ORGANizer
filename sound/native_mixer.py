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

from sound.sources import TableData

# Per-pipe gain: one 8' pipe sounds at about -33 dBFS RMS (0.02-0.04), so a
# large chord stays below the engine's limiter.
DEFAULT_GAIN = 0.05
MAX_BUSES = 8  # organ_engine.MAX_BUSES

Key = tuple[str, int, int]
Uploader = Callable[[Any, object], int]  # (engine, data) -> source id


def _upload_table(engine, data: TableData) -> int:
    return engine.add_table(data.table, data.attack_ms, data.release_ms)


UPLOADERS: dict[type, Uploader] = {TableData: _upload_table}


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

    def is_sounding(self, key: Key) -> bool:
        return key in self._held

    @property
    def active_count(self) -> int:
        return self._engine.stats().active

    def bus_for(self, keyboard_id: str) -> int:
        bus = self._buses.get(keyboard_id)
        if bus is None:
            bus = self._buses[keyboard_id] = min(len(self._buses), MAX_BUSES - 1)
        return bus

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
            source_id = self._sources[layer.source_key] = upload(self._engine, data)
        return source_id
