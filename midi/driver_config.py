import logging
from typing import Any

from midi.constants import MAX_MIDI_NOTE, MIDI_CHANNELS
from midi.exceptions import ConfigurationError

logger = logging.getLogger("midi.driver")


def load_configuration(driver: Any, data: dict[str, Any]) -> None:
    configured_interval = data.get("octave_interval", driver.octave_interval)
    if (
        not isinstance(configured_interval, int)
        or isinstance(configured_interval, bool)
        or not 1 <= configured_interval <= MAX_MIDI_NOTE
    ):
        raise ConfigurationError("Invalid configured octave interval")
    midi_through = data.get("midi_through", False)
    if not isinstance(midi_through, bool):
        raise ConfigurationError("Invalid MIDI-Through setting")
    configured_mapping = data.get("channel_mapping", "AssignedChannelMapping")
    if not isinstance(configured_mapping, str):
        raise ConfigurationError("Invalid channel mapping setting")
    default_mapping = type(driver.channel_mapping_strategy).__name__
    if not driver._custom_channel_mapping and configured_mapping != default_mapping:
        raise ConfigurationError(
            "The saved channel mapping requires an application-supplied strategy"
        )
    for route in data.get("routes", []):
        if (
            not isinstance(route, dict)
            or not isinstance(route.get("source"), str)
            or not isinstance(route.get("destination"), str)
            or (
                "enabled" in route
                and not isinstance(route["enabled"], bool)
            )
            or (
                "bidirectional" in route
                and not isinstance(route["bidirectional"], bool)
            )
        ):
            raise ConfigurationError("Invalid persisted MIDI route")
    driver._octave_interval = configured_interval
    devices = data.get("devices", {})
    for device_id, settings in devices.items():
        if not isinstance(device_id, str) or not isinstance(settings, dict):
            raise ConfigurationError("Invalid persisted MIDI device settings")
        settings = settings.copy()
        legacy_input = settings.get("input_port")
        legacy_output = settings.get("output_port")
        if "input_name" not in settings and isinstance(legacy_input, str):
            settings["input_name"] = legacy_input
        if "output_name" not in settings and isinstance(legacy_output, str):
            settings["output_name"] = legacy_output
        legacy_port = settings.get(
            "port_name", settings.get("port_id", settings.get("port"))
        )
        if isinstance(legacy_port, str):
            direction = settings.get("direction")
            if direction == "input" and "input_name" not in settings:
                settings["input_name"] = legacy_port
            elif direction == "output" and "output_name" not in settings:
                settings["output_name"] = legacy_port
            else:
                settings["legacy_port_name"] = legacy_port
                # LOG: logger.warning(
                # LOG:     "Legacy MIDI endpoint '%s' for '%s' has no direction; "
                # LOG:     "leaving it unassigned.",
                # LOG:     legacy_port,
                # LOG:     device_id,
                # LOG: )
        if (
            "input_name" not in settings
            and "output_name" not in settings
            and any(
                isinstance(settings.get(key), int)
                and not isinstance(settings.get(key), bool)
                for key in ("input_port", "output_port", "port")
            )
        ):
            # LOG: logger.warning(
            # LOG:     "Legacy MIDI device '%s' stores runtime port indices only; "
            # LOG:     "endpoint assignments were left unconfigured.",
            # LOG:     device_id,
            # LOG: )
            pass  # LOG: placeholder
        settings.pop("input_port", None)
        settings.pop("output_port", None)
        settings.pop("port", None)
        settings.pop("port_name", None)
        settings.pop("port_id", None)
        settings.pop("direction", None)
        if "name" in settings and not isinstance(settings["name"], str):
            raise ConfigurationError(
                f"Invalid device name for '{device_id}'"
            )
        for key in ("input_name", "output_name", "input_id", "output_id"):
            if key in settings and settings[key] is not None and not isinstance(
                settings[key], str
            ):
                raise ConfigurationError(
                    f"Invalid {key} for MIDI device '{device_id}'"
                )
        if any(
            key in settings and not isinstance(settings[key], bool)
            for key in ("couple_up", "couple_down")
        ):
            raise ConfigurationError(
                f"Invalid coupling setting for device '{device_id}'"
            )
        channel = settings.get("channel")
        if channel is not None and (
            not isinstance(channel, int) or isinstance(channel, bool) or not 1 <= channel <= MIDI_CHANNELS
        ):
            raise ConfigurationError(
                f"Invalid channel assignment for device '{device_id}'"
            )
        driver._preferences[device_id] = settings.copy()
        driver._couple_up[device_id] = bool(settings.get("couple_up", False))
        driver._couple_down[device_id] = bool(settings.get("couple_down", False))
        physical_channel = settings.get("last_physical_channel")
        if physical_channel is not None and (
            not isinstance(physical_channel, int)
            or isinstance(physical_channel, bool)
            or not 0 <= physical_channel < MIDI_CHANNELS
        ):
            raise ConfigurationError(
                f"Invalid physical channel for device '{device_id}'"
            )
        if physical_channel is not None:
            driver._last_physical_channel[device_id] = physical_channel
    driver._loaded_midi_through = midi_through
    mirror_midi = data.get("mirror_midi", True)
    if not isinstance(mirror_midi, bool):
        raise ConfigurationError("Invalid mirror MIDI setting")
    driver._loaded_mirror_midi = mirror_midi
    routes = data.get("routes", [])
    driver._loaded_routes = routes
    if hasattr(driver, "input_port_name"):
        load_virtual_port_names(driver, data)


