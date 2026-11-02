# ORGANizer

ORGANizer is a Qt Widgets desktop console for managing organ keyboards,
couplers, MIDI controllers, and section-assigned voices. It uses the repository's
`midi` package for MIDI I/O, channel assignments, routing, and message
processing.

## Run

Python 3.11 or newer is required.

```powershell
python -m pip install -r requirements.txt
python -m organizer.main
```

The application keeps its legacy/current configuration and configured MIDI
endpoint assignments in `%USERPROFILE%\.organizer\organizer.json` on Windows,
or in `~/.organizer/organizer.json` on other platforms. MIDI backend settings
are stored alongside it in `midi-backend.json`. Named instrument profiles are
stored as separate versioned JSON files in the sibling `profiles` directory;
each profile has a file containing its named combination sets and named
Crescendo configurations, with each combination set storing all 10,000 slots
(0000–9999) in a separate file. The last-used profile is loaded at startup
when available.

Use the **Instrument** tab to create, save, load, rename, and delete profiles.
To migrate an existing configuration, save it as a new profile; the legacy
`organizer.json` file is retained. Named combination sets and Crescendo
configurations belong to the active profile. Use **File > Export
configuration** or **File > Import configuration** to move a legacy/current
organ setup.

The MIDI driver and device discovery run outside the UI thread. The automatic
keyboard scan listens on each currently enumerated input endpoint and selects
the endpoint whose callback received the first message. RtMidi does not expose
a portable hardware serial identifier; endpoint IDs use backend names and a
duplicate-name occurrence when necessary. Use **MIDI > Manage MIDI Device
Endpoints** to assign inputs and outputs independently, create logical device
profiles, or reconnect and disconnect either endpoint. Similarly named
endpoints are never paired automatically. Runtime port indices are resolved
independently and are never saved. Controller scans wait for the first Control
Change from any physical input and update both the selected device and detected
CC number.

Controller values can be inverted or disabled for output while still receiving
MIDI updates. Host MIDI arriving through the ORGANizer virtual input updates
the matching controller, and changes made in the UI are sent to both the
assigned device and the virtual output.

Organ couplers route MIDI events to the virtual port on the receiving
keyboard's logical channel. An A/B coupler is directional: playing B sends
events on B and A, while playing A does not trigger B. Octave couplers keep the
played keyboard's event and add the shifted event on the coupled channel.
Same-manual A/A couplers act as keyboard switches; without A/A enabled, that
keyboard's own input does not emit its channel.

Logical MIDI channels are one-based in ORGANizer. Channel 12 is reserved on
the virtual port for couplers, channel 13 is assigned exclusively to the
Combinations device, and channels 14 and 15 are reserved on the virtual port
for voices. Ordinary devices can use channels 1–11 and 16. Up to six keyboards
are supported. Their persistent coupler slots keep note assignments stable
when keyboards are added, removed, or renamed. Coupler notes use a block of 21
per destination slot; each source slot has unison, super, and sub notes in that
order. Incoming Note On/Off events on channel 12 update the user coupler state.

Voices share a global registry of up to 256 stable IDs. Each voice's enable
toggle sends Note On/Off on logical channel 14 or 15, with its note derived
from its ID. Incoming host messages on those channels update the matching
toggle. Legacy voices are migrated from their former per-keyboard records,
preserving names, enabled state, section assignments, and raw bytes as unused
migration metadata.

## MIDI traffic log

Every MIDI message the app receives or sends is printed to the terminal it was
started from, one line each, through the `midi.traffic` logger:

```
12:01:03.120 INFO midi.traffic RX Controller A [controller-a], port "Controller A" -> ORGANizer | Note On ch2 note 60 (C4) vel 100 | 91 3C 64
12:01:03.121 INFO midi.traffic TX ORGANizer -> Leonardo [leonardo], port "Arduino Leonardo 3" | Note On ch2 note 60 (C4) vel 100 | 91 3C 64
12:01:03.125 INFO midi.traffic ROUTE a -> b | Note On ch1 note 72 (C5) vel 100 | 90 48 64
```

