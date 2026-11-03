"""Organ state output: channel couplers, CC send thread, unconfirmed voice Off."""
import logging
import queue
import threading
from collections.abc import Callable

from midi import DeviceConnectionError
from midi.constants import NOTE_OFF, NOTE_ON
from organizer.models import OrganState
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
            tuple[str, int, int] | tuple[int, bool] | None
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

    def send_voice_state(self, voice_id: int, enabled: bool) -> None:
        if (
            not isinstance(voice_id, int)
            or isinstance(voice_id, bool)
            or not 0 <= voice_id <= 255
        ):
            raise ValueError("Voice ID must be between 0 and 255")
        self._send_queue.put((voice_id, bool(enabled)))

    def _apply_couplers(self, state: OrganState) -> None:
        keyboards = {item.object_id: item for item in state.keyboards}
        registered_ids = {item.device_id for item in self.driver.devices}
        channel_couplers: list[tuple[str, str, int]] = []
        legacy_routes: set[tuple[str, str, int]] = set()
        for coupler in state.couplers:
            source = keyboards.get(coupler.source_id)
            destination = keyboards.get(coupler.destination_id)
            if source is None or destination is None:
                continue
            if (
                source.device_id not in registered_ids
                or destination.device_id not in registered_ids
            ):
                continue
            if source.device_id != destination.device_id:
                legacy_routes.add(
                    (source.device_id, destination.device_id, coupler.octave_shift)
                )
            if coupler.is_enabled:
                channel_couplers.append(
                    (source.device_id, destination.device_id, coupler.octave_shift)
                )

        for route in list(self.driver.router.routes):
            identity = (route.source_id, route.destination_id, route.octave_shift)
            if identity in self._managed_routes or identity in legacy_routes:
                self.driver.router.remove_route(route)
        self._managed_routes.clear()
        self.driver.set_channel_couplers(channel_couplers)
        self.driver.set_midi_through(self._manual_midi_through)

    def _send_messages(self) -> None:
        while True:
            request = self._send_queue.get()
            if request is None:
                return
            try:
                if isinstance(request[0], str):
                    device_id, cc, value = request
                    self._send_cc(device_id, cc, value)
                else:
                    voice_id, enabled = request
                    self._send_voice_state(voice_id, enabled)
            except Exception as exc:
                if isinstance(exc, DeviceConnectionError) and isinstance(
                    request, tuple
                ) and isinstance(request[0], str):
                    device_id = request[0]
                    if device_id not in self._reported_output_failures:
                        logger.warning(
                            "MIDI output for '%s' is unavailable: %s",
                            device_id,
                            exc,
                        )
                        self._reported_output_failures.add(device_id)
                else:
                    logger.exception("Could not send MIDI message")
                # self.error_occurred.emit(str(exc))

    def _send_voice_state(self, voice_id: int, enabled: bool) -> None:
        """Unconfirmed voice message (used to release voices being removed)."""
        if not self.driver.virtual_output_available:
            raise DeviceConnectionError(
                "ORGANizer Virtual MIDI output is unavailable"
            )
        channel = 14 + voice_id // 128
        note = voice_id % 128
        command = NOTE_ON if enabled else NOTE_OFF
        velocity = 100 if enabled else 0
        self.driver.send_virtual_message([command | (channel - 1), note, velocity])
