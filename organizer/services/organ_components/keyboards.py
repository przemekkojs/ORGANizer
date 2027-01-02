"""Keyboards and couplers."""
from dataclasses import replace

from midi.constants import DEVICE_LOGICAL_CHANNELS, RESERVED_LOGICAL_CHANNELS
from organizer.models.organ_objects import (
    DEFAULT_SPLIT_KEY,
    VOICE_RANGES,
    clamp_split_key,
)
from organizer.models import (
    manual_order,
    Coupler,
    EDGE_COUPLER_MODES,
    KeyboardInput,
    MAX_ORGAN_KEYBOARDS,
    OrganKeyboard,
    UNASSIGNED_DEVICE,
    is_assigned,
    is_default_on_coupler,
    midi_control_id,
    validate_input,
    zoned_devices,
)
from organizer.services.organ_components.context import OrganContext
from organizer.services.organ_components.helpers import new_id, required_name
from sound.spatial import DEPTHS, HEIGHTS, LEFT_RIGHT, Placement, default_height


class KeyboardManager:
    def __init__(self, ctx: OrganContext) -> None:
        self._ctx = ctx

    def add_keyboard(
        self,
        name: str,
        keyboard_type: str,
        device_id: str,
        channel: int | None = None,
    ) -> OrganKeyboard:
        name = required_name(name)
        if keyboard_type not in {"Manual", "Pedal"}:
            raise ValueError("Keyboard type must be Manual or Pedal")
        if len(self._ctx.state.keyboards) >= MAX_ORGAN_KEYBOARDS:
            raise ValueError(
                f"An organ can have at most {MAX_ORGAN_KEYBOARDS} keyboards"
            )
        if keyboard_type == "Pedal" and any(
            item.keyboard_type == "Pedal" for item in self._ctx.state.keyboards
        ):
            raise ValueError("Only one Pedal keyboard can exist")
        if channel is None:
            channel = self.suggested_channel(device_id)
        if (
            not isinstance(channel, int)
            or isinstance(channel, bool)
            or channel not in DEVICE_LOGICAL_CHANNELS
        ):
            raise ValueError(
                f"Logical channels {', '.join(map(str, sorted(RESERVED_LOGICAL_CHANNELS)))} "
                "are reserved"
            )
        self._validate_keyboard_device(device_id)
        self._validate_channel_assignment(device_id, channel)
        keyboard = OrganKeyboard(
            object_id=new_id(),
            name=name,
            keyboard_type=keyboard_type,
            device_id=device_id,
            channel=channel,
            coupler_slot=next(
                slot
                for slot in range(MAX_ORGAN_KEYBOARDS)
                if slot
                not in {item.coupler_slot for item in self._ctx.state.keyboards}
            ),
        )

        def attach() -> None:
            self._ctx.state.keyboards.append(keyboard)
            self._ctx.state.ensure_tremolos()
            self._regenerate_couplers()

        self._ctx.host._cancelers.transition(attach)
        return keyboard

    def console_keyboard_order(self) -> list[str]:
        from organizer.ui.console_layout import merge_order
        return merge_order(
            self._ctx.state.console_keyboard_order,
            [item.object_id for item in self._ctx.state.keyboards],
        )

    def move_console_keyboard(self, object_id: str, delta: int) -> None:
        order = self.console_keyboard_order()
        if object_id not in order:
            raise KeyError(object_id)
        index = order.index(object_id)
        target = max(0, min(len(order) - 1, index + delta))
        if target == index:
            return
        order.insert(target, order.pop(index))
        self._ctx.state.console_keyboard_order = order
        self._ctx.host.save()
        if self._ctx.host.active_profile_id is not None:
            self._ctx.host._persist_active_profile()

    def remove_keyboard(self, object_id: str) -> None:
        keyboard = self._keyboard(object_id)

        def detach() -> None:
            self._ctx.state.keyboards.remove(keyboard)
            self._ctx.state.ensure_tremolos()
            # Stages and Generals lose its tremolo and switches in their
            # route syncs.
            for preset in self._ctx.state.combination_presets.values():
                preset.tremolo_states.pop(object_id, None)
                for key in [k for k in preset.aux_states
                            if k not in self._ctx.state.aux]:
                    del preset.aux_states[key]
                for key in [k for k in preset.divisionals if k[0] == object_id]:
                    del preset.divisionals[key]
            self._ctx.host._remove_unreferenced_voices(keyboard.voice_ids or [])

        self._ctx.host._cancelers.transition(detach)
        self._normalize_channels()

        def drop_couplers() -> None:
            self._ctx.state.couplers = [
                item
                for item in self._ctx.state.couplers
                if object_id not in (item.source_id, item.destination_id)
            ]
            self._regenerate_couplers()

        self._ctx.host._cancelers.transition(drop_couplers)
        self._ctx.host._drop_removed_entries()

    def rename_keyboard(self, object_id: str, name: str) -> None:
        self._keyboard(object_id).name = required_name(name)
        self._ctx.host.save()

    def set_keyboard_swell(self, object_id: str, swell_id: str | None) -> None:
        """Link one swell to a keyboard; a swell belongs to one keyboard only."""
        keyboard = next(
            (k for k in self._ctx.state.keyboards if k.object_id == object_id),
            None,
        )
        if keyboard is None:
            raise ValueError(f"Unknown keyboard: {object_id}")
        if swell_id is not None and not any(
            item.object_id == swell_id for item in self._ctx.state.swells
        ):
            raise ValueError(f"Unknown swell: {swell_id}")
        if swell_id is not None:
            for other in self._ctx.state.keyboards:
                if other.swell_id == swell_id:
                    other.swell_id = None
        keyboard.swell_id = swell_id
        self._ctx.host.save()

    def set_keyboard_position(self, object_id: str, axis: str, value: str) -> None:
        """Where the keyboard stands; the default of its type is stored as None."""
        keyboard = next(
            (k for k in self._ctx.state.keyboards if k.object_id == object_id),
            None,
        )
        if keyboard is None:
            raise ValueError(f"Unknown keyboard: {object_id}")
        defaults = Placement(height=default_height(keyboard.keyboard_type == "Pedal"))
        values = {"lr": LEFT_RIGHT, "height": HEIGHTS, "depth": DEPTHS}.get(axis)
        if values is None or value not in values:
            raise ValueError(f"Invalid keyboard position: {axis} {value}")
        stored = None if value == getattr(defaults, axis) else value
        if getattr(keyboard, f"position_{axis}") == stored:
            return
        setattr(keyboard, f"position_{axis}", stored)
        # A setting, like the tuning: into the active profile at once.
        self._ctx.host.save()
        if self._ctx.host.active_profile_id is not None:
            self._ctx.host._persist_active_profile()

    def set_keyboard_options(self, object_id: str, **changes) -> None:
        """``key_low``, ``key_high``, ``short_octave``, ``no_cis`` and
        ``inverted``; keyboards sharing a channel change together."""
        keyboard = next(
            (k for k in self._ctx.state.keyboards if k.object_id == object_id),
            None,
        )
        if keyboard is None:
            raise ValueError(f"Unknown keyboard: {object_id}")
        names = ("key_low", "key_high", "short_octave", "no_cis", "inverted")
        values = {name: getattr(keyboard, name) for name in names}
        for name, value in changes.items():  # in order: the last one wins
            if name not in values:
                raise ValueError(f"Unknown keyboard option: {name}")
            if name in ("key_low", "key_high"):
                if value is not None and (
                        not isinstance(value, int) or isinstance(value, bool)
                        or not 0 <= value <= 127):
                    raise ValueError("A key must be a MIDI note 0-127")
            else:
                value = bool(value)
            values[name] = value
            if value and name in ("short_octave", "no_cis"):
                other = "no_cis" if name == "short_octave" else "short_octave"
                values[other] = values["inverted"] = False
        low, high = values["key_low"], values["key_high"]
        if low is not None and high is not None and low > high:
            values["key_low"], values["key_high"] = high, low
        ranged = low is not None and high is not None
        allowed = ranged and not values["short_octave"] and not values["no_cis"]
        if changes.get("inverted") and values["inverted"] and not allowed:
            raise ValueError(
                "Inverted keys need a lowest and a highest key, without the "
                "short octave and the missing C#")
        if not ranged:
            values["inverted"] = False
        changed = False
        for item in self._ctx.state.keyboards:
            if item.channel != keyboard.channel:
                continue
            for name, value in values.items():
                if getattr(item, name) != value:
                    setattr(item, name, value)
                    changed = True
            if item.split_key is not None:  # stays inside the new compass
                item.split_key = clamp_split_key(
                    item.split_key, item.key_low, item.key_high)
        if not changed:
            return
        # A setting, like the position: into the active profile at once.
        self._ctx.host.save()
        if self._ctx.host.active_profile_id is not None:
            self._ctx.host._persist_active_profile()

    def set_keyboard_split(self, object_id: str, *, enabled: bool | None = None,
                           key: int | None = None) -> None:
        """Split the keyboard at ``key``, the first discant note."""
        keyboard = self._keyboard(object_id)
        if key is not None and (not isinstance(key, int) or isinstance(key, bool)
                                or not 0 <= key <= 127):
            raise ValueError("A key must be a MIDI note 0-127")
        before = (keyboard.split_enabled, keyboard.split_key)
        on = keyboard.split_enabled if enabled is None else bool(enabled)
        if key is None:
            key = keyboard.split_key
        if key is None and on:
            key = DEFAULT_SPLIT_KEY
        if key is not None:
            key = clamp_split_key(key, keyboard.key_low, keyboard.key_high)
        if (on, key) == before:
            return
        keyboard.split_enabled, keyboard.split_key = on, key
        self._save_setting()

    def set_voice_range(self, object_id: str, voice_id: int, value: str) -> None:
        """Which part of a split keyboard the voice plays."""
        keyboard = self._keyboard(object_id)
        if value != "all" and value not in VOICE_RANGES:
            raise ValueError(f"Invalid voice range: {value}")
        if voice_id not in (keyboard.voice_ids or []):
            raise ValueError(f"Voice ID {voice_id} is not on this keyboard")
        if keyboard.voice_ranges.get(voice_id, "all") == value:
            return
        if value == "all":
            del keyboard.voice_ranges[voice_id]
        else:
            keyboard.voice_ranges[voice_id] = value
        self._save_setting()

    def _save_setting(self) -> None:
        """Into the active profile at once, like the position."""
        self._ctx.host.save()
        if self._ctx.host.active_profile_id is not None:
            self._ctx.host._persist_active_profile()

    def set_manual_rank(self, object_id: str, rank: int) -> None:
        """Put a manual at place ``rank`` (1 = lowest), swapping with the
        manual there."""
        keyboard = self._keyboard(object_id)
        order = manual_order(self._ctx.state.keyboards)
        if keyboard not in order or not 1 <= rank <= len(order):
            raise ValueError(f"Invalid manual rank: {rank}")
        index = order.index(keyboard)
        order[index], order[rank - 1] = order[rank - 1], order[index]

        def renumber() -> None:
            for number, item in enumerate(order, start=1):
                item.manual_rank = number

        # The General Coupler's pyramid follows the hierarchy.
        self._ctx.host._cancelers.transition(renumber)
        # A setting, like the position: into the active profile at once.
        if self._ctx.host.active_profile_id is not None:
            self._ctx.host._persist_active_profile()

    def assign_keyboard(
        self, object_id: str, device_id: str, channel: int
    ) -> None:
        if (
            not isinstance(channel, int)
            or isinstance(channel, bool)
            or channel not in DEVICE_LOGICAL_CHANNELS
        ):
            raise ValueError(
                f"Logical channels {', '.join(map(str, sorted(RESERVED_LOGICAL_CHANNELS)))} "
                "are reserved"
            )
        if not is_assigned(device_id):
            raise ValueError("A keyboard cannot be unassigned from its device")
        self._validate_keyboard_device(device_id)
        self._validate_channel_assignment(device_id, channel, object_id)
        keyboard = self._keyboard(object_id)
        self._ctx.host.release_sostenuto()
        keyboard.device_id = device_id
        keyboard.channel = channel
        if keyboard.inputs:
            keyboard.inputs[0] = replace(keyboard.inputs[0], device_id=device_id)
        self._normalize_channels(keep=keyboard)
        self._ctx.host.save()

    def set_keyboard_inputs(
        self, object_id: str, inputs: list[KeyboardInput]
    ) -> None:
        keyboard = self._keyboard(object_id)
        inputs = list(inputs)
        if not inputs:
            raise ValueError("A keyboard needs at least one input")
        for item in inputs:
            validate_input(item)
            self._validate_keyboard_device(item.device_id)
        self._ctx.host.release_sostenuto()
        keyboard.device_id = inputs[0].device_id
        keyboard.inputs = (
            [] if len(inputs) == 1 and inputs[0].is_plain else inputs
        )
        self._normalize_channels()
        self._ctx.host.save()

    def _normalize_channels(self, keep: OrganKeyboard | None = None) -> None:
        """Keyboards of a plain device share one channel; all others have
        their own. ``keep`` chose its channel and goes first."""
        keyboards = self._ctx.state.keyboards
        zoned = zoned_devices(keyboards)
        ordered = sorted(keyboards, key=lambda item: item is not keep)
        shared: dict[str, int] = {}
        taken: set[int] = set()
        for keyboard in ordered:
            device = keyboard.device_id
            plain = is_assigned(device) and device not in zoned
            if plain and device in shared:
                keyboard.channel = shared[device]
                continue
            if keyboard.channel in taken:
                in_use = taken | {item.channel for item in keyboards}
                keyboard.channel = next(
                    c for c in DEVICE_LOGICAL_CHANNELS if c not in in_use)
            taken.add(keyboard.channel)
            if plain:
                shared[device] = keyboard.channel

    def clear_keyboard_channel(self, object_id: str, taken: int) -> None:
        """Give up channel ``taken``: the keyboard loses its device and waits,
        unassigned, on a free channel."""
        keyboard = self._keyboard(object_id)
        self._ctx.host.release_sostenuto()
        occupied = {item.channel for item in self._ctx.state.keyboards} | {taken}
        keyboard.channel = next(
            c for c in DEVICE_LOGICAL_CHANNELS if c not in occupied)
        keyboard.device_id = UNASSIGNED_DEVICE
        keyboard.inputs = []
        self._normalize_channels(keep=keyboard)
        self._ctx.host.save()

    def suggested_channel(
        self, device_id: str, excluding_keyboard_id: str | None = None
    ) -> int:
        zoned = self._zoned(excluding_keyboard_id)
        same_device = next(
            (
                item.channel
                for item in self._ctx.state.keyboards
                if is_assigned(device_id)
                and device_id not in zoned
                and item.device_id == device_id
                and item.object_id != excluding_keyboard_id
            ),
            None,
        )
        if same_device is not None:
            return same_device
        occupied = {
            item.channel
            for item in self._ctx.state.keyboards
            if item.object_id != excluding_keyboard_id
        }
        available = next(
            (
                channel
                for channel in DEVICE_LOGICAL_CHANNELS
                if channel not in occupied
            ),
            None,
        )
        if available is None:
            raise ValueError("All non-reserved logical MIDI channels are assigned")
        return available

    def set_coupler(
        self, source_id: str, destination_id: str, octave_shift: int, enabled: bool,
        mode: str = "all",
    ) -> None:
        coupler = next(
            (
                item
                for item in self._ctx.state.couplers
                if item.route == (source_id, destination_id, octave_shift)
                and item.mode == mode
            ),
            None,
        )
        if coupler is None:
            raise ValueError("Coupler was not found")
        enabled = bool(enabled)
        if coupler.enabled != enabled and self._ctx.host._requests.is_suppressed(
            "couplers"
        ):
            self._ctx.host._requests.note_silent(
                "couplers",
                midi_control_id("coupler", *coupler.key),
                int(coupler.is_enabled),
                int(coupler.enabled),
            )
        elif (
            coupler.enabled != enabled
            # silenced, or held by the General Coupler: the hand state is
            # model-only
            and not coupler.cancelled
            and not coupler.general_coupled
            and coupler.general_enabled is None
            and coupler.is_enabled != enabled
            and self._ctx.host._request_change(
                midi_control_id("coupler", *coupler.key),
                int(enabled),
                int(coupler.is_enabled),
            )
        ):
            return
        coupler.enabled = enabled
        self._ctx.host.save()

    def set_coupler_by_midi_note(self, note: int, enabled: bool) -> Coupler:
        if (
            not isinstance(note, int)
            or isinstance(note, bool)
            or not 0 <= note <= 127
        ):
            raise ValueError("Coupler MIDI note must be between 0 and 127")
        coupler = next(
            (item for item in self._ctx.state.couplers
             if item.midi_note == note and item.mode == "all"),
            None,
        )
        if coupler is None:
            raise ValueError(f"Coupler MIDI note {note} was not found")
        self.set_coupler(
            coupler.source_id,
            coupler.destination_id,
            coupler.octave_shift,
            enabled,
        )
        return coupler

    def _zoned(self, moving_keyboard_id: str | None) -> set[str]:
        """Zoned devices, not counting the first input of a keyboard that is
        being moved to another device."""
        return zoned_devices(
            replace(item, inputs=item.inputs[1:])
            if item.object_id == moving_keyboard_id else item
            for item in self._ctx.state.keyboards
        )

    def _keyboard(self, object_id: str) -> OrganKeyboard:
        return next(
            item for item in self._ctx.state.keyboards if item.object_id == object_id
        )

    def _validate_keyboard_device(self, device_id: str) -> None:
        combination = self._ctx.state.combinations
        if (
            is_assigned(device_id)
            and combination is not None
            and combination.device_id == device_id
        ):
            raise ValueError(
                "A keyboard cannot share a MIDI endpoint with the Combinations device"
            )

    def _validate_channel_assignment(
        self,
        device_id: str,
        channel: int,
        excluding_keyboard_id: str | None = None,
    ) -> None:
        zoned = self._zoned(excluding_keyboard_id)
        for keyboard in self._ctx.state.keyboards:
            if keyboard.object_id == excluding_keyboard_id:
                continue
            same_device = (
                is_assigned(device_id)
                and device_id not in zoned
                and keyboard.device_id == device_id
            )
            if same_device and keyboard.channel != channel:
                raise ValueError(
                    "Keyboards assigned to the same MIDI device must share a channel"
                )
            if not same_device and keyboard.channel == channel:
                raise ValueError(f"Logical channel {channel} is already assigned")

    def _regenerate_couplers(self) -> None:
        existing = {
            item.key: (
                item.enabled,
                item.crescendo_enabled,
                item.general_enabled,
            )
            for item in self._ctx.state.couplers
        }
        couplers = []
        for destination in self._ctx.state.keyboards:
            for source in self._ctx.state.keyboards:
                variants = [(0, "all"), (12, "all"), (-12, "all")]
                variants += [(0, mode) for mode in EDGE_COUPLER_MODES]
                for shift, mode in variants:
                    key = (source.object_id, destination.object_id, shift)
                    if mode != "all":
                        key = (*key, mode)
                    enabled, crescendo_enabled, general_enabled = existing.get(
                        key, (is_default_on_coupler(key), False, None)
                    )
                    couplers.append(
                        Coupler(
                            source_id=source.object_id,
                            destination_id=destination.object_id,
                            octave_shift=shift,
                            enabled=enabled,
                            crescendo_enabled=crescendo_enabled,
                            source_slot=source.coupler_slot,
                            destination_slot=destination.coupler_slot,
                            general_enabled=general_enabled,
                            mode=mode,
                        )
                    )
        self._ctx.state.couplers = couplers
        self._ctx.state.refresh_cancellations()
        self._ctx.host._sync_general_routes()
