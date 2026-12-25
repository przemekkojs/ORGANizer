"""Whether an external organ program is used, when the user never said (Qt-free).

Decided once, at the first start, and saved: a new user's own profiles must not
turn the program back on (and bring the missing-port warning) later."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from pathlib import Path

import edition
from midi.communication_driver import (
    DEFAULT_INPUT_PORT_NAME,
    DEFAULT_OUTPUT_PORT_NAME,
)

_HOST_PORTS = {DEFAULT_INPUT_PORT_NAME, DEFAULT_OUTPUT_PORT_NAME}
_INDEX_SUFFIX = re.compile(r"\s+\d+$")


def midi_port_names() -> list[str]:
    import rtmidi

    return [*rtmidi.MidiIn().get_ports(), *rtmidi.MidiOut().get_ports()]


def _has_configuration(config_dir: Path) -> bool:
    return (config_dir / "organizer.json").is_file() or any(
        (config_dir / "profiles").glob("*.json"))


def uses_external_host(settings) -> bool:
    """Without a sound engine there is nothing else to play: the saved choice is
    ignored and kept."""
    return not edition.sound() or settings.use_external_host is not False


def resolve_external_host(
    settings,
    config_dir: Path,
    port_names: Callable[[], Iterable[str]] = midi_port_names,
) -> bool:
    """The stored choice; else on when this installation was used before or a
    loopMIDI host port exists, otherwise off. Call before anything writes to
    ``config_dir``."""
    if not edition.sound():
        return True
    if settings.use_external_host is None:
        enabled = _has_configuration(Path(config_dir))
        if not enabled:
            try:
                enabled = any(
                    _INDEX_SUFFIX.sub("", name) in _HOST_PORTS
                    for name in port_names())
            except Exception:  # noqa: BLE001 - no MIDI backend, no host
                enabled = False
        settings.save_external_host(enabled)
    return settings.use_external_host
