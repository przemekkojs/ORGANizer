# MIDI

The `midi` package provides physical MIDI I/O, a 16-channel virtual driver,
device-based routing, octave coupling, and JSON configuration persistence.
Physical ports use `python-rtmidi`. `MidiDriver` connects one shared input/output to a loopMIDI port named
`ORGANizer`; the application uses `MidiCommunicationDriver` (below), which
replaces that single port with two. If an endpoint is unavailable,
`driver.start()` records a `virtual_midi_error` but continues to start the
physical device layer.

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
`driver.set_keyboard_couplers()` is the same with
`(output_channel, input_channel, semitones)` tuples (channels 1-16); setting
one form replaces the other.

`driver.set_input_zones()` takes `InputZone(device_id, channel, low, high,
transpose, target)` items (`midi.zones`). A note from a device with zones goes
to the target channel of every zone it matches (transposed; dropped outside
0-127) and is dropped when it matches none; devices without zones, and all
other messages, use the device's own channel. Held keys follow a change.
Unregistering a device releases the notes its held keys were sounding.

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

### Sostenuto

`driver.set_sostenuto(channels)` takes the full set of logical keyboard
channels. A group runs from the first key pressed until no key of the keyboard
is physically down; its notes keep sounding until the first key of the next
group. Held notes are kept in the hold tracker like pressed keys, so couplers,
the transposer and re-targeting apply to them. Removing a channel stops the
notes not physically held; `panic(release_holds=True)` forgets them.
`play_keyboard_message` is never sustained.

### Note tap

