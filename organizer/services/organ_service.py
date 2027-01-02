import threading
import random
import logging
from pathlib import Path
from typing import Any

from midi.config import ConfigStore
from midi.device import MidiDeviceInfo
from organizer.models.harmonizer_settings import read_harmonizer
from organizer.models import (
    piston_id,
    piston_name,
    midi_control_id,
    CrescendoStage,
    CombinationPreset,
    ControllerObject,
    Coupler,
    GeneralSwellObject,
    MidiControlAssignment,
    OrganKeyboard,
    OrganState,
    RegisterGeneral,
    Voice,
)
from organizer.models.sample_ref import SampleVoiceRef
from organizer.models.voice_types import UNSET, VoiceType
from organizer.services.organ_components.registrations import RegistrationManager
from organizer.services.organ_components.context import OrganContext
from organizer.services.organ_components.locking import (
    ProfileLockedError,
    definition,
    require_unlocked,
    swell_definition,
)
from organizer.services.organ_components.controllers import ControllerManager
from organizer.services.organ_components.cancelers import CancelerManager
from organizer.services.organ_components.voices import VoiceManager
from organizer.services.organ_components.keyboards import KeyboardManager
from organizer.services.organ_components.generals import (
    GeneralManager,
    general_control_id,
)
from organizer.services.organ_components.profiles import ProfileManager
from organizer.services.organ_components.crescendo import CrescendoManager
from organizer.services.organ_components.combinations import CombinationManager
from organizer.services.organ_components.midi_assignments import MidiAssignmentManager
from organizer.services.organ_components.requests import ChangeRequestManager
from organizer.services.organ_components.tremolos import TremoloManager
from organizer.services.organ_components.section_switches import SectionSwitchManager
from organizer.services.organ_components.panic import PanicManager
from organizer.services.organ_components.sound_options import SoundOptionsManager
from organizer.models.engine_options import default_new_mode
from organizer.services.engine_mode_migration import migrate_legacy_engine_switch
from organizer.services.profile_store import ProfileStorageError, ProfileStore

logger = logging.getLogger(__name__)


