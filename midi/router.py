from collections import deque
from collections.abc import Callable, Iterable
import threading
from typing import Any

from midi.device import MidiDevice
from midi.exceptions import RoutingError
from midi.route import MidiRoute
from midi.traffic import log_route


class MidiRouter:
    def __init__(
        self,
        *,
        sender: Callable[..., None] | None = None,
        on_change: Callable[[], None] | None = None,
        device_validator: Callable[[str], bool] | None = None,
        midi_through: bool = False,
        mirror_midi: bool = True,
    ) -> None:
        self._routes: list[MidiRoute] = []
        self._sender = sender
        self._on_change = on_change
        self._device_validator = device_validator
        self._midi_through = bool(midi_through)
        self._mirror_midi = bool(mirror_midi)
        self._device_mirror: dict[str, bool] = {}
        self._message_history: list[dict[str, Any]] = []
        self._lock = threading.RLock()

    @property
    def midi_through(self) -> bool:
        with self._lock:
            return self._midi_through

    @property
    def mirror_midi(self) -> bool:
        with self._lock:
            return self._mirror_midi

    @property
    def routes(self) -> tuple[MidiRoute, ...]:
        with self._lock:
            return tuple(self._routes)

    def set_mirror_midi(self, enabled: bool, *, device_id: str | None = None) -> None:
        enabled = bool(enabled)
        with self._lock:
            if device_id is None:
                changed = enabled != self._mirror_midi
                if changed:
                    self._mirror_midi = enabled
            else:
                changed = self._device_mirror.get(device_id, self._mirror_midi) != enabled
                if changed:
                    self._device_mirror[device_id] = enabled
        if changed:
            self._changed()

    def device_mirror_enabled(self, device_id: str) -> bool:
        with self._lock:
            return self._device_mirror.get(device_id, self._mirror_midi)

    def add_route(
        self,
        source: MidiDevice | str,
        destination: MidiDevice | str,
        *,
        bidirectional: bool = False,
        enabled: bool = True,
        octave_shift: int = 0,
    ) -> MidiRoute:
        route = MidiRoute(source, destination, enabled, bidirectional, octave_shift)
        with self._lock:
            if route.source_id == route.destination_id:
                raise RoutingError("A MIDI route must connect two different devices")
            if self._device_validator is not None and (
                not self._device_validator(route.source_id)
                or not self._device_validator(route.destination_id)
            ):
                raise RoutingError("Both route endpoints must be registered devices")
            if any(
                item.source_id == route.source_id
                and item.destination_id == route.destination_id
                and item.octave_shift == route.octave_shift
                for item in self._routes
            ):
                raise RoutingError("This MIDI route already exists")
            self._routes.append(route)
        self._changed()
        return route

    def remove_route(self, route: MidiRoute) -> None:
        with self._lock:
            try:
                self._routes.remove(route)
            except ValueError as exc:
                raise RoutingError("MIDI route was not found") from exc
        self._changed()

    def set_route_enabled(self, route: MidiRoute, enabled: bool) -> None:
        with self._lock:
            self._require_route(route)
            previous = route.enabled
            route._set_enabled(enabled)
        if previous != route.enabled:
            self._changed()

    def enable_route(self, route: MidiRoute) -> None:
        self.set_route_enabled(route, True)

    def disable_route(self, route: MidiRoute) -> None:
        self.set_route_enabled(route, False)

    def set_route_bidirectional(self, route: MidiRoute, bidirectional: bool) -> None:
        with self._lock:
            self._require_route(route)
            previous = route.bidirectional
            route._set_bidirectional(bidirectional)
        if previous != route.bidirectional:
            self._changed()

    def set_midi_through(self, enabled: bool) -> None:
        enabled = bool(enabled)
        with self._lock:
            changed = enabled != self._midi_through
            if changed:
                self._midi_through = enabled
        if changed:
            self._changed()

    def route_message(
        self,
        source: MidiDevice | str,
        message: Iterable[int],
        *,
        mirror: bool | None = None,
        origin: str | None = None,
    ) -> int:
        packet = [int(value) for value in message]
        metadata = {
            "source": source.device_id if isinstance(source, MidiDevice) else str(source),
            "origin": origin,
            "mirror": bool(mirror) if mirror is not None else self.device_mirror_enabled(
                source.device_id if isinstance(source, MidiDevice) else str(source)
            ),
            "message": packet.copy(),
        }
        with self._lock:
            self._message_history.append(metadata)
        return self.process_message(source, packet)

    def get_routes_for_device(self, device: MidiDevice | str) -> list[MidiRoute]:
        device_id = device.device_id if isinstance(device, MidiDevice) else device
        with self._lock:
            return [
                route
                for route in self._routes
                if device_id in (route.source_id, route.destination_id)
            ]

    def process_message(
        self, source: MidiDevice | str, message: Iterable[int]
    ) -> int:
        with self._lock:
            through = self.midi_through
            routes = [
                (
                    route.source_id,
                    route.destination_id,
                    route.enabled,
                    route.bidirectional,
                    route.octave_shift,
                )
                for route in self._routes
            ]
        if not through:
            return 0
        if self._sender is None:
            raise RoutingError("No MIDI message sender is configured")
        source_id = source.device_id if isinstance(source, MidiDevice) else source
        packet = [int(value) for value in message]
        is_note = len(packet) >= 3 and (packet[0] & 0xF0) in (0x80, 0x90)
        visited = {(source_id, 0)}
        pending = deque([(source_id, 0)])
        forwarded = 0
        while pending:
            current, current_shift = pending.popleft()
            for route_source_id, target_id, enabled, bidirectional, route_shift in routes:
                if not enabled:
                    continue
                if route_source_id == current:
                    destination_id = target_id
                elif bidirectional and target_id == current:
                    destination_id = route_source_id
                else:
                    continue
                if route_shift and not is_note:
                    continue
                total_shift = current_shift + route_shift
                state = (destination_id, total_shift)
                if state in visited:
                    continue
                forwarded_packet = packet.copy()
                if is_note:
                    note = forwarded_packet[1] + total_shift
                    if not 0 <= note <= 127:
                        continue
                    forwarded_packet[1] = note
                visited.add(state)
                pending.append(state)
                self._sender(destination_id, forwarded_packet)
                # LOG: log_route(current, destination_id, forwarded_packet)
                forwarded += 1
        return forwarded

    def load_routes(self, routes: Iterable[dict[str, object]]) -> None:
        loaded: list[MidiRoute] = []
        for item in routes:
            try:
                source = str(item["source"])
                destination = str(item["destination"])
                octave_shift = item.get("octave_shift", 0)
                if not isinstance(octave_shift, int) or isinstance(octave_shift, bool):
                    raise TypeError("Invalid persisted MIDI octave shift")
                route = MidiRoute(
                    source,
                    destination,
                    bool(item.get("enabled", True)),
                    bool(item.get("bidirectional", False)),
                    octave_shift,
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise RoutingError("Invalid persisted MIDI route") from exc
            if source == destination or any(
                existing.source_id == source
                and existing.destination_id == destination
                and existing.octave_shift == route.octave_shift
                for existing in loaded
            ):
                raise RoutingError("Invalid or duplicate persisted MIDI route")
            loaded.append(route)
        with self._lock:
            self._routes = loaded

    def to_config(self) -> list[dict[str, object]]:
        with self._lock:
            return [
                {
                    "source": route.source_id,
                    "destination": route.destination_id,
                    "enabled": route.enabled,
                    "bidirectional": route.bidirectional,
                    "octave_shift": route.octave_shift,
                }
                for route in self._routes
            ]

    def get_message_history(self) -> tuple[dict[str, Any], ...]:
        with self._lock:
            return tuple(self._message_history)

    def _require_route(self, route: MidiRoute) -> None:
        if route not in self._routes:
            raise RoutingError("MIDI route was not found")

    def _changed(self) -> None:
        if self._on_change is not None:
            self._on_change()