LEGACY_VIRTUAL_PORT_NAME = "ORGANizer"


def load_virtual_port_names(driver: Any, data: dict[str, Any]) -> None:
    """Two-port engine: read the input/output port names, migrating the old
    single ``virtual_port_name`` ("ORGANizer") to the two new defaults."""
    input_name = data.get("virtual_input_port_name")
    output_name = data.get("virtual_output_port_name")
    for value in (input_name, output_name):
        if value is not None and (not isinstance(value, str) or not value):
            raise ConfigurationError("Invalid virtual MIDI port name")
    legacy = data.get("virtual_port_name")
    if input_name is None and output_name is None and legacy is not None:
        if legacy != LEGACY_VIRTUAL_PORT_NAME:
            # LOG: logger.warning(
            # LOG:     "Legacy single virtual port '%s' replaced by '%s' / '%s'",
            # LOG:     legacy,
            # LOG:     driver.input_port_name,
            # LOG:     driver.output_port_name,
            # LOG: )
            pass  # LOG: placeholder
    if input_name is not None:
        driver.input_port_name = input_name
    if output_name is not None:
        driver.output_port_name = output_name


def save_device_endpoint_assignment(
    driver: Any,
    device_id: str,
    *,
    input_name: str | None,
    output_name: str | None,
    input_id: str | None,
    output_id: str | None,
) -> None:
    for value in (input_name, output_name, input_id, output_id):
        if value is not None and not isinstance(value, str):
            raise ValueError("MIDI endpoint names and identifiers must be strings")
    with driver._lock:
        settings = driver._preferences.setdefault(device_id, {})
        settings.update(
            input_name=input_name,
            output_name=output_name,
            input_id=input_id,
            output_id=output_id,
        )
        driver._save_configuration()


def save_configuration(driver: Any) -> None:
    with driver._lock:
        if driver._config_load_failed:
            # LOG: logger.warning(
            # LOG:     "MIDI configuration was not saved because the existing file "
            # LOG:     "could not be loaded: %s",
            # LOG:     driver.configuration_error,
            # LOG: )
            return
        for device_id, device in driver._devices.items():
            settings = driver._preferences.setdefault(device_id, {})
            settings.update(
                name=device.name,
                channel=driver._channels[device_id],
                couple_up=driver._couple_up.get(device_id, False),
                couple_down=driver._couple_down.get(device_id, False),
                input_name=device.input_name,
                output_name=device.output_name,
                input_id=device.input_endpoint.stable_id,
                output_id=device.output_endpoint.stable_id,
            )
            if device_id in driver._last_physical_channel:
                settings["last_physical_channel"] = driver._last_physical_channel[
                    device_id
                ]
        data = {
            "version": 1,
            "devices": driver._preferences,
            "routes": driver.router.to_config(),
            "midi_through": driver.router.midi_through,
            "mirror_midi": driver.router.mirror_midi,
            "octave_interval": driver.octave_interval,
            "channel_mapping": getattr(
                driver.channel_mapping_strategy,
                "name",
                type(driver.channel_mapping_strategy).__name__,
            ),
        }
        if hasattr(driver, "input_port_name"):
            data["virtual_input_port_name"] = driver.input_port_name
            data["virtual_output_port_name"] = driver.output_port_name
        driver.config.save(data)


def reset_loaded_configuration(driver: Any) -> None:
    driver._preferences.clear()
    driver._couple_up.clear()
    driver._couple_down.clear()
    driver._last_physical_channel.clear()
    driver._octave_interval = driver._default_octave_interval
    driver._loaded_midi_through = False
    driver._loaded_mirror_midi = True
    driver._loaded_routes = []