class OrganService:
    def __init__(self, config_path: str | Path | None = None) -> None:
        self._organ_ctx = OrganContext(self)
        self._controllers = ControllerManager(self._organ_ctx)
        self._voices = VoiceManager(self._organ_ctx)
        self._cancelers = CancelerManager(self._organ_ctx)
        self._keyboards = KeyboardManager(self._organ_ctx)
        self._registrations = RegistrationManager(self._organ_ctx)
        self._generals = GeneralManager(self._organ_ctx)
        self._profiles = ProfileManager(self._organ_ctx)
        self._crescendo = CrescendoManager(self._organ_ctx)
        self._combinations = CombinationManager(self._organ_ctx)
        self._midi_assignments = MidiAssignmentManager(self._organ_ctx)
        self._requests = ChangeRequestManager(self._organ_ctx)
        self._tremolos = TremoloManager(self._organ_ctx)
        self._aux = SectionSwitchManager(self._organ_ctx)
        self._panic = PanicManager(self._organ_ctx)
        self._sound_options = SoundOptionsManager(self._organ_ctx)
        if config_path is None:
            config_path = Path.home() / ".organizer" / "organizer.json"
        self._store = ConfigStore(config_path)
        # Before anything is read: it rewrites the files loaded below.
        self._migration_errors: list[str] = []
        if self._store.path is not None:
            directory = self._store.path.parent
            try:
                self._migration_errors = migrate_legacy_engine_switch(
                    directory / "profiles",
                    self._store.path,
                    directory / "sound-engine.json",
                )
            except Exception as exc:  # must never block start-up
                logger.exception("Engine mode migration failed")
                self._migration_errors = [str(exc)]
        data = self._store.load()
        state = data.get("organizer", {})
        if not isinstance(state, dict):
            raise ValueError("Organizer configuration must be a JSON object")
        self.state = (OrganState.from_dict(state) if state
                      else OrganState(engine_mode=default_new_mode()))
        self.state.ensure_crescendo()
        self.active_general_id: str | None = None
        self._voice_lock = threading.RLock()
        self.device_infos = self._read_device_infos(data.get("midi_devices", []))

        self._regenerate_couplers()
        self._sync_crescendo_routes()
        profile_directory = (
            self._store.path.parent / "profiles"
            if self._store.path is not None
            else Path.home() / ".organizer" / "profiles"
        )
        self.profile_store = ProfileStore(profile_directory)
        self.active_profile_id: str | None = None
        self.active_profile_name: str | None = None
        self._profile_storage_errors: list[str] = []
        self._startup_profile_error: str | None = None
        self._combination_configs: list[dict[str, Any]] = []
        self.active_combination_id: str | None = None
        self._crescendo_configs: list[dict[str, Any]] = []
        self.active_crescendo_id: str | None = None
        try:
            last_used_profile_id = self.profile_store.read_last_used_profile()
            if last_used_profile_id is not None:
                self.load_profile(last_used_profile_id)
        except (ProfileStorageError, ValueError, OSError) as exc:
            self._startup_profile_error = str(exc)
            self._profile_storage_errors.append(self._startup_profile_error)
            # LOG: logger.warning("Could not load the last-used instrument profile: %s", exc)
        self._profile_storage_errors.extend(self.profile_store.last_errors)
        self._profile_storage_errors.extend(self._migration_errors)

    @property
    def config_path(self) -> Path | None:
        return self._store.path

    def effective_state_snapshot(
        self,
    ) -> tuple[
        dict[int, bool], dict[tuple[str, str, int], bool], dict[str, bool],
        dict[str, bool],
    ]:
        """Effective (voices, couplers, tremolos, aux) for
        ``flush_effective_changes``."""
        return (
            {
                voice_id: voice.is_enabled
                for voice_id, voice in self.state.voices.items()
            },
            {coupler.key: coupler.is_enabled for coupler in self.state.couplers},
            self._tremolos.effective_snapshot(),
            self._aux.effective_snapshot(),
        )

    def set_midi_assignment(
        self,
        control_id: str,
        assignment: MidiControlAssignment | None,
    ) -> None:
        self._midi_assignments.set_midi_assignment(control_id, assignment)
        self._invalidate_routes()

    def _invalidate_routes(self) -> None:
        invalidate = getattr(self._requests.requester, "invalidate", None)
        if invalidate is not None:
            invalidate()

    def has_midi_control(self, control_id: str) -> bool:
        return self._midi_assignments.has_midi_control(control_id)

    def set_midi_control_state(self, control_id: str, enabled: bool) -> bool:
        return self._midi_assignments.set_midi_control_state(control_id, enabled)

    def create_general(self, name: str = "General") -> RegisterGeneral:
        return self._generals.create_general(name)

    def rename_general(self, general_id: str, name: str) -> None:
        return self._generals.rename_general(general_id, name)

    def set_general_voice_state(
        self, general_id: str, voice_id: int, enabled: bool
    ) -> None:
        return self._generals.set_general_voice_state(general_id, voice_id, enabled)

    def set_general_coupler_state(
        self,
        general_id: str,
        key: tuple[str, str, int],
        enabled: bool,
    ) -> None:
        return self._generals.set_general_coupler_state(general_id, key, enabled)

    def set_general_tremolo_state(
        self, general_id: str, keyboard_id: str, enabled: bool
    ) -> None:
        return self._generals.set_general_tremolo_state(
            general_id, keyboard_id, enabled
        )

    def set_general_aux_state(
        self, general_id: str, key: str, enabled: bool
    ) -> None:
        return self._generals.set_general_aux_state(general_id, key, enabled)

    def trigger_general(self, general_id: str) -> str | None:
        return self._generals.trigger_general(general_id)

    def set_general_active(self, general_id: str, enabled: bool) -> bool:
        return self._generals.set_general_active(general_id, enabled)

    def set_piston(self, name: str, on: bool, confirmed: bool = False) -> bool:
        return self._generals.set_general_active(
            piston_id(name), on, confirmed=confirmed)

    def trigger_piston(self, name: str) -> None:
        self._generals.trigger_general(piston_id(name))

    @property
    def active_piston(self) -> str | None:
        return piston_name(self.active_general_id)

    def set_registration_voice(
        self, keyboard_id: str, number: int, voice_id: int, on: bool
    ) -> None:
        self._registrations.set_voice(keyboard_id, number, voice_id, on)

    def press_registration(self, keyboard_id: str, index: int) -> None:
        """A keyboard's 0..5 and X buttons (6 = X)."""
        self._registrations.press(keyboard_id, index)

    def release_registrations(self) -> None:
        self._registrations.release_all()

    def release_general(self) -> None:
        """Release the active General or piston without awaiting a device."""
        self._generals.release_general()

    def release_piston(self) -> None:
        self._generals.release_piston()

    def delete_general(self, general_id: str) -> None:
        return self._generals.delete_general(general_id)

    @definition
    def add_keyboard(
        self,
        name: str,
        keyboard_type: str,
        device_id: str,
        channel: int | None = None,
    ) -> OrganKeyboard:
        return self._keyboards.add_keyboard(name, keyboard_type, device_id, channel)

    def set_engine_mode(self, mode: str) -> None:
        return self._sound_options.set_engine_mode(mode)

    def set_tuning(self, a4: float, temperament: str) -> None:
        return self._sound_options.set_tuning(a4, temperament)

    @definition
    def set_reverb(self, reverb_id: str, dry: int, room: int,
                   width: int | None = None) -> None:
        return self._sound_options.set_reverb(reverb_id, dry, room, width)

    @definition
    def set_floating_enabled(self, enabled: bool) -> None:
        return self._sound_options.set_floating_enabled(enabled)

    def console_keyboard_order(self) -> list[str]:
        return self._keyboards.console_keyboard_order()

    def move_console_keyboard(self, object_id: str, delta: int) -> None:
        return self._keyboards.move_console_keyboard(object_id, delta)

    @definition
    def remove_keyboard(self, object_id: str) -> None:
        return self._keyboards.remove_keyboard(object_id)

    @definition
    def set_swell_shape(self, object_id: str, *, depth_db: float | None = None,
                        shape: str | None = None) -> None:
        return self._controllers.set_swell_shape(object_id, depth_db=depth_db, shape=shape)

    @definition
    def set_keyboard_swell(self, object_id: str, swell_id: str | None) -> None:
        return self._keyboards.set_keyboard_swell(object_id, swell_id)

    @definition
    def rename_keyboard(self, object_id: str, name: str) -> None:
        return self._keyboards.rename_keyboard(object_id, name)

    @definition
    def set_keyboard_position(self, object_id: str, axis: str, value: str) -> None:
        return self._keyboards.set_keyboard_position(object_id, axis, value)

    @definition
    def set_keyboard_options(self, object_id: str, **changes) -> None:
        """Compass, short octave, no C# and inverted keys of a keyboard."""
        return self._keyboards.set_keyboard_options(object_id, **changes)

    @definition
    def set_keyboard_split(self, object_id: str, *, enabled: bool | None = None,
                           key: int | None = None) -> None:
        return self._keyboards.set_keyboard_split(
            object_id, enabled=enabled, key=key)

    @definition
    def set_voice_range(self, keyboard_id: str, voice_id: int, value: str) -> None:
        """``"all"``, ``"bass"`` or ``"discant"`` on a split keyboard."""
        return self._keyboards.set_voice_range(keyboard_id, voice_id, value)

    @definition
    def set_manual_rank(self, keyboard_id: str, rank: int) -> None:
        return self._keyboards.set_manual_rank(keyboard_id, rank)

    def assign_keyboard(
        self, object_id: str, device_id: str, channel: int
    ) -> None:
        return self._keyboards.assign_keyboard(object_id, device_id, channel)

    def clear_keyboard_channel(self, object_id: str, taken: int) -> None:
        self._keyboards.clear_keyboard_channel(object_id, taken)

    def set_keyboard_inputs(self, object_id: str, inputs: list) -> None:
        """Where the keyboard is played from (``KeyboardInput``s)."""
        self._keyboards.set_keyboard_inputs(object_id, inputs)

    def suggested_channel(
        self, device_id: str, excluding_keyboard_id: str | None = None
    ) -> int:
        return self._keyboards.suggested_channel(device_id, excluding_keyboard_id)

    def set_coupler(
        self, source_id: str, destination_id: str, octave_shift: int, enabled: bool,
        mode: str = "all",
    ) -> None:
        return self._keyboards.set_coupler(
            source_id, destination_id, octave_shift, enabled, mode)

    def set_coupler_by_midi_note(self, note: int, enabled: bool) -> Coupler:
        return self._keyboards.set_coupler_by_midi_note(note, enabled)

    def set_combination_states(
        self,
        voice_states: dict[int, bool],
        coupler_states: dict[tuple[str, str, int], bool],
        tremolo_states: dict[str, bool] | None = None,
        aux_states: dict[str, bool] | None = None,
    ) -> None:
        return self._combinations.set_combination_states(
            voice_states, coupler_states, tremolo_states, aux_states
        )

    def save_combination(self, number: int) -> None:
        return self._combinations.save_combination(number)

    @property
    def profile_storage_errors(self) -> tuple[str, ...]:
        return tuple(self._profile_storage_errors)

    @property
    def crescendo_configurations(self) -> tuple[dict[str, str], ...]:
        return tuple(
            {"config_id": item["config_id"], "name": item["name"]}
            for item in self._crescendo_configs
        )

    @property
    def combination_configurations(self) -> tuple[dict[str, str], ...]:
        return tuple(
            {"config_id": item["config_id"], "name": item["name"]}
            for item in self._combination_configs
        )

    def list_profiles(self) -> list[dict[str, str]]:
        return self._profiles.list_profiles()

    def active_profile_created(self) -> str | None:
        return self._profiles.active_profile_created()

    def create_combination_config(self, name: str) -> str:
        return self._combinations.create_combination_config(name)

    def save_combination_config(self) -> None:
        return self._combinations.save_combination_config()

    def load_combination_config(self, config_id: str) -> None:
        return self._combinations.load_combination_config(config_id)

    def rename_combination_config(self, config_id: str, name: str) -> None:
        return self._combinations.rename_combination_config(config_id, name)

    def delete_combination_config(self, config_id: str) -> None:
        return self._combinations.delete_combination_config(config_id)

    def _active_combination_config(self) -> dict[str, Any]:
        return self._combinations._active_combination_config()

    def _validate_combination_config_name(
        self, name: str, *, excluding_id: str | None = None
    ) -> None:
        return self._combinations._validate_combination_config_name(name, excluding_id=excluding_id)

    def create_profile(self, name: str) -> str:
        return self._profiles.create_profile(name)

    def create_empty_profile(self, name: str) -> str:
        return self._profiles.create_empty_profile(name)

    def create_profile_from_plan(self, name: str, plan) -> str:
        """A profile from a plan (import or ready instrument); rolled back as a
        whole on failure."""
        from organizer.services.organ_components.instrument_import import InstrumentImporter

        return InstrumentImporter(self).create(name, plan)

    def save_profile(self) -> None:
        return self._profiles.save_profile()

    def load_profile(self, profile_id: str) -> None:
        return self._profiles.load_profile(profile_id)

    def rename_profile(self, profile_id: str, name: str) -> None:
        return self._profiles.rename_profile(profile_id, name)

    def delete_profile(self, profile_id: str) -> None:
        return self._profiles.delete_profile(profile_id)

    def create_crescendo_config(self, name: str) -> str:
        return self._crescendo.create_crescendo_config(name)

    def save_crescendo_config(self) -> None:
        return self._crescendo.save_crescendo_config()

    def load_crescendo_config(self, config_id: str) -> None:
        return self._crescendo.load_crescendo_config(config_id)

    def rename_crescendo_config(self, config_id: str, name: str) -> None:
        return self._crescendo.rename_crescendo_config(config_id, name)

    def delete_crescendo_config(self, config_id: str) -> None:
        return self._crescendo.delete_crescendo_config(config_id)

    def _active_crescendo_config(self) -> dict[str, Any]:
        return self._crescendo._active_crescendo_config()

    def _validate_crescendo_config_name(
        self, name: str, *, excluding_id: str | None = None
    ) -> None:
        return self._crescendo._validate_crescendo_config_name(name, excluding_id=excluding_id)

    def _apply_current_crescendo_value(self) -> None:
        return self._crescendo._apply_current_crescendo_value()

    def _persist_crescendo_config_data(
        self, configurations: list[dict[str, Any]]
    ) -> None:
        return self._crescendo._persist_crescendo_config_data(configurations)

    def _persist_active_profile(self) -> None:
        return self._profiles._persist_active_profile()

    def _save_generals(self) -> None:
        self.save()
        if self.active_profile_id is not None:
            self._persist_active_profile()

    def _save_combination_slots(self) -> None:
        return self._combinations._save_combination_slots()

    def _persist_combination_config_data(
        self, configurations: list[dict[str, Any]], active_id: str
    ) -> None:
        return self._combinations._persist_combination_config_data(configurations, active_id)

    def random_registration(self, rng: random.Random | None = None) -> None:
        return self._combinations.random_registration(rng)

    def _combination_presets_from_slots(
        self, slots: list[dict[str, Any]]
    ) -> dict[int, CombinationPreset]:
        return self._combinations._combination_presets_from_slots(slots)

    def _validate_combination_presets(
        self, name: str, presets: dict[int, CombinationPreset]
    ) -> None:
        return self._combinations._validate_combination_presets(name, presets)

    def _combination_slot_records(self) -> list[dict[str, Any]]:
        return self._combinations._combination_slot_records()

    def _serialize_device_infos(self) -> list[dict[str, Any]]:
        return self._profiles._serialize_device_infos()

    def combination_states(
        self, number: int
    ) -> CombinationPreset:
        return self._combinations.combination_states(number)

    def set_selected_combination(self, number: int) -> None:
        return self._combinations.set_selected_combination(number)

    def crescendo_stage_count(self) -> int:
        return self._crescendo.stage_count()

    def crescendo_stage_for_cc(self, cc: int) -> int:
        return self._crescendo.stage_for_cc(cc)

    def crescendo_cc_for_stage(self, stage: int) -> int:
        return self._crescendo.cc_for_stage(stage)

    def add_crescendo_stage(self) -> CrescendoStage:
        return self._crescendo.add_crescendo_stage()

    def remove_crescendo_stage(self, stage_id: str) -> None:
        return self._crescendo.remove_crescendo_stage(stage_id)

    def set_crescendo_route(
        self,
        stage_id: str,
        route_kind: str,
        route_id: int | str | tuple[str, str, int],
        route_state: bool,
    ) -> None:
        return self._crescendo.set_crescendo_route(stage_id, route_kind, route_id, route_state)

    @swell_definition
    def add_controller(
        self,
        kind: str,
        name: str,
        device_id: str,
        cc: int = 11,
    ) -> ControllerObject:
        return self._controllers.add_controller(kind, name, device_id, cc)

    def add_general_swell(
        self, name: str, device_id: str, cc: int = 11
    ) -> GeneralSwellObject:
        return self._controllers.add_general_swell(name, device_id, cc)

    @swell_definition
    def remove_controller(self, kind: str, object_id: str) -> None:
        return self._controllers.remove_controller(kind, object_id)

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
    ) -> None:
        if kind == "Swell" and name is not None:  # renaming
            require_unlocked(self)
        result = self._controllers.update_controller(kind, object_id, name=name, device_id=device_id, cc=cc, value=value, active=active, inverted=inverted, host_confirms=host_confirms, cc_min=cc_min, cc_max=cc_max)
        if device_id is not None or cc is not None or host_confirms is not None:
            self._invalidate_routes()
        return result

    def assign_general_swell(
        self, object_id: str, swell_id: str, assigned: bool
    ) -> None:
        return self._controllers.assign_general_swell(object_id, swell_id, assigned)

    @definition
    def add_voice(
        self,
        keyboard_id: str,
        name: str,
        voice_type: VoiceType = VoiceType.PRINCIPAL,
        footage: str | None = None,
        anches: bool = False,
    ) -> Voice:
        return self._voices.add_voice(keyboard_id, name, voice_type, footage, anches)

    def is_voice_cancelled(self, voice_id: int) -> bool:
        voice = self.state.voices.get(voice_id)
        return voice is not None and voice.cancelled

    def set_general_coupler(self, on: bool, confirmed: bool = False) -> bool:
        return self._cancelers.set_general_coupler(on, confirmed)

    def set_sostenuto(
        self, keyboard_id: str, on: bool, confirmed: bool = False
    ) -> bool:
        return self._cancelers.set_sostenuto(keyboard_id, on, confirmed)

    def release_sostenuto(self) -> None:
        """Every Sostenuto off: notes or their routes are being reset."""
        self._cancelers.release_sostenuto()

    @property
    def general_coupler_on(self) -> bool:
        return self.state.general_coupler_on

    def is_coupler_held(self, control_id: str) -> bool:
        """Its sounding state is not its own: silenced by a C or O switch, or
        kept on by the General Coupler."""
        return any(
            (coupler.cancelled or coupler.general_coupled)
            and control_id == midi_control_id("coupler", *coupler.key)
            for coupler in self.state.couplers
        )

    def cancelled_hand_state(self, control_id: str) -> bool | None:
        """Hand-register state of a cancelled voice or coupler, else ``None``."""
        for voice_id, voice in self.state.voices.items():
            if control_id == midi_control_id("voice", voice_id):
                return voice.enabled if voice.cancelled else None
        for coupler in self.state.couplers:
            if control_id == midi_control_id("coupler", *coupler.key):
                return coupler.enabled if coupler.cancelled else None
        return None

    def canceler_state(self, kind: str, scope: str) -> bool:
        return self._cancelers.canceler_state(kind, scope)

    def set_canceler(
        self, kind: str, scope: str, engaged: bool, confirmed: bool = False
    ) -> bool:
        return self._cancelers.set_canceler(kind, scope, engaged, confirmed)

    def group_state(self, kind: str, scope: str) -> bool:
        return self._cancelers.group_state(kind, scope)

    def set_group(self, kind: str, scope: str, on: bool) -> bool:
        # Goes through the change request when the group is MIDI-assigned.
        self._cancelers.group_state(kind, scope)  # validates kind and scope
        return self._cancelers.set_canceler(kind, scope, on)

    def tremolo_enabled(self, keyboard_id: str) -> bool:
        return self._tremolos.tremolo_enabled(keyboard_id)

    def set_tremolo_enabled(self, keyboard_id: str, enabled: bool) -> bool:
        """Model-only: applies at once; listeners send assignment feedback."""
        return self._tremolos.set_tremolo_enabled(keyboard_id, enabled)

    @definition
    def set_tremolo_rate(self, keyboard_id: str, rate_hz: float | None) -> None:
        self._tremolos.set_tremolo_rate(keyboard_id, rate_hz)

    @definition
    def set_tremolo_depth(self, keyboard_id: str, depth_cents: float | None) -> None:
        self._tremolos.set_tremolo_depth(keyboard_id, depth_cents)

    def add_tremolo_listener(self, listener) -> Any:
        """``listener(control_id)`` after a tremolo change; returns a remover."""
        return self._tremolos.add_listener(listener)

    def aux_enabled(self, key: str) -> bool:
        return self._aux.enabled(key)

    def aux_effective(self, key: str) -> bool:
        return self._aux.effective(key)

    def aux_available(self, key: str) -> bool:
        """Whether the switch can be heard; else it is "(Unavailable)"."""
        return self._aux.available(key)

    def set_aux_enabled(self, key: str, enabled: bool) -> bool:
        """A Floating Division or accessory switch: model-only, like a Tremolo."""
        return self._aux.set_enabled(key, enabled)

    @definition
    def set_accessory_sample(self, name: str,
                             ref: SampleVoiceRef | str | None) -> None:
        return self._aux.set_sample(name, ref)

    def set_silent_accessories(self, voice_ids) -> None:
        """From the engine: fixed voices whose chosen sample cannot be read."""
        return self._aux.set_silent(voice_ids)

    def add_aux_listener(self, listener) -> Any:
        """``listener(key)`` after a switch changed; returns a remover."""
        return self._aux.add_listener(listener)

    def enable_voices(self, keyboard_id: str) -> None:
        return self._voices.enable_voices(keyboard_id)

    def voices_for_keyboard(self, keyboard_id: str) -> list[Voice]:
        return self._voices.voices_for_keyboard(keyboard_id)

    @definition
    def assign_voice(self, keyboard_id: str, voice_id: int) -> None:
        return self._voices.assign_voice(keyboard_id, voice_id)

    @definition
    def remove_voice(self, keyboard_id: str, voice_id: int) -> None:
        return self._voices.remove_voice(keyboard_id, voice_id)

    @definition
    def remove_voices(self, keyboard_id: str) -> None:
        return self._voices.remove_voices(keyboard_id)

    @definition
    def update_voice(
        self,
        voice_id: int,
        *,
        name: str | None = None,
        voice_type: VoiceType | None = None,
        footage: "str | None | object" = UNSET,
        anches: bool | None = None,
    ) -> None:
        return self._voices.update_voice(
            voice_id,
            name=name,
            voice_type=voice_type,
            footage=footage,
            anches=anches,
        )

    @definition
    def set_voice_synth(self, voice_id: int, params) -> None:
        return self._voices.set_voice_synth(voice_id, params)

    @definition
    def set_voice_ranks(self, voice_id: int, ranks, repeats: bool | None) -> None:
        return self._voices.set_voice_ranks(voice_id, ranks, repeats)

    @definition
    def apply_voice_fit(self, voice_id: int, correction, measured, source: str) -> None:
        return self._voices.apply_voice_fit(voice_id, correction, measured, source)

    @definition
    def remove_voice_fit(self, voice_id: int) -> None:
        return self._voices.remove_voice_fit(voice_id)

    def set_harmonizer(self, **changes) -> None:
        """Model only; the write is deferred (combo edits)."""
        settings = read_harmonizer({**self.state.harmonizer.to_dict(), **changes})
        if settings == self.state.harmonizer:
            return
        self.state.harmonizer = settings
        self.save_profile_deferred()

    @definition
    def set_voice_width(self, voice_id: int, width: int) -> None:
        return self._voices.set_voice_width(voice_id, width)

    @definition
    def auto_width(self) -> None:
        return self._voices.auto_width()

    @definition
    def set_voice_sample(self, voice_id: int, ref: SampleVoiceRef | None) -> None:
        return self._voices.set_voice_sample(voice_id, ref)

    @definition
    def set_voice_noise_role(self, voice_id: int, role: str | None) -> None:
        return self._voices.set_voice_noise_role(voice_id, role)

    @definition
    def set_voice_synthesized(self, voice_id: int, synthesized: bool) -> None:
        return self._voices.set_voice_synthesized(voice_id, synthesized)

    def set_voice_enabled(self, voice_id: int, enabled: bool) -> bool:
        return self._voices.set_voice_enabled(voice_id, enabled)

    # -- request/apply flow (confirming MIDI engine) --------------------

    def set_change_requester(self, requester: Any) -> None:
        """Attach an ``EngineAdapter``-like requester (``None`` detaches)."""
        self._requests.requester = requester

    def panic_reset_registers(self) -> None:
        """Panic: every register OFF in the model, sending nothing."""
        self._panic.reset_registers()
        self._apply_current_crescendo_value()

    def _aid_switched_off(self, control_id: str) -> None:
        """A Sostenuto or the General Coupler the app itself turned off."""
        notify = getattr(self._requests.requester, "notify_off", None)
        if notify is not None:
            notify(control_id)

    def _general_switched_off(self, general_id: str) -> None:
        """A General lost its place to another one: notify its devices."""
        notify = getattr(self._requests.requester, "notify_off", None)
        if notify is not None:
            notify(general_control_id(general_id))

    def apply_midi_change(
        self, control_id: str, value: int, external: bool = False
    ) -> None:
        self._requests.apply_midi_change(control_id, value, external)

    def midi_change_timed_out(self, control_id: str, value: int) -> None:
        self._requests.timed_out(control_id, value)

    def change_pending(self, control_id: str) -> bool:
        """A requested change of the control is not applied or timed out yet."""
        return self._requests.is_pending(control_id)

    def set_voice_enabled_silently(self, voice_id: int, enabled: bool) -> bool:
        return self._voices.set_voice_enabled_silently(voice_id, enabled)

    def set_coupler_silently(
        self, source_id: str, destination_id: str, octave_shift: int, enabled: bool
    ) -> None:
        with self._requests.silenced("couplers"):
            self._keyboards.set_coupler(source_id, destination_id, octave_shift, enabled)

    def suppress(self, group: str) -> None:
        """Make ``group`` ("voices", "couplers") silent until flushed."""
        self._requests.suppress(group)

    def flush_suppressed(self, group: str) -> list[str]:
        """Send the group's silent changes through confirmation; unsuppress."""
        return self._requests.flush_suppressed(group)

    def _request_change(
        self,
        control_id: str,
        value: int,
        previous: int | None,
        origin: str = "user",
    ) -> bool:
        return self._requests.request(control_id, value, previous, origin)

    def _apply_assigned_midi_change(
        self, control_id: str, kind: str, parts: list[Any], value: int
    ) -> None:
        if kind == "controller-value":
            self._controllers.set_value(parts[0], parts[1], value, confirmed=True)
        elif kind == "general":
            self._generals.set_general_active(parts[0], bool(value), confirmed=True)
        elif kind == "piston":
            self.set_piston(parts[0], bool(value), confirmed=True)
        elif kind == "general-coupler":
            self.set_general_coupler(bool(value), confirmed=True)
        elif kind == "sostenuto":
            self.set_sostenuto(parts[0], bool(value), confirmed=True)
        elif kind == "canceler":
            self._cancelers.set_canceler(
                parts[0], parts[1], bool(value), confirmed=True
            )
        elif kind == "controller-active":
            self._controllers.update_controller(
                parts[0], parts[1], active=bool(value), confirmed=True
            )
        # combination buttons and Random are one-shot: nothing to apply here

    def flush_effective_changes(self, previous: tuple[dict, ...]) -> list[str]:
        """Request effective voice/coupler differences the model already holds
        (Crescendo transitions, General deletion, profile load) as ``derived``
        changes: confirmed but never rolled back. ``previous`` is
        ``(voices, couplers[, tremolos])``; tremolo differences become
        assignment feedback (model-only)."""
        return self._requests.flush_effective_changes(previous)

    def _flush_effective_changes(self, previous: tuple[dict, ...]) -> list[str]:
        return self._requests.flush_effective_changes(previous)

    def set_value(self, kind: str, object_id: str, value: int) -> list[ControllerObject]:
        return self._controllers.set_value(kind, object_id, value)

    def update_from_midi(self, device_id: str, message: list[int]) -> list[ControllerObject]:
        return self._controllers.update_from_midi(device_id, message)

    def set_device_infos(self, device_infos: list[MidiDeviceInfo]) -> None:
        self.device_infos = {item.device_id: item for item in device_infos}
        self.save()
        self._invalidate_routes()

    def _prune_midi_assignments(self) -> None:
        return self._midi_assignments._prune_midi_assignments()

    _dirty = False
    _profile_dirty = False

    def save_deferred(self) -> None:
        """Mark the state changed without writing; ``flush`` (on close) or any
        later ``save`` persists it. For high-rate changes like slider values."""
        self._dirty = True

    def save_profile_deferred(self) -> None:
        """``save_deferred`` for a sound setting that also belongs in the active
        profile: ``flush`` writes it there."""
        self.save_deferred()
        self._profile_dirty = True

    def flush(self) -> None:
        if self._dirty:
            self.save()
        if self._profile_dirty and self.active_profile_id is not None:
            self._persist_active_profile()

    def autosave(self) -> None:
        """For closing the app: ``flush`` and write the whole active profile,
        since most changes write only ``organizer.json``, which the profile
        replaces at the next start."""
        self.flush()
        if self.active_profile_id is not None:
            self._persist_active_profile()

    def save(self) -> None:
        self._dirty = False
        self._prune_midi_assignments()
        self._sync_crescendo_routes()
        self._store.save(
            {
                "version": 1,
                "devices": {},
                "routes": [],
                "organizer": self.state.to_dict(),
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
                    for item in self.device_infos.values()
                ],
            }
        )

    def export_configuration(self, path: str | Path) -> None:
        return self._profiles.export_configuration(path)

    @definition
    def import_configuration(self, path: str | Path) -> None:
        return self._profiles.import_configuration(path)

    def _controller(self, kind: str, object_id: str) -> ControllerObject:
        return self._controllers._controller(kind, object_id)

    def _keyboard(self, object_id: str) -> OrganKeyboard:
        return self._keyboards._keyboard(object_id)

    def _voice(self, voice_id: int) -> Voice:
        return self._voices._voice(voice_id)

    def _general(self, general_id: str) -> RegisterGeneral:
        return self._generals._general(general_id)

    def midi_control_ids(self) -> set[str]:
        return self._midi_assignments.midi_control_ids()

    def effective_control_state(self, control_id: str) -> bool | None:
        """What a voice/coupler really does now (hand, General and Crescendo)."""
        for voice_id, voice in self.state.voices.items():
            if control_id == midi_control_id("voice", voice_id):
                return voice.is_enabled
        for coupler in self.state.couplers:
            if control_id == midi_control_id("coupler", *coupler.key):
                return coupler.is_enabled
        return None

    def midi_control_states(self) -> dict[str, bool]:
        return self._midi_assignments.midi_control_states()

    def _apply_active_general(self) -> None:
        return self._generals._apply_active_general()

    def _sync_general_routes(self) -> None:
        return self._generals._sync_general_routes()

    def _remove_unreferenced_voices(self, voice_ids: list[int]) -> None:
        return self._voices._remove_unreferenced_voices(voice_ids)

    def _validate_keyboard_device(self, device_id: str) -> None:
        return self._keyboards._validate_keyboard_device(device_id)

    def _validate_combinations_device(self, device_id: str) -> None:
        return self._combinations._validate_combinations_device(device_id)

    def _validate_channel_assignment(
        self,
        device_id: str,
        channel: int,
        excluding_keyboard_id: str | None = None,
    ) -> None:
        return self._keyboards._validate_channel_assignment(device_id, channel, excluding_keyboard_id)

    def _drop_removed_entries(self) -> None:
        self._profiles.drop_removed_entries()

    def _regenerate_couplers(self) -> None:
        return self._keyboards._regenerate_couplers()

    def _sync_crescendo_routes(self) -> None:
        return self._crescendo._sync_crescendo_routes()

    def _apply_crescendo_transition(
        self, previous_value: int, value: int
    ) -> None:
        return self._crescendo._apply_crescendo_transition(previous_value, value)

    @staticmethod
    def _read_device_infos(value: Any) -> dict[str, MidiDeviceInfo]:
        return ProfileManager._read_device_infos(value)
