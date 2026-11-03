"""Shared state for the MidiService components.

Every component receives the same ``MidiContext`` instance, so they all see
the same lock, driver and device/endpoint dictionaries. ``MidiService``
exposes the legacy private attributes (``_devices``, ``_infos``, ...) as
properties that read and write these fields.
"""
import threading
from dataclasses import dataclass, field

from midi import (
    MidiCommunicationDriver,
    MidiDevice,
    MidiDeviceInfo,
    MidiEndpointInfo,
)
from organizer.services.organ_service import OrganService


@dataclass(eq=False)
class MidiContext:
    organ_service: OrganService
    driver: MidiCommunicationDriver
    lock: threading.RLock = field(default_factory=threading.RLock)
    endpoint_config_lock: threading.Lock = field(default_factory=threading.Lock)
    infos: dict[str, MidiDeviceInfo] = field(default_factory=dict)
    input_endpoints: dict[str, MidiEndpointInfo] = field(default_factory=dict)
    output_endpoints: dict[str, MidiEndpointInfo] = field(default_factory=dict)
    devices: dict[str, MidiDevice] = field(default_factory=dict)
    available_ids: set[str] = field(default_factory=set)
    reported_output_failures: set[str] = field(default_factory=set)
    managed_routes: set[tuple[str, str, int]] = field(default_factory=set)
    manual_midi_through: bool = False
