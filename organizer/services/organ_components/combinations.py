"""Combination presets and named combination sets (slots 0000-9999)."""
import random
import uuid
from dataclasses import replace
from typing import Any

from organizer.models import (
    piston_name,
    input_device_ids,
    CombinationPreset,
    DIVISIONALS_PER_KEYBOARD,
    Divisional,
    MAX_COMBINATIONS,
    is_default_on_coupler,
    midi_control_id,
)
from organizer.models.aux_registers import keys_for
from organizer.models.serialization import (
    _aux_records,
    _coupler_key_record,
    _divisional_records,
    _read_coupler_key,
    _read_divisionals,
)
from organizer.services.organ_components.context import OrganContext
from organizer.services.organ_components.helpers import validate_combination_number, required_name


class CombinationManager:
    def __init__(self, ctx: OrganContext) -> None:
        self._ctx = ctx

    def set_combination_states(
        self,
        voice_states: dict[int, bool],
        coupler_states: dict[tuple[str, str, int], bool],
        tremolo_states: dict[str, bool] | None = None,
        aux_states: dict[str, bool] | None = None,
        *,
        release_general: bool = False,
    ) -> None:
        """Recall: apply the stored states exactly (Crescendo's contribution
        is cleared). Tremolos and the section's switches are model-only: set,
        then their effective differences become assignment feedback."""
        # A set stored before a keyboard was removed may still name its switches.
        registers = {
            key: register for key, register in self._ctx.state.aux.items()
            if key in (aux_states or {})
        }
        tremolo_states = tremolo_states or {}
        tremolos = {
            keyboard_id: self._ctx.host._tremolos.tremolo(keyboard_id)
            for keyboard_id in tremolo_states
        }
        voices = {
            voice_id: self._ctx.host._voice(voice_id) for voice_id in voice_states
        }
        couplers_by_key = {
            coupler.key: coupler for coupler in self._ctx.state.couplers
        }
        couplers = {}
        for key in coupler_states:
            coupler = couplers_by_key.get(key)
            if coupler is None:
                raise ValueError("Coupler was not found")
            couplers[key] = coupler
        # The recalled registration is heard: an active piston gives way.
        heard_voices, heard_couplers = self._give_way(
            voices, couplers, release_general)
        previous_voices = {
            voice_id: (voice.enabled, voice.crescendo_enabled)
            for voice_id, voice in voices.items()
        }
        previous_couplers = {
            key: (coupler.enabled, coupler.crescendo_enabled)
            for key, coupler in couplers.items()
        }
        previous_tremolos = {
            keyboard_id: (tremolo.enabled, tremolo.crescendo_enabled)
            for keyboard_id, tremolo in tremolos.items()
        }
        effective_tremolos = self._ctx.host._tremolos.effective_snapshot()
        previous_registers = {
            key: (register.enabled, register.crescendo_enabled)
            for key, register in registers.items()
        }
        effective_aux = self._ctx.host._aux.effective_snapshot()
        request = self._ctx.host._request_change
        overridden = {
            voice_id: voice.is_enabled for voice_id, voice in voices.items()
            if voice.registration_enabled is not None
        }
        for voice_id, enabled in voice_states.items():
            voice = voices[voice_id]
            if voice.locked:
                continue
            heard = heard_voices.get(voice_id, voice.is_enabled)
            if not voice.cancelled and voice_id not in overridden and heard != bool(enabled) and request(
                midi_control_id("voice", voice_id),
                int(bool(enabled)),
                int(heard),
                "recall",
            ):
                continue  # applied independently when confirmed
            voice.enabled = enabled
            voice.crescendo_enabled = False
        for key, enabled in coupler_states.items():
            coupler = couplers[key]
            heard = heard_couplers.get(key, coupler.is_enabled)
            if not (coupler.cancelled or coupler.general_coupled) and (
                    heard != bool(enabled)) and request(
                midi_control_id("coupler", *key),
                int(bool(enabled)),
                int(heard),
                "recall",
            ):
                continue
            coupler.enabled = enabled
            coupler.crescendo_enabled = False
        for keyboard_id, enabled in tremolo_states.items():
            tremolos[keyboard_id].enabled = bool(enabled)
            tremolos[keyboard_id].crescendo_enabled = False
        for key, register in registers.items():
            register.enabled = bool(aux_states[key])
            register.crescendo_enabled = False
        try:
            self._ctx.host.save()
        except Exception:
            for keyboard_id, (enabled, crescendo_enabled) in previous_tremolos.items():
                tremolos[keyboard_id].enabled = enabled
                tremolos[keyboard_id].crescendo_enabled = crescendo_enabled
            for key, (enabled, crescendo_enabled) in previous_registers.items():
                registers[key].enabled = enabled
                registers[key].crescendo_enabled = crescendo_enabled
            for voice_id, (enabled, crescendo_enabled) in previous_voices.items():
                voice = voices[voice_id]
                voice.enabled = enabled
                voice.crescendo_enabled = crescendo_enabled
            for key, (enabled, crescendo_enabled) in previous_couplers.items():
                coupler = couplers[key]
                coupler.enabled = enabled
                coupler.crescendo_enabled = crescendo_enabled
            raise
        if overridden:  # only a cleared Crescendo can change what they sound
            current = self._ctx.host.effective_state_snapshot()
            current[0].update(overridden)
            self._ctx.host._flush_effective_changes(current[:2])
        self._ctx.host._tremolos.announce_effective(effective_tremolos)
        self._ctx.host._aux.announce_effective(effective_aux)

    def _give_way(
        self, voices: dict, couplers: dict, release_general: bool
    ) -> tuple[dict, dict]:
        """Release the active piston (``release_general``: a General too) for
        a recall of ``voices`` and ``couplers``. Returns what was heard of
        each before: their one request goes from there to the recalled state,
        so a stop on in both is never switched off in between. The other
        stops are flushed at once."""
        host = self._ctx.host
        general_id = self._ctx.active_general_id
        if general_id is None or not (
                release_general or piston_name(general_id) is not None):
            return {}, {}
        before = host.effective_state_snapshot()
        self._ctx.active_general_id = None
        host._general_switched_off(general_id)
        host._generals._apply_active_general()
        unchanged_voices, unchanged_couplers = dict(before[0]), dict(before[1])
        unchanged_voices.update(
            (voice_id, voice.is_enabled) for voice_id, voice in voices.items())
        unchanged_couplers.update(
            (key, coupler.is_enabled) for key, coupler in couplers.items())
        host._flush_effective_changes(
            (unchanged_voices, unchanged_couplers, *before[2:]))
        return (
            {voice_id: before[0].get(voice_id, False) for voice_id in voices},
            {key: before[1].get(key, False) for key in couplers},
        )

    def random_registration(self, rng: random.Random | None = None) -> None:
        """Random Voices: each voice of a keyboard is drawn with probability
        1/2, written to the hand registration like a recall. Couplers go off
        (own unisons stay), as do an active General or piston and the General
        Coupler; tremolos are left alone."""
        rng = rng or random.Random()
        state = self._ctx.state
        self._ctx.host._cancelers.set_general_coupler(False)
        carried = dict.fromkeys(
            voice_id for keyboard in state.keyboards
            for voice_id in keyboard.voice_ids or [] if voice_id in state.voices
        )
        self.set_combination_states(
            {voice_id: rng.random() < 0.5 for voice_id in carried},
            {coupler.key: is_default_on_coupler(coupler.key)
             for coupler in state.couplers},
            release_general=True,
        )

    def save_combination(self, number: int) -> None:
        validate_combination_number(number)
        previous = self._ctx.state.combination_presets.get(number)
        self._store_preset(number, CombinationPreset(
            voice_states={
                # Cancelers are not stored: keep the drawn state.
                voice_id: self._captured(
                    voice_id, previous.voice_states if previous else {})
                for voice_id in self._ctx.state.voices
            },
            coupler_states={
                coupler.key: coupler.is_enabled
                for coupler in self._ctx.state.couplers
            },
            tremolo_states={
                keyboard_id: tremolo.is_enabled
                for keyboard_id, tremolo in self._ctx.state.tremolos.items()
            },
            aux_states={
                key: register.is_enabled
                for key, register in self._ctx.state.aux.items()
            },
            divisionals=dict(previous.divisionals) if previous else {},
        ), previous)

    def _captured(self, voice_id: int, previous: dict[int, bool]) -> bool:
        """What a Set stores for a voice: its drawn state, or for a voice beyond
        the voice limit whatever was stored before."""
        voice = self._ctx.state.voices[voice_id]
        if voice.locked:
            return previous.get(voice_id, False)
        if voice.registration_enabled is not None:  # the hand, not the number
            return voice.enabled or voice.crescendo_enabled
        return voice.drawn

    def save_divisional(self, number: int, keyboard_id: str, index: int) -> None:
        validate_combination_number(number)
        keyboard = self._divisional_keyboard(keyboard_id, index)
        previous = self._ctx.state.combination_presets.get(number)
        preset = previous or CombinationPreset()
        tremolo = self._ctx.state.tremolos.get(keyboard_id)
        kept = preset.divisionals.get((keyboard_id, index))
        divisional = Divisional(
            {
                voice_id: self._captured(voice_id, kept.voice_states if kept else {})
                for voice_id in keyboard.voice_ids or []
            },
            tremolo is not None and tremolo.is_enabled,
            {key: self._ctx.state.aux[key].is_enabled
             for key in self._accessory_keys(keyboard)},
        )
        self._store_preset(number, replace(preset, divisionals={
            **preset.divisionals, (keyboard_id, index): divisional,
        }), previous)

    def recall_divisional(
        self, number: int, keyboard_id: str, index: int
    ) -> tuple[dict[int, bool], dict[str, bool]] | None:
        """Apply a stored divisional to its keyboard; None when empty."""
        validate_combination_number(number)
        keyboard = self._divisional_keyboard(keyboard_id, index)
        preset = self._ctx.state.combination_presets.get(number)
        divisional = preset and preset.divisionals.get((keyboard_id, index))
        if not divisional:
            return None
        voices = {
            voice_id: divisional.voice_states.get(voice_id, False)
            for voice_id in keyboard.voice_ids or []
        }
        tremolos = {keyboard_id: divisional.tremolo}
        accessories = {
            key: divisional.aux_states.get(key, False)
            for key in self._accessory_keys(keyboard)
        }
        self.set_combination_states(voices, {}, tremolos, accessories)
        return voices, tremolos

    def _accessory_keys(self, keyboard: Any) -> list[str]:
        """The keyboard's accessories; its floating coupler is not divisional."""
        return [key for key in keys_for([keyboard]) if key.startswith("acc:")]

    def _divisional_keyboard(self, keyboard_id: str, index: int) -> Any:
        if not 0 <= index < DIVISIONALS_PER_KEYBOARD:
            raise ValueError("Divisional number must be between 1 and 8")
        keyboard = next(
            (k for k in self._ctx.state.keyboards if k.object_id == keyboard_id), None)
        if keyboard is None:
            raise ValueError(f"Unknown keyboard: {keyboard_id}")
        return keyboard

    def _store_preset(
        self, number: int, preset: CombinationPreset,
        previous: CombinationPreset | None,
    ) -> None:
        self._ctx.state.combination_presets[number] = preset
        try:
            self._ctx.host.save()
            self._save_combination_slots()
        except Exception:
            if previous is None:
                self._ctx.state.combination_presets.pop(number)
            else:
                self._ctx.state.combination_presets[number] = previous
            raise

    def create_combination_config(self, name: str) -> str:
        if self._ctx.active_profile_id is None:
            raise ValueError("Create or load an instrument profile first")
        name = required_name(name)
        self._validate_combination_config_name(name)
        config_id = uuid.uuid4().hex
        config = {
            "config_id": config_id,
            "name": name,
            "slots": self._combination_slot_records(),
        }
        configurations = [*self._ctx.host._combination_configs, config]
        self._persist_combination_config_data(configurations, config_id)
        self._ctx.host._combination_configs = configurations
        self._ctx.active_combination_id = config_id
        return config_id

    def save_combination_config(self) -> None:
        config = self._active_combination_config()
        configurations = [
            {
                **item,
                "slots": (
                    self._combination_slot_records()
                    if item["config_id"] == config["config_id"]
                    else item["slots"]
                ),
            }
            for item in self._ctx.host._combination_configs
        ]
        self._persist_combination_config_data(
            configurations, self._ctx.active_combination_id or ""
        )
        self._ctx.host._combination_configs = configurations

    def load_combination_config(self, config_id: str) -> None:
        if self._ctx.active_profile_id is None:
            raise ValueError("Create or load an instrument profile first")
        config = next(
            (
                item
                for item in self._ctx.host._combination_configs
                if item["config_id"] == config_id
            ),
            None,
        )
        if config is None:
            raise ValueError("Combination set was not found")
        presets = self._combination_presets_from_slots(config["slots"])
        self._validate_combination_presets(config["name"], presets)
        self._ctx.profile_store.save_combination_configs(
            self._ctx.active_profile_id, self._ctx.host._combination_configs, config_id
        )
        self._ctx.state.combination_presets = presets
        self._ctx.active_combination_id = config_id

    def rename_combination_config(self, config_id: str, name: str) -> None:
        name = required_name(name)
        self._validate_combination_config_name(name, excluding_id=config_id)
        configurations = [
            {
                **item,
                "name": name if item["config_id"] == config_id else item["name"],
            }
            for item in self._ctx.host._combination_configs
        ]
        if len(configurations) == len(self._ctx.host._combination_configs) and not any(
            item["config_id"] == config_id for item in self._ctx.host._combination_configs
        ):
            raise ValueError("Combination set was not found")
        self._persist_combination_config_data(
            configurations, self._ctx.active_combination_id or ""
        )
        self._ctx.host._combination_configs = configurations

    def delete_combination_config(self, config_id: str) -> None:
        if self._ctx.active_profile_id is None:
            raise ValueError("Create or load an instrument profile first")
        if len(self._ctx.host._combination_configs) <= 1:
            raise ValueError("A profile must keep at least one combination set")
        configurations = [
            item
            for item in self._ctx.host._combination_configs
            if item["config_id"] != config_id
        ]
        if len(configurations) == len(self._ctx.host._combination_configs):
            raise ValueError("Combination set was not found")
        was_active = self._ctx.active_combination_id == config_id
        active_id = self._ctx.active_combination_id
        if was_active:
            active_id = configurations[0]["config_id"]
        self._persist_combination_config_data(configurations, active_id or "")
        self._ctx.host._combination_configs = configurations
        self._ctx.active_combination_id = active_id
        if was_active:
            self._ctx.state.combination_presets = self._combination_presets_from_slots(
                configurations[0]["slots"]
            )

    def _active_combination_config(self) -> dict[str, Any]:
        if self._ctx.active_profile_id is None or self._ctx.active_combination_id is None:
            raise ValueError("Create or load an instrument profile first")
        return next(
            item
            for item in self._ctx.host._combination_configs
            if item["config_id"] == self._ctx.active_combination_id
        )

    def _validate_combination_config_name(
        self, name: str, *, excluding_id: str | None = None
    ) -> None:
        if self._ctx.active_profile_id is None:
            raise ValueError("Create or load an instrument profile first")
        if any(
            item["config_id"] != excluding_id
            and item["name"].casefold() == name.casefold()
            for item in self._ctx.host._combination_configs
        ):
            raise ValueError(f"A combination set named '{name}' already exists")

    def _save_combination_slots(self) -> None:
        if self._ctx.active_profile_id is None or self._ctx.active_combination_id is None:
            return
        configurations = [
            {
                **item,
                "slots": (
                    self._combination_slot_records()
                    if item["config_id"] == self._ctx.active_combination_id
                    else item["slots"]
                ),
            }
            for item in self._ctx.host._combination_configs
        ]
        self._persist_combination_config_data(
            configurations, self._ctx.active_combination_id
        )
        self._ctx.host._combination_configs = configurations

    def _persist_combination_config_data(
        self, configurations: list[dict[str, Any]], active_id: str
    ) -> None:
        if self._ctx.active_profile_id is None:
            raise ValueError("Create or load an instrument profile first")
        self._ctx.profile_store.save_combination_configs(
            self._ctx.active_profile_id, configurations, active_id
        )

    def _combination_presets_from_slots(
        self, slots: list[dict[str, Any]]
    ) -> dict[int, CombinationPreset]:
        presets: dict[int, CombinationPreset] = {}
        for slot in slots:
            voice_states = {
                item["voice_id"]: item["state"]
                for item in slot["voice_states"]
            }
            coupler_states = {
                _read_coupler_key(item): item["state"]
                for item in slot["coupler_states"]
            }
            # Optional (additive): missing = every tremolo off.
            tremolo_states = {
                item["keyboard_id"]: item["state"]
                for item in slot.get("tremolo_states", [])
            }
            divisionals = _read_divisionals(slot.get("divisionals", []))
            aux_states = {
                item["key"]: item["state"] for item in slot.get("aux_states", [])
            }
            if (voice_states or coupler_states or tremolo_states or divisionals
                    or aux_states):
                presets[slot["number"]] = CombinationPreset(
                    voice_states, coupler_states, tremolo_states, divisionals,
                    aux_states,
                )
        return presets

    def _validate_combination_presets(
        self, name: str, presets: dict[int, CombinationPreset]
    ) -> None:
        known_voice_ids = set(self._ctx.state.voices)
        known_coupler_keys = {item.key for item in self._ctx.state.couplers}
        for number, preset in presets.items():
            if not set(preset.voice_states).union(
                *(item.voice_states for item in preset.divisionals.values())
            ) <= known_voice_ids:
                raise ValueError(
                    f"Combination set '{name}', slot {number} references an unknown voice"
                )
            if not set(preset.coupler_states) <= known_coupler_keys:
                raise ValueError(
                    f"Combination set '{name}', slot {number} references an unknown coupler"
                )

    def _combination_slot_records(self) -> list[dict[str, Any]]:
        presets = self._ctx.state.combination_presets
        slots = []
        for number in range(MAX_COMBINATIONS):
            preset = presets.get(number)
            tremolo_records = [
                {"keyboard_id": keyboard_id, "state": True}
                for keyboard_id, state in (
                    preset.tremolo_states.items() if preset is not None else ()
                )
                if state
            ]
            slots.append(
                {
                    "number": number,
                    "voice_states": (
                        [
                            {"voice_id": voice_id, "state": state}
                            for voice_id, state in sorted(
                                preset.voice_states.items()
                            )
                        ]
                        if preset is not None
                        else []
                    ),
                    "coupler_states": (
                        [
                            {
                                **_coupler_key_record(key),
                                "state": state,
                            }
                            for key, state in sorted(preset.coupler_states.items())
                        ]
                        if preset is not None
                        else []
                    ),
                    # Only when a tremolo is on, so other slots keep the
                    # original shape (missing = all off).
                    **(
                        {"tremolo_states": tremolo_records}
                        if tremolo_records
                        else {}
                    ),
                    **_aux_records(
                        "aux_states", preset.aux_states if preset else {}),
                    **_divisional_records(preset.divisionals if preset else {}),
                }
            )
        return slots

    def combination_states(
        self, number: int
    ) -> CombinationPreset:
        validate_combination_number(number)
        preset = self._ctx.state.combination_presets.get(number)
        return CombinationPreset(
            voice_states={
                voice_id: (
                    preset.voice_states.get(voice_id, False)
                    if preset is not None
                    else False
                )
                for voice_id in self._ctx.state.voices
            },
            coupler_states={
                coupler.key: (
                    preset.coupler_states.get(
                        coupler.key, is_default_on_coupler(coupler.key)
                    )
                    if preset is not None
                    else is_default_on_coupler(coupler.key)
                )
                for coupler in self._ctx.state.couplers
            },
            tremolo_states={
                keyboard.object_id: (
                    preset.tremolo_states.get(keyboard.object_id, False)
                    if preset is not None
                    else False
                )
                for keyboard in self._ctx.state.keyboards
            },
            aux_states={
                key: preset is not None and preset.aux_states.get(key, False)
                for key in self._ctx.state.aux
            },
        )

    def set_selected_combination(self, number: int) -> None:
        validate_combination_number(number)
        if self._ctx.state.selected_combination == number:
            return
        previous = self._ctx.state.selected_combination
        self._ctx.state.selected_combination = number
        # Persisted by the next flush (30 ms poll / close), not per click.
        self._ctx.host.save_deferred()

    def _validate_combinations_device(self, device_id: str) -> None:
        assigned_devices = input_device_ids(self._ctx.state.keyboards)
        if device_id in assigned_devices:
            raise ValueError(
                "The Combinations device cannot share a MIDI endpoint with "
                "keyboards"
            )
