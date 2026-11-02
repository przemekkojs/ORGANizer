# MIDI

The `midi` package provides physical MIDI I/O, a 16-channel virtual driver,
device-based routing, octave coupling, and JSON configuration persistence.
Physical ports use `python-rtmidi`. The driver connects its shared MIDI input
and output to an existing loopMIDI port named `ORGANizer` for application-level
MIDI communication. Create that port in loopMIDI before starting the
application. If either endpoint is unavailable, `driver.start()` records a
`virtual_midi_error` but continues to start the physical device layer.

```python
from midi import MidiDevice, MidiDriver

driver = MidiDriver(config_path="midi_config.json")
keyboard = MidiDevice("Keyboard", device_id="keyboard-usb")
organ = MidiDevice("Organ", device_id="organ-usb")

driver.register_device(keyboard, channel=1)
driver.register_device(organ, channel=2)
driver.router.add_route(keyboard, organ)
driver.set_couple_up(keyboard, True)
driver.start()
try:
    driver.set_midi_through(True)
finally:
    driver.stop()
```

`MidiDevice.get_messages()` drains that device's thread-safe input buffer.
Logical channels are exposed as 1–16 and encoded in MIDI messages as 0–15.
The default mapper assigns incoming messages to the device's logical channel;
messages sent back to a device use its last observed physical channel, or its
assigned channel when it has not received a channel message. Applications can
provide a `ChannelMappingStrategy` to customize this translation.
If `config_path` is omitted, the driver uses `midi_config.json` in the current
working directory; pass `None` to disable persistence.
Use `driver.set_octave_interval()` to change and persist the coupling interval,
and `driver.router.enable_route()` / `disable_route()` to persist route changes.
Organ-level couplers use `driver.set_channel_couplers()` with
`(output_device_id, input_device_id, octave_shift)` tuples. They emit virtual
MIDI messages on the output device's assigned logical channel; unlike
`MidiRouter` routes, they do not forward messages to physical device outputs.
For example, `("manual-a", "manual-b", 0)` emits B input on both B and A
channels, and does not route A input to B.

Port names are used to rediscover physical devices because RtMidi does not
expose a portable hardware identifier. Supply a stable `device_id` to preserve
settings when names change. If the loopMIDI port is unavailable, `start()`
records an explicit `virtual_midi_error`, but physical MIDI startup continues.
Virtual endpoint status is available from `driver.virtual_midi_status`.
Physical devices that are unavailable at startup are logged and can be
registered/reconnected later.
If a custom mapping strategy was saved previously, provide that strategy again
when constructing the driver.

Physical MIDI input and output endpoints are enumerated and connected
independently. Configure `input_name` and `output_name` separately (either may
be omitted with its corresponding `*_enabled=False`); their runtime port
indices are resolved from their own RtMidi port lists. `MidiDevice.input_connected`
and `MidiDevice.output_connected` report direction-specific availability.
`MidiDevice.connected` remains as a backward-compatible aggregate that is true
when at least one endpoint is open. Persist endpoint names and stable IDs, not
runtime port indices. ORGANizer users can change assignments from **MIDI >
Manage MIDI Device Endpoints**.
