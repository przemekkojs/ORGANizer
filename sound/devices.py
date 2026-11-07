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

logger = logging.getLogger(__name__)

DISABLE_ENV = "ORGANIZER_DISABLE_SOUND"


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
        logger.warning("Could not list audio output devices", exc_info=True)
        return []
    return list(dict.fromkeys(qualified for _i, _n, qualified in outputs))


def resolve_output_device(device: str | None, sd: Any) -> int | str | None:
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
    for index, name, _qualified in outputs:
        if name == device:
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
