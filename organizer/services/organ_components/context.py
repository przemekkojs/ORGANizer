"""Shared context for the OrganService components.

Components never import ``OrganService``; they receive an ``OrganContext``
wrapping the facade instance (``host``). Shared mutable state is always read
through the properties below, never cached, because ``load_profile`` and
``import_configuration`` may reassign ``OrganService.state``. Behaviour that
lives elsewhere (persistence such as ``save``/``_save_generals``, or another
component) is reached through ``host``'s delegates.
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

    @property
    def device_infos(self) -> dict[str, MidiDeviceInfo]:
        return self.host.device_infos

    @property
    def active_general_id(self) -> str | None:
        return self.host.active_general_id

    @active_general_id.setter
    def active_general_id(self, value: str | None) -> None:
        self.host.active_general_id = value
