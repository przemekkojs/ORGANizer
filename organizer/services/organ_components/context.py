"""Shared context for the OrganService components.

Components never import ``OrganService``; they receive an ``OrganContext``
wrapping the facade instance (``host``). Shared mutable state is always read
through the properties below, never cached, because ``load_profile`` and
``import_configuration`` may reassign ``OrganService.state``. Behaviour that
lives elsewhere (persistence such as ``save``/``_save_generals``, or another
component) is reached through ``host``'s delegates.

Host contract (``host`` is the ``OrganService`` facade). Besides the
attributes exposed as properties here, components rely on the host providing:

- persistence: ``save()``, ``_save_generals()``, ``_persist_active_profile()``,
  ``_save_combination_slots()``;
- private delegates to other components: ``_voice``, ``_keyboard``,
  ``_general``, ``_controller``, ``_apply_active_general``,
  ``_sync_general_routes``, ``_regenerate_couplers``,
  ``_validate_keyboard_device``, ``_validate_channel_assignment``,
  ``_validate_combinations_device``, ``_remove_unreferenced_voices``,
  ``_sync_crescendo_routes``, ``_apply_crescendo_transition``,
  ``_apply_current_crescendo_value``, ``_prune_midi_assignments``,
  ``_combination_slot_records``, ``_combination_presets_from_slots``,
  ``_read_device_infos``, ``_serialize_device_infos``;
- public delegates: ``midi_control_ids``, ``set_voice_enabled``,
  ``set_coupler``, ``set_general_active``, ``update_controller``, ``load_profile``;
- private profile bookkeeping attributes: ``_combination_configs``,
  ``_crescendo_configs``, ``_profile_storage_errors``,
  ``_startup_profile_error``, ``_migration_errors``.

A ``typing.Protocol`` was not used: the attribute set is large and partly
mutable, so a docstring documents it instead without affecting behaviour.
"""
from typing import Any

from midi.device import MidiDeviceInfo
from organizer.models import OrganState


class OrganContext:
    def __init__(self, host: Any) -> None:
        self.host = host

    @property
    def state(self) -> OrganState:
        return self.host.state

    @state.setter
    def state(self, value: OrganState) -> None:
        self.host.state = value

    @property
    def device_infos(self) -> dict[str, MidiDeviceInfo]:
        return self.host.device_infos

    @device_infos.setter
    def device_infos(self, value: dict[str, MidiDeviceInfo]) -> None:
        self.host.device_infos = value

    @property
    def active_general_id(self) -> str | None:
        return self.host.active_general_id

    @active_general_id.setter
    def active_general_id(self, value: str | None) -> None:
        self.host.active_general_id = value

    @property
    def profile_store(self) -> Any:
        return self.host.profile_store

    @property
    def active_profile_id(self) -> str | None:
        return self.host.active_profile_id

    @active_profile_id.setter
    def active_profile_id(self, value: str | None) -> None:
        self.host.active_profile_id = value

    @property
    def active_profile_name(self) -> str | None:
        return self.host.active_profile_name

    @active_profile_name.setter
    def active_profile_name(self, value: str | None) -> None:
        self.host.active_profile_name = value

    @property
    def active_combination_id(self) -> str | None:
        return self.host.active_combination_id

    @active_combination_id.setter
    def active_combination_id(self, value: str | None) -> None:
        self.host.active_combination_id = value

    @property
    def active_crescendo_id(self) -> str | None:
        return self.host.active_crescendo_id

    @active_crescendo_id.setter
    def active_crescendo_id(self, value: str | None) -> None:
        self.host.active_crescendo_id = value
