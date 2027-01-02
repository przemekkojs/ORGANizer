"""Organ state output: channel couplers and the CC send thread."""
import logging
import queue
import threading
from collections.abc import Callable

from midi import DeviceConnectionError
from midi.keyboard_options import KeyOptions
from organizer.models import (
    OrganState,
    effective_inputs,
    input_zones,
    is_assigned,
)
from organizer.services.midi_components.context import MidiContext

logger = logging.getLogger("organizer.services.midi_service")


class OrganOutput:
    def __init__(
        self,
        context: MidiContext,
        *,
        send_cc: Callable[[str, int, int], None],
        report_error: Callable[[str], None],
    ) -> None:
        self._ctx = context
        self._send_cc = send_cc
        self._report_error = report_error
        self._send_queue: queue.Queue[
            tuple[str, int, int] | None
        ] = queue.Queue()
        self._send_thread = threading.Thread(
            target=self._send_messages,
            name="ORGANizer MIDI output",
            daemon=True,
        )
        self._send_thread.start()

    @property
    def driver(self):
        return self._ctx.driver

    @property
    def _lock(self) -> threading.RLock:
        return self._ctx.lock

    @property
    def _devices(self):
        return self._ctx.devices

    @property
    def _managed_routes(self) -> set[tuple[str, str, int]]:
        return self._ctx.managed_routes

    @property
    def _manual_midi_through(self) -> bool:
        return self._ctx.manual_midi_through

    @property
    def _reported_output_failures(self) -> set[str]:
        return self._ctx.reported_output_failures

    def _apply_couplers(self, state: OrganState) -> None:
        keyboards = {item.object_id: item for item in state.keyboards}
        registered_ids = {item.device_id for item in self.driver.devices}
        playable = {
            item.object_id
            for item in state.keyboards
            if any(i.device_id in registered_ids for i in effective_inputs(item))
        }
        # The harmonizer plays these even where no device does.
        playable |= {state.harmonizer.chords, state.harmonizer.bass} & set(keyboards)
        # (output channel, input channel, semitones)
        keyboard_couplers: list[tuple] = []
        legacy_routes: set[tuple[str, str, int]] = set()
        for coupler in state.couplers:
            source = keyboards.get(coupler.source_id)
            destination = keyboards.get(coupler.destination_id)
            if source is None or destination is None:
                continue
            if not {source.object_id, destination.object_id} <= playable:
                continue
            if (
                is_assigned(source.device_id)
                and is_assigned(destination.device_id)
                and source.device_id != destination.device_id
                and coupler.mode == "all"
            ):
                legacy_routes.add(
                    (source.device_id, destination.device_id, coupler.octave_shift)
                )
            if coupler.sounds and not (
                # Keyboards sharing a channel: such a coupler adds nothing, and
                # the driver would take it for the keyboard's own "I B" / "I M".
                coupler.mode != "all" and source is not destination
                and source.channel == destination.channel
            ):
                route = (source.channel, destination.channel, coupler.octave_shift)
                keyboard_couplers.append(
                    route if coupler.mode == "all" else (*route, coupler.mode)
                )

        for route in list(self.driver.router.routes):
            identity = (route.source_id, route.destination_id, route.octave_shift)
            if identity in self._managed_routes or identity in legacy_routes:
                self.driver.router.remove_route(route)
        self._managed_routes.clear()
        self.driver.set_input_zones(input_zones(state.keyboards))
        self.driver.set_keyboard_couplers(keyboard_couplers)
        options: dict[int, KeyOptions] = {}
        for k in state.keyboards:
            option = KeyOptions(k.key_low, k.key_high, k.short_octave,
                                k.no_cis, k.inverted)
            if option != KeyOptions():
                options.setdefault(k.channel, option)
        self.driver.set_key_options(options)
        self.driver.set_sostenuto(
            {k.channel for k in state.keyboards if k.sostenuto_on})
        self.driver.set_midi_through(self._manual_midi_through)

    def _send_messages(self) -> None:
        while True:
            request = self._send_queue.get()
            if request is None:
                return
            try:
                device_id, cc, value = request
                self._send_cc(device_id, cc, value)
            except Exception as exc:
                if isinstance(exc, DeviceConnectionError) and isinstance(
                    request, tuple
                ) and isinstance(request[0], str):
                    device_id = request[0]
                    if device_id not in self._reported_output_failures:
                        # LOG: logger.warning(
                        # LOG:     "MIDI output for '%s' is unavailable: %s",
                        # LOG:     device_id,
                        # LOG:     exc,
                        # LOG: )
                        self._reported_output_failures.add(device_id)
                else:
                    # LOG: logger.exception("Could not send MIDI message")
                    pass  # LOG: placeholder
                # self.error_occurred.emit(str(exc))
