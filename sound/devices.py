"""Audio output device names (Qt-free; ``sounddevice`` imported lazily).

Devices are named ``"<device name>, <host API name>"`` (the form sounddevice
itself prints): on Windows the same bare name exists under MME, DirectSound
and WASAPI, and opening by a bare name fails with "Multiple output devices
found". A saved bare name (older settings) still opens: it resolves to its
first output-capable match.
"""
from __future__ import annotations

import logging
import os
from collections.abc import Sequence
from typing import Any

from sound.settings import DRIVER_WASAPI_EXCLUSIVE, DRIVER_SHARED

logger = logging.getLogger(__name__)

DISABLE_ENV = "ORGANIZER_DISABLE_SOUND"
WASAPI_HOSTAPI = "Windows WASAPI"
_WASAPI_SUFFIX = f", {WASAPI_HOSTAPI}"


def _outputs(sd: Any) -> list[tuple[int, str, str]]:
    """``(index, bare name, qualified name)`` of every output-capable device."""
    found = sd.query_devices()
    hostapis = sd.query_hostapis()
    result: list[tuple[int, str, str]] = []
    for index, info in enumerate(found):
        try:
            name = str(info["name"])
            outputs = int(info["max_output_channels"])
        except (KeyError, TypeError, ValueError):
            continue
        if outputs <= 0:
            continue
        try:
            hostapi = str(hostapis[int(info["hostapi"])]["name"])
        except (KeyError, IndexError, TypeError, ValueError):
            hostapi = ""
        result.append((index, name, f"{name}, {hostapi}" if hostapi else name))
    return result


def list_output_devices() -> list[str]:
    """Unique ``"<name>, <host API>"`` of output devices, in PortAudio order.

    Returns ``[]`` when sound is disabled (``ORGANIZER_DISABLE_SOUND``), when
    ``sounddevice``/PortAudio is missing or when enumeration fails."""
    if os.environ.get(DISABLE_ENV):
        return []
    try:
        import sounddevice as sd

        outputs = _outputs(sd)
    except Exception:  # noqa: BLE001 - no audio stack: just no list
        # LOG: logger.warning("Could not list audio output devices", exc_info=True)
        return []
    return list(dict.fromkeys(qualified for _i, _n, qualified in outputs))


def filter_devices(names: Sequence[str], driver: str) -> list[str]:
    """Devices usable by ``driver`` (exclusive mode: WASAPI devices only)."""
    if driver == DRIVER_WASAPI_EXCLUSIVE:
        return [n for n in names if n.endswith(_WASAPI_SUFFIX)]
    return list(names)


def device_for_driver(current: str | None, names: Sequence[str],
                      driver: str) -> str | None:
    """``current`` if it is usable by ``driver``, else the first usable name."""
    if current is None:  # Default is valid under every driver
        return None
    allowed = filter_devices(names, driver)
    migrated = migrate_device_name(current, names)
    if migrated is not None and migrated in allowed:
        return migrated
    return allowed[0] if allowed else None


def wasapi_default_output(sd: Any) -> int | None:
    """Default output device index of the WASAPI host API, if there is one."""
    try:
        for api in sd.query_hostapis():
            if str(api["name"]) == WASAPI_HOSTAPI:
                index = int(api["default_output_device"])
                return index if index >= 0 else None
    except Exception:  # noqa: BLE001
        return None
    return None


def resolve_output_device(device: str | None, sd: Any,
                          driver: str = DRIVER_SHARED) -> int | str | None:
    """The PortAudio index for a saved device name, for opening a stream.

    ``None``/``""`` -> ``None`` (system default); a qualified name -> its
    index; a bare name -> its first output-capable match. Anything else (or a
    failed enumeration) is returned unchanged, so sounddevice reports it."""
    if not device:
        return None
    try:
        outputs = _outputs(sd)
    except Exception:  # noqa: BLE001 - let the open report the error
        return device
    for index, _name, qualified in outputs:
        if qualified == device:
            return index
    exclusive = driver == DRIVER_WASAPI_EXCLUSIVE
    for index, name, qualified in outputs:
        if name == device and (not exclusive or qualified.endswith(_WASAPI_SUFFIX)):
            return index
    return device


def migrate_device_name(device: str | None, listed: Sequence[str]) -> str | None:
    """Show a saved bare name as its first listed ``"<name>, <host API>"``."""
    if device is None or device in listed:
        return device
    prefix = f"{device}, "
    for name in listed:
        if name.startswith(prefix):
            return name
    return device
