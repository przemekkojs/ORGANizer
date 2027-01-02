"""Controllers and general swells."""
from organizer.models import (
    ControllerObject,
    GeneralSwellObject,
    is_assigned,
    midi_control_id,
)
from sound.expression import MAX_SWELL_DEPTH_DB, SWELL_SHAPES
from organizer.services.organ_components.context import OrganContext
from organizer.services.organ_components.helpers import new_id, required_name


class ControllerManager:
    def __init__(self, ctx: OrganContext) -> None:
        self._ctx = ctx

    def add_controller(
        self,
        kind: str,
        name: str,
        device_id: str,
        cc: int = 11,
    ) -> ControllerObject:
        name = required_name(name)
        if kind != "Combinations" and not 0 <= cc <= 127:
            raise ValueError("MIDI CC must be between 0 and 127")
        if kind == "Combinations" and not is_assigned(device_id):
            raise ValueError(f"A {kind} object needs a MIDI device")
        if kind == "Combinations":
            self._ctx.host._validate_combinations_device(device_id)
            if self._ctx.state.combinations is not None:
                raise ValueError("Only one Combinations object can exist")
            controller = ControllerObject(new_id(), name, device_id, cc)
            self._ctx.state.combinations = controller
        elif kind == "Crescendo":
            # There is only ever one Crescendo, created with the profile and
            # needing no device: "adding" one configures that object.
            controller = self._ctx.state.crescendo
            if controller is None:
                controller = ControllerObject(new_id(), name, device_id, cc)
                self._ctx.state.crescendo = controller
            else:
                controller.name = name
                controller.device_id = device_id
                controller.cc = cc
        elif kind == "Swell":
            controller = ControllerObject(new_id(), name, device_id, cc)
            self._ctx.state.swells.append(controller)
        else:
            raise ValueError(f"Unknown controller type: {kind}")
        self._ctx.host.save()
        return controller

    def add_general_swell(
        self, name: str, device_id: str, cc: int = 11
    ) -> GeneralSwellObject:
        name = required_name(name)
        if not 0 <= cc <= 127:
            raise ValueError("MIDI CC must be between 0 and 127")
        if not is_assigned(device_id):
            raise ValueError("A General Swell needs a MIDI device")
        item = GeneralSwellObject(new_id(), name, device_id, cc)
        self._ctx.state.general_swells.append(item)
        self._ctx.host.save()
        return item

    def remove_controller(self, kind: str, object_id: str) -> None:
        if kind == "Combinations":
            if self._ctx.state.combinations and self._ctx.state.combinations.object_id == object_id:
                self._ctx.state.combinations = None
        elif kind == "Crescendo":
            raise ValueError("The Crescendo cannot be removed")
        elif kind == "Swell":
            self._ctx.state.swells = [
                item for item in self._ctx.state.swells if item.object_id != object_id
            ]
            for general in self._ctx.state.general_swells:
                general.swell_ids = [
                    swell_id for swell_id in general.swell_ids if swell_id != object_id
                ]
            for keyboard in self._ctx.state.keyboards:
                if keyboard.swell_id == object_id:
                    keyboard.swell_id = None
        elif kind == "General Swell":
            self._ctx.state.general_swells = [
                item
                for item in self._ctx.state.general_swells
                if item.object_id != object_id
            ]
        else:
            raise ValueError(f"Unknown controller type: {kind}")
        self._ctx.host.save()

    def update_controller(
        self,
        kind: str,
        object_id: str,
        *,
        name: str | None = None,
        device_id: str | None = None,
        cc: int | None = None,
        value: int | None = None,
        active: bool | None = None,
        inverted: bool | None = None,
        host_confirms: bool | None = None,
        cc_min: int | None = None,
        cc_max: int | None = None,
        confirmed: bool = False,
    ) -> None:
        if kind == "Combinations" and cc is not None:
            raise ValueError("Combinations use MIDI notes, not CCs")
        controller = self._controller(kind, object_id)
        low = controller.cc_min if cc_min is None else cc_min
        high = controller.cc_max if cc_max is None else cc_max
        if not 0 <= low < high <= 127:
            raise ValueError("CC min must be below CC max, both between 0 and 127")
        if (
            not confirmed
            and active is not None
            and bool(active) != controller.active
            and self._ctx.host._request_change(
                midi_control_id("controller-active", kind, object_id),
                int(bool(active)),
                int(controller.active),
            )
        ):
            active = None  # applied when the engine confirms
        if device_id is not None:
            if kind in ("Combinations", "General Swell") and not is_assigned(device_id):
                raise ValueError(f"A {kind} object needs a MIDI device")
            if kind == "Combinations":
                self._ctx.host._validate_combinations_device(device_id)
        if name is not None:
            controller.name = required_name(name)
        if device_id is not None:
            controller.device_id = device_id
        if cc is not None:
            if not 0 <= cc <= 127:
                raise ValueError("MIDI CC must be between 0 and 127")
            controller.cc = cc
        controller.cc_min, controller.cc_max = low, high
        if value is not None:
            if not 0 <= value <= 127:
                raise ValueError("MIDI value must be between 0 and 127")
            controller.value = value
            controller.value_received = True
        if active is not None:
            toggled = kind == "Crescendo" and bool(active) != controller.active
            effective_before = (
                self._ctx.host.effective_state_snapshot() if toggled else None
            )
            controller.active = bool(active)
            if effective_before is not None:
                # Crescendo on replays the stages up to its value; off clears
                # its contributions. Generals and hand registers still win
                # through the effective state.
                self._ctx.host._apply_current_crescendo_value()
                self._ctx.host._flush_effective_changes(effective_before)
        if inverted is not None:
            controller.inverted = bool(inverted)
        if host_confirms is not None:
            controller.host_confirms = bool(host_confirms)
        self._ctx.host.save()

    def set_swell_shape(
        self, object_id: str, *, depth_db: float | None = None,
        shape: str | None = None,
    ) -> None:
        """Depth clamped to 0..48 dB; the write is deferred (slider edits)."""
        swell = next(
            (item for item in self._ctx.state.swells if item.object_id == object_id),
            None)
        if swell is None:
            raise ValueError("Swell object was not found")
        if shape is not None and shape not in SWELL_SHAPES:
            raise ValueError(f"Unknown swell shape: {shape}")
        new_depth = swell.swell_depth_db
        if depth_db is not None:
            new_depth = float(min(MAX_SWELL_DEPTH_DB, max(0.0, depth_db)))
        new_shape = swell.swell_shape if shape is None else shape
        if (new_depth, new_shape) == (swell.swell_depth_db, swell.swell_shape):
            return
        swell.swell_depth_db, swell.swell_shape = new_depth, new_shape
        self._ctx.host.save_profile_deferred()

    def assign_general_swell(
        self, object_id: str, swell_id: str, assigned: bool
    ) -> None:
        general = next(
            item
            for item in self._ctx.state.general_swells
            if item.object_id == object_id
        )
        if not any(item.object_id == swell_id for item in self._ctx.state.swells):
            raise ValueError("Swell object was not found")
        if assigned and swell_id not in general.swell_ids:
            general.swell_ids.append(swell_id)
        elif not assigned and swell_id in general.swell_ids:
            general.swell_ids.remove(swell_id)
        self._ctx.host.save()

    def set_value(
        self, kind: str, object_id: str, value: int, *, confirmed: bool = False
    ) -> list[ControllerObject]:
        if not 0 <= value <= 127:
            raise ValueError("MIDI value must be between 0 and 127")
        controller = self._controller(kind, object_id)
        if (
            not confirmed
            and kind in ("Swell", "General Swell")
            and controller.value != value
            and self._ctx.host._request_change(
                midi_control_id("controller-value", kind, object_id),
                value,
                controller.value,
            )
        ):
            return []
        previous_value = controller.value
        effective_before = (
            self._ctx.host.effective_state_snapshot()
            if confirmed and kind == "Crescendo"
            else None
        )
        controller.value = value
        controller.value_received = True
        changed = [controller]
        if kind == "Crescendo" and controller.active:
            self._ctx.host._apply_crescendo_transition(previous_value, value)
            if effective_before is not None:
                # Request the stages' voice/coupler differences (derived).
                self._ctx.host._flush_effective_changes(effective_before)
        if kind == "General Swell" and isinstance(controller, GeneralSwellObject):
            for swell_id in controller.swell_ids:
                swell = self._controller("Swell", swell_id)
                swell.value_received = True
                if swell.value != value:
                    swell.value = value
                    changed.append(swell)
        elif kind == "Swell":
            for general in self._ctx.state.general_swells:
                if object_id in general.swell_ids and general.value != value:
                    general.value = value
                    changed.append(general)
        # Slider values change many times per second: persist on close.
        self._ctx.host.save_deferred()
        return changed

    def update_from_midi(self, device_id: str, message: list[int]) -> list[ControllerObject]:
        if len(message) < 3:
            return []
        status = message[0] & 0xF0
        if status == 0xB0:
            cc, midi_value = message[1], message[2]
            matches = [
                (kind, item)
                for kind, items in (
                    ("Crescendo", [self._ctx.state.crescendo] if self._ctx.state.crescendo else []),
                    ("Swell", self._ctx.state.swells),
                    ("General Swell", self._ctx.state.general_swells),
                )
                for item in items
                if item.device_id == device_id and item.cc == cc
            ]
            changed = []
            requester = self._ctx.host._requests.requester
            for kind, item in matches:
                item.value_received = True
                value = 127 - midi_value if item.inverted else midi_value
                confirmers = (
                    requester.confirmers_of(
                        midi_control_id("controller-value", kind, item.object_id)
                    )
                    if requester is not None
                    and hasattr(requester, "confirmers_of")
                    else None
                ) or frozenset()
                if kind == "General Swell" and item.value == value:
                    # An equal value issues no request and no set_value, so
                    # the members learn their value is known here.
                    for swell_id in item.swell_ids:
                        self._controller("Swell", swell_id).value_received = True
                if item.device_id in confirmers:
                    # The device has a MIDI OUT: the engine turned its CC
                    # into a request; the value applies once confirmed.
                    continue
                if item.value != value:
                    # No MIDI OUT: nothing can confirm with the device, and
                    # the message is already routed to the host.
                    changed.extend(
                        self.set_value(kind, item.object_id, value, confirmed=True)
                    )
            return changed

        return []

    def _controller(self, kind: str, object_id: str) -> ControllerObject:
        if kind == "Combinations":
            candidates = [self._ctx.state.combinations] if self._ctx.state.combinations else []
        elif kind == "Crescendo":
            candidates = [self._ctx.state.crescendo] if self._ctx.state.crescendo else []
        elif kind == "Swell":
            candidates = self._ctx.state.swells
        elif kind == "General Swell":
            candidates = self._ctx.state.general_swells
        else:
            raise ValueError(f"Unknown controller type: {kind}")
        return next(item for item in candidates if item.object_id == object_id)