`RX` is a message coming in (from a device, the virtual host port, or the
temporary listener used by Scan), `TX` a message going out, and `ROUTE` a
message forwarded between devices. A send the port refuses logs one warning
with `FAILED:` and the reason. Timing Clock and Active Sensing are logged only
at DEBUG because they arrive constantly. To silence the log, set the
`midi.traffic` logger to `WARNING` in code.

## MIDI control assignment

Right-click any voice, coupler, General, or controller **Active** checkbox
(Crescendo, Swell, General Swell) to open the assignment dialog. It shows the
control, its current channel and note (or "Unassigned"), and the authorized
input devices. **Scan** listens on every connected input, not only the device
that was used before, and reports the channel, note, and source of the first
Note On/Off it hears; **Save** confirms it and **Clear assignment** removes it.
Controls never fire while a scan is running, and closing the dialog cancels it.

Note On activates the control and Note Off (or Note On with velocity 0)
deactivates it, using the same state as the checkbox, so it works from any tab.
Other message types are ignored. Every recognized message is mirrored back to
the device that sent it through that device's MIDI output; mirrored packets
that return on the input within a short window are discarded so loops cannot
re-trigger controls. The same channel and note cannot be assigned to two
controls whose authorized devices overlap.

The link works both ways. When a control changes in the app (a mouse click,
a combination recall, or a change made by another device), ORGANizer sends
Note On (velocity 127) or Note Off to the devices listed for that control on
its assigned channel and note, skipping the device the change came from. A
control assigned to "any connected device" sends nothing, because the target
would be ambiguous. Nothing is sent for state that already exists at startup or
when a profile is loaded before the first change, and a missing or unplugged
output is ignored quietly.

Every control in the Combinations panel (Cancel, Reset, Trigger, -, +, the
+/-10/100/1000 steps, the truncation buttons, digits 0-9, T0-T9 and Set) can be
assigned. A Note On presses a one-shot button exactly like a mouse click; Note
Off and Note On with velocity 0 do nothing. Set is a checkbox and follows Note
On/Off. Pressing a one-shot button in the app sends Note On followed by Note
Off to its assigned devices.

Feedback and mirroring always go out through the Output Port paired with the
input in **MIDI > Manage MIDI Device Endpoints**: a scan that hears an input
records its device profile, and assignments stored for the bare input port are
resolved to that profile when they are used. An input that no profile pairs
with an output cannot receive feedback.

Assignments are stored under `state.midi_assignments` in the instrument
profile, keyed by stable control IDs, and are kept when a device is
disconnected. Profiles without the key load with no assignments. Assignments
are removed when their control is deleted. Crescendo stage matrix cells are
configuration and have no assignments of their own.

The Combinations panel manages named combination sets in the active profile.
Each set contains all 10,000 numbered slots (0000–9999); create, load, save,
rename, or delete sets independently. Deleting a set requires confirmation,
and every profile keeps at least one set. Each preset records the active state
of every voice and coupler by stable ID; an unsaved slot defaults to all
inactive. **Set** followed by a digit button saves the current state to that
slot in the active set.
Use **Set** followed by a digit button to save the current state to that
single-digit combination. Digit buttons select without triggering, while
`T` digit buttons select and trigger. Navigation and truncation controls
change the selected number without triggering; **Trigger** recalls it,
**Reset** deactivates all voices and couplers without changing the selection,
and **Cancel** resets and then recalls combination 0000. The selected and
active combination numbers are shown separately. Recalling a combination
overrides Crescendo's current voice and coupler contributions so its stored
on/off state is applied exactly.

Crescendo stages are numbered from 0 to 127 and apply their configured voice
and coupler actions as the Crescendo value crosses each stage, in either
direction, while the Crescendo controller is active. Each stage checkbox
activates its route when checked and deactivates it when unchecked. Voice
controls show separate user and Crescendo states; either source can keep a
voice active, and Note On/Off events are sent only when its combined state
changes. Coupler controls likewise show separate user and Crescendo states;
either source can keep a coupler active. Stage routes are saved with named
Crescendo configurations in the active profile and stay associated with stable
voice and coupler identifiers. Use the Crescendo configuration controls to
create, save, load, rename, or delete independent configurations.