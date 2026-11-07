"""Audio output device names (Qt-free; ``sounddevice`` imported lazily)."""
from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)

DISABLE_ENV = "ORGANIZER_DISABLE_SOUND"


def list_output_devices() -> list[str]:
    """Unique names of devices with output channels, in PortAudio order.

    Returns ``[]`` when sound is disabled (``ORGANIZER_DISABLE_SOUND``), when
    ``sounddevice``/PortAudio is missing or when enumeration fails."""
    if os.environ.get(DISABLE_ENV):
        return []
    try:
        import sounddevice as sd

        found = sd.query_devices()
    except Exception:  # noqa: BLE001 - no audio stack: just no list
        logger.warning("Could not list audio output devices", exc_info=True)
        return []
    names: list[str] = []
    for info in found:
        try:
            name = str(info["name"])
            outputs = int(info["max_output_channels"])
        except (KeyError, TypeError, ValueError):
            continue
        if outputs > 0 and name not in names:
            names.append(name)
    return names
