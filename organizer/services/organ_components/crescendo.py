"""Crescendo stages, routes, transitions and named Crescendo configurations."""
import uuid
from typing import Any

from organizer.models import CrescendoStage, MAX_CRESCENDO_STAGES, OrganState
from organizer.services.organ_components.cancelers import GROUP_KINDS
from organizer.services.organ_components.context import OrganContext
from organizer.services.organ_components.helpers import new_id, required_name


def cc_to_stage(cc: int, stage_count: int) -> int:
    """Map a CC value (0-127) onto stage 0..stage_count-1 (0 when no stages)."""
    if stage_count <= 0:
        return 0
    return min(stage_count - 1, max(0, cc) * stage_count // 128)


def stage_to_cc(stage: int, stage_count: int) -> int:
    """Lowest CC value (0-127) that maps to ``stage``."""
    if stage_count <= 0:
        return 0
    stage = min(max(0, stage), stage_count - 1)
    return min(127, -(-stage * 128 // stage_count))


class CrescendoManager:
    def __init__(self, ctx: OrganContext) -> None:
        self._ctx = ctx

    def stage_count(self) -> int:
        return len(self._ctx.state.crescendo_stages)

    def stage_for_cc(self, cc: int) -> int:
        return cc_to_stage(cc, self.stage_count())

    def cc_for_stage(self, stage: int) -> int:
        return stage_to_cc(stage, self.stage_count())

    def _reapply_if_active(self) -> None:
        """Stage count changed: the CC value maps to a different stage."""
        controller = self._ctx.state.crescendo
        if controller is None or not controller.active:
            return
        before = self._ctx.host.effective_state_snapshot()
        self._apply_current_crescendo_value()
        self._ctx.host._flush_effective_changes(before)

    def create_crescendo_config(self, name: str) -> str:
        if self._ctx.active_profile_id is None:
            raise ValueError("Create or load an instrument profile first")
        name = required_name(name)
        self._validate_crescendo_config_name(name)
        config_id = uuid.uuid4().hex
        config = {
            "config_id": config_id,
            "name": name,
            "stages": self._ctx.state.to_dict()["crescendo_stages"],
        }
        configurations = [*self._ctx.host._crescendo_configs, config]
        self._ctx.profile_store.save_crescendo_configs(
            self._ctx.active_profile_id, configurations, config_id
        )
        self._ctx.host._crescendo_configs = configurations
        self._ctx.active_crescendo_id = config_id
        return config_id

    def save_crescendo_config(self) -> None:
        config = self._active_crescendo_config()
        configurations = [
            {
                **item,
                "stages": (
                    self._ctx.state.to_dict()["crescendo_stages"]
                    if item["config_id"] == config["config_id"]
                    else item["stages"]
                ),
            }
            for item in self._ctx.host._crescendo_configs
        ]
        self._persist_crescendo_config_data(configurations)
        self._ctx.host._crescendo_configs = configurations

    def load_crescendo_config(self, config_id: str) -> None:
        if self._ctx.active_profile_id is None:
            raise ValueError("Create or load an instrument profile first")
        config = next(
            (
                item
                for item in self._ctx.host._crescendo_configs
                if item["config_id"] == config_id
            ),
            None,
        )
        if config is None:
            raise ValueError("Crescendo configuration was not found")
        loaded_state = self._state_with_stages(config["stages"])
        self._ctx.profile_store.save_crescendo_configs(
            self._ctx.active_profile_id,
            self._ctx.host._crescendo_configs,
            config_id,
        )
        self._ctx.state = loaded_state
        self._ctx.host._apply_active_general()
        self._ctx.active_crescendo_id = config_id
        self._apply_current_crescendo_value()
        self._ctx.host.save()

    def rename_crescendo_config(self, config_id: str, name: str) -> None:
        if self._ctx.active_profile_id is None:
            raise ValueError("Create or load an instrument profile first")
        name = required_name(name)
        self._validate_crescendo_config_name(name, excluding_id=config_id)
        data = self._ctx.profile_store.load_profile(self._ctx.active_profile_id)
        configs = data["crescendo_configs"]
        config = next(
            (item for item in configs if item["config_id"] == config_id),
            None,
        )
        if config is None:
            raise ValueError("Crescendo configuration was not found")
        config["name"] = name
        self._ctx.profile_store.save_profile(
            data["profile_id"],
            data["name"],
            data["state"],
            data["combination_configs"],
            data["active_combination_id"],
            configs,
            data["active_crescendo_id"],
            data["midi_devices"],
        )
        active_config = next(
            item for item in self._ctx.host._crescendo_configs if item["config_id"] == config_id
        )
        active_config["name"] = name

    def delete_crescendo_config(self, config_id: str) -> None:
        if self._ctx.active_profile_id is None:
            raise ValueError("Create or load an instrument profile first")
        if len(self._ctx.host._crescendo_configs) <= 1:
            raise ValueError("A profile must keep at least one Crescendo configuration")
        data = self._ctx.profile_store.load_profile(self._ctx.active_profile_id)
        configs = [
            item
            for item in data["crescendo_configs"]
            if item["config_id"] != config_id
        ]
        if len(configs) == len(data["crescendo_configs"]):
            raise ValueError("Crescendo configuration was not found")
        was_active = self._ctx.active_crescendo_id == config_id
        active_id = data["active_crescendo_id"]
        if active_id == config_id:
            active_id = configs[0]["config_id"]
        self._ctx.profile_store.save_profile(
            data["profile_id"],
            data["name"],
            data["state"],
            data["combination_configs"],
            data["active_combination_id"],
            configs,
            active_id,
            data["midi_devices"],
        )
        self._ctx.host._crescendo_configs = configs
        self._ctx.active_crescendo_id = active_id
        if was_active:
            selected = next(item for item in configs if item["config_id"] == active_id)
            self._ctx.state = self._state_with_stages(selected["stages"])
            self._ctx.host._apply_active_general()
            self._apply_current_crescendo_value()
            self._ctx.host.save()

    def _state_with_stages(self, stages: Any) -> OrganState:
        """A rebuilt state with other Crescendo stages that keeps the
        runtime-only group switches and received pedal positions
        (reset only on app start and profile load). The caller re-applies the active General."""
        current = self._ctx.state
        data = current.to_dict()
        data["crescendo_stages"] = stages
        state = OrganState.from_dict(data)
        switches = {keyboard.object_id: keyboard for keyboard in current.keyboards}
        for kind in GROUP_KINDS:
            setattr(state, f"general_{kind}_on", getattr(current, f"general_{kind}_on"))
            for keyboard in state.keyboards:
                old = switches.get(keyboard.object_id)
                setattr(keyboard, f"{kind}_on",
                        True if old is None else getattr(old, f"{kind}_on"))
        state.general_coupler_on = current.general_coupler_on
        received = {
            item.object_id
            for item in (*current.swells, *current.general_swells,
                         current.crescendo, current.combinations)
            if item is not None and item.value_received
        }
        for item in (*state.swells, *state.general_swells,
                     state.crescendo, state.combinations):
            if item is not None:
                item.value_received = item.object_id in received
        state.refresh_cancellations()
        return state

    def _active_crescendo_config(self) -> dict[str, Any]:
        if self._ctx.active_profile_id is None or self._ctx.active_crescendo_id is None:
            raise ValueError("Create or load an instrument profile first")
        return next(
            item
            for item in self._ctx.host._crescendo_configs
            if item["config_id"] == self._ctx.active_crescendo_id
        )

    def _validate_crescendo_config_name(
        self, name: str, *, excluding_id: str | None = None
    ) -> None:
        if self._ctx.active_profile_id is None:
            raise ValueError("Create or load an instrument profile first")
        if any(
            item["config_id"] != excluding_id
            and item["name"].casefold() == name.casefold()
            for item in self._ctx.host._crescendo_configs
        ):
            raise ValueError(
                f"A Crescendo configuration named '{name}' already exists"
            )

    def _apply_current_crescendo_value(self) -> None:
        for voice in self._ctx.state.voices.values():
            if not voice.locked:
                voice.crescendo_enabled = False
        for coupler in self._ctx.state.couplers:
            coupler.crescendo_enabled = False
        for tremolo in self._ctx.state.tremolos.values():
            tremolo.crescendo_enabled = False
        for register in self._ctx.state.aux.values():
            register.crescendo_enabled = False
        controller = self._ctx.state.crescendo
        if controller is not None and controller.active:
            self._apply_crescendo_transition(
                -1, self.stage_for_cc(controller.value), stages=True
            )

    def _persist_crescendo_config_data(
        self, configurations: list[dict[str, Any]]
    ) -> None:
        if self._ctx.active_profile_id is None:
            raise ValueError("Create or load an instrument profile first")
        self._ctx.profile_store.save_crescendo_configs(
            self._ctx.active_profile_id,
            configurations,
            self._ctx.active_crescendo_id or "",
        )

    def add_crescendo_stage(self) -> CrescendoStage:
        if len(self._ctx.state.crescendo_stages) >= MAX_CRESCENDO_STAGES:
            raise ValueError(
                f"Crescendo supports a maximum of {MAX_CRESCENDO_STAGES} stages"
            )
        stages = self._ctx.state.crescendo_stages
        previous = stages[-1] if stages else None
        stage = CrescendoStage(
            stage_id=new_id(),
            voice_actions={
                voice_id: bool(previous and previous.voice_actions.get(voice_id))
                for voice_id in self._ctx.state.voices
            },
            coupler_actions={
                coupler.key: bool(
                    previous and previous.coupler_actions.get(coupler.key)
                )
                for coupler in self._ctx.state.couplers
            },
            tremolo_actions={
                keyboard.object_id: bool(
                    previous and previous.tremolo_actions.get(keyboard.object_id)
                )
                for keyboard in self._ctx.state.keyboards
            },
            aux_actions={
                key: bool(previous and previous.aux_actions.get(key))
                for key in self._ctx.state.aux
            },
        )
        self._ctx.state.crescendo_stages.append(stage)
        self._ctx.host.save()
        self._reapply_if_active()
        return stage

    def remove_crescendo_stage(self, stage_id: str) -> None:
        stage = next(
            (
                item
                for item in self._ctx.state.crescendo_stages
                if item.stage_id == stage_id
            ),
            None,
        )
        if stage is None:
            raise ValueError("Crescendo stage was not found")
        self._ctx.state.crescendo_stages.remove(stage)
        self._ctx.host.save()
        self._reapply_if_active()

    def set_crescendo_route(
        self,
        stage_id: str,
        route_kind: str,
        route_id: int | str | tuple[str, str, int],
        route_state: bool,
    ) -> None:
        """``route_id``: voice ID, coupler key, keyboard id for "tremolo" or
        switch key for "aux"."""
        if not isinstance(route_state, bool):
            raise ValueError("Crescendo routing state must be true or false")
        stage = next(
            (
                item
                for item in self._ctx.state.crescendo_stages
                if item.stage_id == stage_id
            ),
            None,
        )
        if stage is None:
            raise ValueError("Crescendo stage was not found")

        if route_kind == "voice":
            if not isinstance(route_id, int) or isinstance(route_id, bool):
                raise ValueError("Invalid Crescendo voice identifier")
            if route_id not in self._ctx.state.voices:
                raise ValueError(f"Voice ID {route_id} was not found")
            self._set_route_cascading(stage, "voice_actions", route_id, route_state)
        elif route_kind == "coupler":
            if (
                not isinstance(route_id, tuple)
                or len(route_id) not in (3, 4)
                or not isinstance(route_id[0], str)
                or not isinstance(route_id[1], str)
                or not isinstance(route_id[2], int)
                or isinstance(route_id[2], bool)
            ):
                raise ValueError("Invalid Crescendo coupler identifier")
            coupler = next(
                (item for item in self._ctx.state.couplers if item.key == route_id),
                None,
            )
            if coupler is None:
                raise ValueError("Coupler was not found")
            self._set_route_cascading(
                stage, "coupler_actions", coupler.key, route_state
            )
        elif route_kind == "tremolo":
            if not isinstance(route_id, str) or not any(
                keyboard.object_id == route_id
                for keyboard in self._ctx.state.keyboards
            ):
                raise ValueError("Keyboard was not found")
            self._set_route_cascading(
                stage, "tremolo_actions", route_id, route_state
            )
        elif route_kind == "aux":
            if not isinstance(route_id, str) or route_id not in self._ctx.state.aux:
                raise ValueError(f"Switch {route_id} was not found")
            self._set_route_cascading(stage, "aux_actions", route_id, route_state)
        else:
            raise ValueError(f"Unknown Crescendo route type: {route_kind}")
        self._ctx.host.save()

    def _set_route_cascading(
        self, stage: CrescendoStage, attr: str, route_id: object, state: bool
    ) -> None:
        """Set one route cell; checking it also checks every later stage's
        cell of the same row (unchecking touches only this stage)."""
        getattr(stage, attr)[route_id] = state
        if not state:
            return
        stages = self._ctx.state.crescendo_stages
        for later in stages[stages.index(stage) + 1 :]:
            getattr(later, attr)[route_id] = True

    def _sync_crescendo_routes(self) -> None:
        voice_ids = set(self._ctx.state.voices)
        coupler_keys = {item.key for item in self._ctx.state.couplers}
        keyboard_ids = [item.object_id for item in self._ctx.state.keyboards]
        for stage in self._ctx.state.crescendo_stages:
            stage.voice_actions = {
                voice_id: stage.voice_actions.get(voice_id, False)
                for voice_id in voice_ids
            }
            stage.coupler_actions = {
                key: stage.coupler_actions.get(key, False)
                for key in coupler_keys
            }
            stage.tremolo_actions = {
                keyboard_id: stage.tremolo_actions.get(keyboard_id, False)
                for keyboard_id in keyboard_ids
            }
            stage.aux_actions = {
                key: stage.aux_actions.get(key, False)
                for key in self._ctx.state.aux
            }

    def _apply_crescendo_transition(
        self, previous_value: int, value: int, *, stages: bool = False
    ) -> None:
        """Move between two CC values (or stage indices when ``stages``)."""
        if not stages:
            previous_value = (
                self.stage_for_cc(previous_value) if previous_value >= 0 else -1
            )
            value = self.stage_for_cc(value)
        if previous_value < value:
            stage_indices = range(previous_value + 1, value + 1)
        else:
            stage_indices = range(previous_value - 1, value - 1, -1)
        for stage_index in stage_indices:
            if stage_index >= len(self._ctx.state.crescendo_stages):
                continue
            stage = self._ctx.state.crescendo_stages[stage_index]
            for voice_id, action in stage.voice_actions.items():
                voice = self._ctx.state.voices.get(voice_id)
                if voice is not None and not voice.locked:
                    voice.crescendo_enabled = action
            for coupler in self._ctx.state.couplers:
                coupler.crescendo_enabled = bool(
                    stage.coupler_actions.get(coupler.key, False))
            for keyboard_id, tremolo in self._ctx.state.tremolos.items():
                tremolo.crescendo_enabled = bool(
                    stage.tremolo_actions.get(keyboard_id, False)
                )
            for key, register in self._ctx.state.aux.items():
                register.crescendo_enabled = bool(stage.aux_actions.get(key, False))