`remove = driver.add_virtual_note_listener(listener)` calls
`listener(logical_channel, note, on)` for **keyboard notes only**: the
virtual Note On/Off messages that `process_device_message` produces from device
input after couplers (a coupled note gives one call per target channel), and
the held-note On/Off re-targets sent when couplers change while keys are held.
Engine control traffic is never reported, even on channels 1-11/16: confirmation
requests (`request_change`), `send_unconfirmed` (e.g. a replaced General's Off),
rollbacks, feedback, and the public `send_virtual_message`. Only ordinary
channels are reported (1-11 and 16; the reserved channels 12-15 never are);
Note On with velocity 0 is `on=False`; CC and other messages are ignored. It
fires even when the virtual output port is absent, exactly once per message,
in both `MidiDriver` and `MidiCommunicationDriver`. Listeners run synchronously
on the sending thread (in the engine, the input thread), so they **must be
cheap and never block** (e.g. push to a queue). Exceptions are logged, never
raised into the driver. `remove()` is idempotent. With no listener registered,
each keyboard message costs one extra method call and an empty-tuple check
(about 0.1 us in CPython); control sends pay nothing.

## MidiCommunicationDriver

`MidiCommunicationDriver` (subclass of `MidiDriver`, no Qt) is the two-port,
queue-driven, confirmation-based engine. It opens two existing loopMIDI ports:
`ORGANizer-Input` (apps -> ORGANizer, read only) and `ORGANizer-Output`
(ORGANizer -> apps, write only, never read back, so nothing can echo into
itself). Old configs naming the single `ORGANizer` port are migrated to the two
new names.

```python
from midi import MidiCommunicationDriver

driver = MidiCommunicationDriver(
    "midi_config.json",
    input_port_name="ORGANizer-Input",   # defaults shown
    output_port_name="ORGANizer-Output",
    input_queue_size=10000,
    output_queue_size=10000,
    confirmation_timeout=1.0,            # seconds
    clock=None,                          # injectable monotonic clock (tests)
)
```

Other keyword arguments go to `MidiDriver`. The driver reports a missing port
in `virtual_midi_status` (`input_port`, `output_port`, `running`) and
`virtual_midi_error`, and continues with the port that exists.

`driver.set_host_enabled(False)` keeps both ports closed (no error is
recorded); a running driver closes or reopens them at once.

### Confirmation API

- `set_control_confirmers(resolver)`: `resolver(ControlKey) -> set[str]` returns
  the confirmer IDs of a control: `"host"` (the app on the virtual ports) or a
  registered device ID. It runs on engine threads and must be thread-safe.
- `request_change(key, value, previous)`: send `value` to every confirmer and
  await each one's exact mirror (same channel, note/CC, value). A confirmer
  that is a device without an output is skipped; one without an input is sent
  to but not awaited. The host is never dropped; if a virtual port needed for
  it is missing the request is refused with `on_error`. With nobody to await,
  `on_apply` fires at once. Calls for one key must come from a single thread.
  Device sends are queued on the output thread with the host's, so requests,
  forwards and rollbacks keep one order per key.
- An unsolicited CC or Note On/Off from a device that confirms that key (no
  matching request) is turned into `request_change(key, value, previous)`
  (`previous` is `None` for a CC, the opposite value for a note): a physical
  controller's move applies only once the host and the device mirror it, and
  if the host does not, the device is sent the previous value back.
- rtmidi callbacks (virtual port and devices) only enqueue; logging, device
  message listeners and dispatch run on the input thread.
  Notes keep every in-flight request in FIFO order; CC keeps only the last.
- `flush_controls(items)`: `request_change` for each `(key, value, previous)`.
- `send_unconfirmed(key, value, confirmers)`: send without a confirmation round
  (notifications, rollbacks, forwards). Their echoes are absorbed for one
  timeout, not reported as external changes.
- `panic(controls=(), raw=(), *, release_holds=False, include_host=True)`:
  emergency silence. Drops queued output and every pending request (no
  timeout, no rollback), then sends `controls` (`(key, value)` pairs, to the
  host and the control's confirmers) and `raw` messages (to the host and every
  device with an output), all unconfirmed; `release_holds` clears held-note
  re-targets. With `include_host=False` neither goes to the host (its ports
  are down and the app's built-in sound engine plays on its own).
- `set_callbacks(on_apply, on_timeout, on_external, on_error)`:
  `on_apply(key, value)` once all confirmers mirrored; `on_timeout(key, value)`
  when the deadline passed (the previous value is sent to the confirmers that
  did mirror, if `previous` was given); `on_external(key, value)` for a mirror
  from a confirmer with no matching request (the value is also sent to the other
  confirmers); `on_error(message)` for send failures and unavailable ports.
- `on_input_message`: hook called on the input thread for each message on the
  Input port, before external listeners; a truthy return means it was a
  confirmed control and is not forwarded as keyboard traffic. Defaults to host
  confirmation.
- `drop_confirmer(id)`: remove a device from all awaiting sets (called
  automatically when a device unregisters or loses its input).
- Counters: `input_overflow_count`, `output_overflow_count`.

### Threading rules

rtmidi callbacks only enqueue (`put_nowait`); a full input queue drops the
message and counts it. One input thread maps, logs, confirms and dispatches;
one output thread sends from a blocking queue (a full output queue blocks the
sender rather than dropping); one timer thread expires pendings. All callbacks
set with `set_callbacks` run on engine threads (normally the input thread,
never under an engine lock), so they must be quick and thread-safe; the
ORGANizer app re-emits them as Qt signals. Router mirror traffic never enters
the confirmation path.

### Codec and tracker

`midi.messages`: `ControlKey(kind, channel, number)` with `kind` `"note"` or
`"cc"` and a 1-based channel; `encode_note(channel, note, enabled)`,
`encode_cc(channel, cc, value)`, `decode(message) -> (ControlKey, value) | None`.
Note Off is always value 0 and Note On always 1 (velocity 100 on encode,
ignored on decode; Note On with velocity 0 is still "on").

`midi.confirmation.ConfirmationTracker(policy_for, clock, timeout)` is the pure,
lock-free core: `request`, `confirm`, `drop_confirmer`, `expire`,
`next_deadline`, `expect_echo`, returning `Apply`, `Timeout(rollback_to)` and
`External(forward_to)` outcomes. `PendingPolicy` (`FifoPolicy`,
`LastValueWinsPolicy`) is swappable per key.
