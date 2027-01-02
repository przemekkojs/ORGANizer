"""Instrument profiles, configuration import/export and device-info serialization."""
import copy
import logging
import uuid
from pathlib import Path
from typing import Any

from midi.config import ConfigStore
from midi.device import MidiDeviceInfo
from organizer.models import MAX_COMBINATIONS, OrganState, midi_control_id
from organizer.models.engine_options import default_new_mode
from organizer.services.organ_components.context import OrganContext
from organizer.services.organ_components.helpers import stable_endpoint_id, required_name, string, optional_string
from organizer.services.organ_components.pruning import prune_slots, prune_stages

# Keep the original logger name so log records are unchanged.
logger = logging.getLogger("organizer.services.organ_service")


class ProfileManager:
    def __init__(self, ctx: OrganContext) -> None:
        self._ctx = ctx

    def active_profile_created(self) -> str | None:
        profile_id = self._ctx.active_profile_id
        if profile_id is None:
            return None
        return self._ctx.profile_store.created(profile_id)

    def list_profiles(self) -> list[dict[str, str]]:
        profiles = self._ctx.profile_store.list_profiles()
        errors = list(self._ctx.profile_store.last_errors)
        errors.extend(self._ctx.host._migration_errors)
        if self._ctx.host._startup_profile_error is not None:
            errors.insert(0, self._ctx.host._startup_profile_error)
        self._ctx.host._profile_storage_errors = list(dict.fromkeys(errors))
        return profiles

    def create_profile(self, name: str) -> str:
        self._ctx.host.flush()
        name = required_name(name)
        self._ctx.host._sync_crescendo_routes()
        profile_id = uuid.uuid4().hex
        current_stages = self._ctx.state.to_dict()["crescendo_stages"]
        if self._ctx.host._crescendo_configs:
            config_id_mapping = {
                item["config_id"]: uuid.uuid4().hex
                for item in self._ctx.host._crescendo_configs
            }
            active_source_id = self._ctx.active_crescendo_id
            if active_source_id not in config_id_mapping:
                active_source_id = self._ctx.host._crescendo_configs[0]["config_id"]
            configs = [
                {
                    "config_id": config_id_mapping[item["config_id"]],
                    "name": item["name"],
                    "stages": copy.deepcopy(
                        current_stages
                        if item["config_id"] == active_source_id
                        else item["stages"]
                    ),
                }
                for item in self._ctx.host._crescendo_configs
            ]
            config_id = config_id_mapping[active_source_id]
        else:
            config_id = uuid.uuid4().hex
            configs = [
                {
                    "config_id": config_id,
                    "name": "Default",
                    "stages": current_stages,
                }
            ]
        if self._ctx.host._combination_configs:
            combination_id_mapping = {
                item["config_id"]: uuid.uuid4().hex
                for item in self._ctx.host._combination_configs
            }
            active_combination_source_id = self._ctx.active_combination_id
            if active_combination_source_id not in combination_id_mapping:
                active_combination_source_id = self._ctx.host._combination_configs[0][
                    "config_id"
                ]
            combination_configs = [
                {
                    "config_id": combination_id_mapping[item["config_id"]],
                    "name": item["name"],
                    "slots": copy.deepcopy(
                        self._ctx.host._combination_slot_records()
                        if item["config_id"] == active_combination_source_id
                        else item["slots"]
                    ),
                }
                for item in self._ctx.host._combination_configs
            ]
            active_combination_id = combination_id_mapping[
                active_combination_source_id
            ]
        else:
            active_combination_id = uuid.uuid4().hex
            combination_configs = [
                {
                    "config_id": active_combination_id,
                    "name": "Default",
                    "slots": self._ctx.host._combination_slot_records(),
                }
            ]
        self._ctx.profile_store.save_profile(
            profile_id,
            name,
            self._ctx.state.to_dict(),
            combination_configs,
            active_combination_id,
            configs,
            config_id,
            self._serialize_device_infos(),
        )
        self._ctx.active_profile_id = profile_id
        self._ctx.active_profile_name = name
        self._ctx.host._combination_configs = combination_configs
        self._ctx.active_combination_id = active_combination_id
        self._ctx.host._crescendo_configs = configs
        self._ctx.active_crescendo_id = config_id
        self._ctx.profile_store.set_last_used_profile(profile_id)
        return profile_id

    def create_empty_profile(self, name: str) -> str:
        self._ctx.host.flush()
        name = required_name(name)
        profile_id = uuid.uuid4().hex
        config_id = uuid.uuid4().hex
        empty_state = OrganState(engine_mode=default_new_mode())
        empty_state.ensure_crescendo()
        configs = [
            {
                "config_id": config_id,
                "name": "Default",
                "stages": [],
            }
        ]
        combination_id = uuid.uuid4().hex
        combination_configs = [
            {
                "config_id": combination_id,
                "name": "Default",
                "slots": [
                    {
                        "number": number,
                        "voice_states": [],
                        "coupler_states": [],
                    }
                    for number in range(MAX_COMBINATIONS)
                ],
            }
        ]
        self._ctx.profile_store.save_profile(
            profile_id,
            name,
            empty_state.to_dict(),
            combination_configs,
            combination_id,
            configs,
            config_id,
            [],
        )
        try:
            self._ctx.profile_store.set_last_used_profile(profile_id)
        except Exception:
            self._ctx.profile_store.delete_profile(profile_id)
            raise

        self._end_playing_aids()
        self._ctx.state = empty_state
        self._ctx.active_general_id = None
        self._ctx.device_infos = {}
        self._ctx.host._combination_configs = combination_configs
        self._ctx.active_combination_id = combination_id
        self._ctx.host._crescendo_configs = configs
        self._ctx.active_profile_id = profile_id
        self._ctx.active_profile_name = name
        self._ctx.active_crescendo_id = config_id
        self._ctx.host._profile_storage_errors = []
        self._ctx.host._startup_profile_error = None
        return profile_id

    def save_profile(self) -> None:
        if self._ctx.active_profile_id is None or self._ctx.active_profile_name is None:
            raise ValueError("Create or load an instrument profile first")
        self._persist_active_profile()
        self._ctx.profile_store.set_last_used_profile(self._ctx.active_profile_id)

    def load_profile(self, profile_id: str) -> None:
        self._ctx.host.flush()
        data = self._ctx.profile_store.load_profile(profile_id)
        state_data = dict(data["state"])
        config_data = data["crescendo_configs"]
        for config in config_data:
            OrganState.from_dict({"crescendo_stages": config["stages"]})
        state_data.pop("combination_presets", None)
        state_data["crescendo_stages"] = []
        known = OrganState.from_dict(state_data)
        # Profiles saved before removals cleaned every set and configuration
        # still name what is gone: drop those entries instead of refusing.
        voice_ids = set(known.voices)
        coupler_keys = {item.key for item in known.couplers}
        for config in data["combination_configs"]:
            config["slots"] = prune_slots(config["slots"], voice_ids, coupler_keys)
        for config in config_data:
            config["stages"] = prune_stages(
                config["stages"], voice_ids, coupler_keys
            )
        active_config = next(
            item
            for item in config_data
            if item["config_id"] == data["active_crescendo_id"]
        )
        active_set = next(
            item
            for item in data["combination_configs"]
            if item["config_id"] == data["active_combination_id"]
        )
        state_data["crescendo_stages"] = active_config["stages"]
        loaded_state = OrganState.from_dict(state_data)
        loaded_state.combination_presets = (
            self._ctx.host._combination_presets_from_slots(active_set["slots"])
        )
        loaded_device_infos = self._read_device_infos(data["midi_devices"])
        self._ctx.profile_store.set_last_used_profile(profile_id)

        self._end_playing_aids()
        silenced = self._silenced_on_couplers()
        self._ctx.state = loaded_state
        self._ctx.active_general_id = None
        self._ctx.device_infos = loaded_device_infos
        self._ctx.host._regenerate_couplers()
        self._resound_couplers(silenced)
        self._ctx.host._sync_crescendo_routes()
        self._ctx.host._combination_configs = data["combination_configs"]
        self._ctx.active_combination_id = data["active_combination_id"]
        self._ctx.host._crescendo_configs = config_data
        self._ctx.active_profile_id = data["profile_id"]
        self._ctx.active_profile_name = data["name"]
        self._ctx.active_crescendo_id = data["active_crescendo_id"]
        self._ctx.host._profile_storage_errors = []
        self._ctx.host._startup_profile_error = None

    def drop_removed_entries(self) -> None:
        """After a removal: no set or configuration keeps naming the removed
        voices and couplers, the inactive ones included."""
        state = self._ctx.state
        voice_ids = set(state.voices)
        coupler_keys = {item.key for item in state.couplers}
        for preset in state.combination_presets.values():
            for key in set(preset.coupler_states) - coupler_keys:
                del preset.coupler_states[key]
        self._ctx.host._combination_configs = [
            {**item, "slots": prune_slots(item["slots"], voice_ids, coupler_keys)}
            for item in self._ctx.host._combination_configs
        ]
        self._ctx.host._crescendo_configs = [
            {**item, "stages": prune_stages(item["stages"], voice_ids, coupler_keys)}
            for item in self._ctx.host._crescendo_configs
        ]

    def rename_profile(self, profile_id: str, name: str) -> None:
        name = required_name(name)
        data = self._ctx.profile_store.load_profile(profile_id)
        self._ctx.profile_store.save_profile(
            profile_id,
            name,
            data["state"],
            data["combination_configs"],
            data["active_combination_id"],
            data["crescendo_configs"],
            data["active_crescendo_id"],
            data["midi_devices"],
        )
        if profile_id == self._ctx.active_profile_id:
            self._ctx.active_profile_name = name

    def delete_profile(self, profile_id: str) -> None:
        self._ctx.profile_store.delete_profile(profile_id)
        if profile_id == self._ctx.active_profile_id:
            self._ctx.active_profile_id = None
            self._ctx.active_profile_name = None
            self._ctx.active_crescendo_id = None
            self._ctx.host._crescendo_configs = []
            self._ctx.host._combination_configs = []
            self._ctx.active_combination_id = None

    def _persist_active_profile(self) -> None:
        if self._ctx.active_profile_id is None or self._ctx.active_profile_name is None:
            raise ValueError("Create or load an instrument profile first")
        self._ctx.host._sync_crescendo_routes()
        self._ctx.host._profile_dirty = False  # written below
        state_data = self._ctx.state.to_dict()
        crescendo_configs = [
            {
                **item,
                "stages": (
                    state_data["crescendo_stages"]
                    if item["config_id"] == self._ctx.active_crescendo_id
                    else item["stages"]
                ),
            }
            for item in self._ctx.host._crescendo_configs
        ]
        combination_configs = [
            {
                **item,
                "slots": (
                    self._ctx.host._combination_slot_records()
                    if item["config_id"] == self._ctx.active_combination_id
                    else item["slots"]
                ),
            }
            for item in self._ctx.host._combination_configs
        ]
        self._ctx.profile_store.save_profile(
            self._ctx.active_profile_id,
            self._ctx.active_profile_name,
            state_data,
            combination_configs,
            self._ctx.active_combination_id or "",
            crescendo_configs,
            self._ctx.active_crescendo_id or "",
            self._serialize_device_infos(),
        )

    def _serialize_device_infos(self) -> list[dict[str, Any]]:
        return [
            {
                "device_id": item.device_id,
                "name": item.name,
                "input_name": item.input_name,
                "output_name": item.output_name,
                "input_id": item.input_id,
                "output_id": item.output_id,
                "legacy_port_name": item.legacy_port_name,
            }
            for item in self._ctx.device_infos.values()
        ]

    def export_configuration(self, path: str | Path) -> None:
        self._ctx.host._sync_crescendo_routes()
        ConfigStore(path).save(
            {
                "version": 1,
                "devices": {},
                "routes": [],
                "organizer": self._ctx.state.to_dict(),
                "midi_devices": [
                    {
                        "device_id": item.device_id,
                        "name": item.name,
                        "input_name": item.input_name,
                        "output_name": item.output_name,
                        "input_id": item.input_id,
                        "output_id": item.output_id,
                        "legacy_port_name": item.legacy_port_name,
                    }
                    for item in self._ctx.device_infos.values()
                ],
            }
        )

    def _end_playing_aids(self) -> None:
        """This state is about to be replaced, and the General Coupler and
        Sostenuto with it: no difference of the next one would say Off."""
        host = self._ctx.host
        host.release_sostenuto()
        if not self._ctx.state.general_coupler_on:
            return
        send_host = getattr(host._requests.requester, "send_host", None)
        if send_host is not None:
            for coupler in self._ctx.state.couplers:
                if coupler.general_coupled and not (
                        coupler.is_enabled or coupler.cancelled):
                    send_host(midi_control_id("coupler", *coupler.key), 0)
        host._aid_switched_off(midi_control_id("general-coupler"))

    def _silenced_on_couplers(self) -> set[tuple]:
        """Couplers that are on but held Off at the host by C or O."""
        return {c.key for c in self._ctx.state.couplers
                if c.cancelled and c.is_enabled}

    def _resound_couplers(self, silenced: set[tuple]) -> None:
        """Another state starts with C and O on: where it keeps a silenced
        coupler on, no state difference would tell the host."""
        send_host = getattr(self._ctx.host._requests.requester, "send_host", None)
        if send_host is None:
            return
        for coupler in self._ctx.state.couplers:
            if coupler.key in silenced and coupler.sounds:
                send_host(midi_control_id("coupler", *coupler.key), 1)

    def import_configuration(self, path: str | Path) -> None:
        self._ctx.host.flush()
        data = ConfigStore(path).load()
        organizer = data.get("organizer", {})
        if not isinstance(organizer, dict):
            raise ValueError("Organizer configuration must be a JSON object")
        self._end_playing_aids()
        silenced = self._silenced_on_couplers()
        self._ctx.state = (
            OrganState.from_dict(organizer) if organizer
            else OrganState(engine_mode=default_new_mode()))
        self._ctx.state.ensure_crescendo()
        self._ctx.active_general_id = None
        self._ctx.device_infos = self._read_device_infos(data.get("midi_devices", []))
        self._ctx.host._regenerate_couplers()
        self._resound_couplers(silenced)
        self._ctx.host.save()

    @staticmethod
    def _read_device_infos(value: Any) -> dict[str, MidiDeviceInfo]:
        if not isinstance(value, list):
            raise ValueError("MIDI device configuration must be a list")
        devices = {}
        for item in value:
            if not isinstance(item, dict):
                raise ValueError("Invalid MIDI device configuration")
            input_name = optional_string(item.get("input_name"))
            output_name = optional_string(item.get("output_name"))
            if input_name is None and isinstance(item.get("input_port"), str):
                input_name = item["input_port"]
            if output_name is None and isinstance(item.get("output_port"), str):
                output_name = item["output_port"]
            legacy_value = item.get(
                "legacy_port_name",
                item.get("port_name", item.get("port_id", item.get("port"))),
            )
            legacy_port_name = (
                legacy_value if isinstance(legacy_value, str) else None
            )
            direction = item.get("direction")
            if legacy_port_name is not None:
                if direction == "input" and input_name is None:
                    input_name = legacy_port_name
                elif direction == "output" and output_name is None:
                    output_name = legacy_port_name
            if (
                legacy_port_name is not None
                and input_name is None
                and output_name is None
            ):
                # LOG: logger.warning(
                # LOG:     "Legacy MIDI endpoint '%s' has no direction; leaving it "
                # LOG:     "unassigned until an input or output is selected.",
                # LOG:     legacy_port_name,
                # LOG: )
                pass  # LOG: placeholder
            elif (
                input_name is None
                and output_name is None
                and any(
                    isinstance(item.get(key), int)
                    and not isinstance(item.get(key), bool)
                    for key in ("input_port", "output_port", "port")
                )
            ):
                # LOG: logger.warning(
                # LOG:     "Legacy MIDI device '%s' stores runtime port indices only; "
                # LOG:     "the endpoint assignments were left unconfigured.",
                # LOG:     item.get("name", item.get("device_id", "unknown")),
                # LOG: )
                pass  # LOG: placeholder
            info = MidiDeviceInfo(
                device_id=string(item, "device_id"),
                name=string(item, "name"),
                input_name=input_name,
                output_name=output_name,
                input_port=None,
                output_port=None,
                input_id=optional_string(item.get("input_id"))
                or stable_endpoint_id("input", input_name),
                output_id=optional_string(item.get("output_id"))
                or stable_endpoint_id("output", output_name),
                legacy_port_name=legacy_port_name,
            )
            devices[info.device_id] = info
        return devices
