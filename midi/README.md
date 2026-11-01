# MIDI

The `midi` package provides physical MIDI I/O, a 16-channel virtual driver,
device-based routing, octave coupling, and JSON configuration persistence.
Physical ports use `python-rtmidi`. When installed, the `organizer_midi_native`
extension provides the application's virtual endpoints. On Linux and macOS,
RtMidi virtual ports are a compatibility path when the extension is absent.
Windows does not fall back to WinMM virtual ports.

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

Port names are used to rediscover physical devices because RtMidi does not
expose a portable hardware identifier. Supply a stable `device_id` to preserve
settings when names change. If a backend lacks virtual-port support,
`start()` records an explicit `virtual_midi_error`, but physical MIDI startup
continues. Native virtual endpoint status is available from
`driver.virtual_midi_status`.
Physical devices that are unavailable at startup are logged and can be
registered/reconnected later.
If a custom mapping strategy was saved previously, provide that strategy again
when constructing the driver.

See [`native/midi/README.md`](../native/midi/README.md) for native extension
installation and platform support.
