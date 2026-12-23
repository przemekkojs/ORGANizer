# ORGANizer

ORGANizer is a Qt Widgets desktop console for managing organ keyboards,
couplers, MIDI controllers, and section-assigned voices. It uses the repository's
`midi` package for MIDI I/O, channel assignments, routing, and message
processing.

## Run

Python 3.11 or newer is required.

```powershell
python -m pip install -r requirements-dev.txt
python tools/build_engine.py
python -m organizer.main
```

`tools/build_engine.py` builds the built-in sound engine (a Rust extension) into
this checkout and needs a [Rust toolchain](https://rustup.rs) (1.80 or newer).
Run it again after the engine sources change. Without a build the app runs, but
the engine reports an error and makes no sound.

## Build the Windows package

```powershell
python -m pip install -r requirements-dev.txt
python tools/build_engine.py
python tools/build_app.py
```

The result is the folder `dist/ORGANizer/` and `dist/ORGANizer-<version>-win64.zip`
(the version is `__version__` in `organizer/__init__.py`). The script refuses to
package a missing or outdated sound engine, and asks you to close ORGANizer if
the previous build is running.

To use the package, unpack the ZIP anywhere and run `ORGANizer.exe`; Python and
Rust are not needed. loopMIDI and Hauptwerk are installed separately. Settings,
profiles and the voice library stay in `~/.organizer`, so an update is replacing
the program folder.

To check a package (sound engine and sample-set import) without the window,
run this in PowerShell (`ORGANizer.exe` has no console, so the shell has to be
told to wait for it):

```powershell
$check = Start-Process .\dist\ORGANizer\ORGANizer.exe -Wait -PassThru -ArgumentList '--self-test', 'report.json', '"C:\path\to\small set"', '"C:\path\to\empty library"'
$check.ExitCode
```

The exit code is 0 when both work; `report.json` has the details. The sample set
folder contains `OrganDefinitions` and `OrganInstallationPackages`. The first
organ in it is imported in full into the library folder, so use a small set.

### Release

```powershell
.\tools\release.ps1 -Version 0.2.0
```

Run it on a clean `main`. It sets the version, builds the engine, runs all tests
(about 30 minutes), builds and checks the package, then commits, tags and pushes
to GitHub. It stops at the first failure. `-NoPush` rehearses everything without
a commit, tag or push. `--no-test` skips the tests and also publishes nothing;
add `--force-push` to publish an untested release anyway. Attaching the ZIP to a GitHub release stays manual.

## loopMIDI setup

ORGANizer talks to Hauptwerk through two loopMIDI ports, which replace the old
single `ORGANizer` port. Create both in loopMIDI before starting the app:

| Port | Direction | Used by |
|---|---|---|
| `ORGANizer-Output` | ORGANizer -> Hauptwerk | ORGANizer only writes to it; set it as a MIDI input in Hauptwerk |
| `ORGANizer-Input` | Hauptwerk -> ORGANizer | ORGANizer only reads it; set it as a MIDI output in Hauptwerk |

Hauptwerk must **mirror** every control message it receives: when it gets a Note
On/Off or Control Change from ORGANizer it must send exactly the same message
(same channel, note or CC number, and value) back on `ORGANizer-Input`. Changes
made inside Hauptwerk are sent on the same port and update ORGANizer. If a port
is missing the app starts anyway, reports which port is unavailable, and changes
that need Hauptwerk are refused with an error (unless the built-in sound engine
has a Simulation other than Off, see [Engine tab](#engine-tab-built-in-sound-engine)). An old configuration naming the
single `ORGANizer` port is migrated to the two new names; there is no
single-port fallback.

## Confirmation model

A change made in the app (click, combination recall, Hauptwerk or device
press) is a request: ORGANizer sends it to every endpoint that must confirm it
and changes its own state only after all of them have mirrored it back.

| Control | Confirmed by | State changes |
|---|---|---|
| Couplers | Hauptwerk, plus assigned devices whose assignment uses the coupler's channel and note | after all confirm |
| Crescendo, Swell, General Swell (value) | Hauptwerk (CC on the controller's channel), plus the controller's device when it has a MIDI OUT configured; only the last value sent is awaited | after all confirm |
| Voices | Hauptwerk, plus assigned devices using the voice's channel and note | after all confirm |
| Generals, Crescendo/Swell/General Swell Active, Combination buttons | assigned devices that have a MIDI OUT configured (plus Hauptwerk when the assignment says so) | after they confirm |
| Keyboards | none | immediately (fast path, nothing awaited) |
| Controls with no confirmers (for example a manual voice while a General is active, or an unassigned General) | none | model only, nothing sent |

The timeout is 1 second. If any confirmer does not mirror in time, the state
stays unchanged, the app shows an error, and the previous value is sent to the
endpoints that did confirm so everything ends on one state. A device that is
disconnected or has no input drops out of the wait. Hauptwerk cannot be
detected, so it never drops out: with Hauptwerk absent, its controls time out.
A combination recall is a set of independent requests, each confirmed or failed
on its own.

Which devices confirm is decided by their configuration: **a device profile
with a MIDI OUT configured always confirms** — ORGANizer sends it the change
and waits for its exact mirror, so such a device must echo what it receives
(for example an Arduino Leonardo driving the Crescendo with an OUT). A device
with **no MIDI OUT configured is never awaited and is sent nothing**, so it
cannot cause a timeout (for example a MIDI keyboard that only sends CC).
A controller CC or button press from a device with a MIDI OUT is itself a change request: the
value is sent to Hauptwerk and back to the device and applies once both mirror
it. From a device without an OUT the value applies at once and is routed to
Hauptwerk. A burst of timeouts (for example a recall with Hauptwerk absent) is
reported as one message in the status bar.

Note Off always means off and Note On always means on, for every control;
Note On with velocity 0 is not treated as Off.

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
MIDI updates. Host MIDI arriving on `ORGANizer-Input` updates the matching
controller, and changes made in the UI are sent to the virtual output and
confirmed as described above.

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
Couplers are grouped by destination keyboard, in the Console keyboard order.
Same-keyboard unison couplers start ON, also in new Generals, empty
combination slots and after Cancel, and coupler state (plus assigned
tremolos) is sent once at startup.

Voices share a global registry of up to 256 stable IDs. Each voice's enable
toggle sends Note On/Off on logical channel 14 or 15, with its note derived
from its ID. Incoming host messages on those channels update the matching
toggle. Legacy voices are migrated from their former per-keyboard records,
preserving names, enabled state, section assignments, and raw bytes as unused
migration metadata.

### Voice types, footage and cancelers

A voice has a type (Flue – Flute, Flue – String, Flue – Principal, Mixture or
Reed; default Principal) and an optional footage such as `8`, `2 2/3` or
`1/2`. It is shown as `Name Footage'` (for example `Trompete 8'`) and each
section lists its voices organ-style: footage descending (no footage last), then
type (flute, string, principal, mixture, reed), then name.

**Reeds off** and **Mixtures off** cancelers exist per keyboard and as a
General pair (Registers tab and Console). While engaged, reed (or mixture)
voices on that keyboard - or on every keyboard for the General canceler - are
silenced toward Hauptwerk (Note Off, unconfirmed) without touching their hand
registers; combination recall and Crescendo can still turn them on in the model
but nothing reaches the host. Releasing a canceler sounds the voices that are
still on. Each canceler is MIDI-assignable (right-click); its route never
includes the host. A voice that Hauptwerk turns on while cancelled is silenced
again. In the Console, cancelled reeds/mixtures light their grey indicator.

A voice can be marked **Anches** in the voice dialog; all other voices are
Fonds. The **R**, **M**, **A** and **F** square switches (General and per
keyboard, in the Console and Registers) are not saved and start ON: ON means
the group sounds, OFF silences it toward Hauptwerk like a canceler (without
changing hand registers). R/M take priority over A/F, and A/F have no MIDI
assignment. Registers lists voices in "Fonds" and "Anches" sections.

Each keyboard has a **Tremolo** switch in its Registers "Accessoires" section.
It has no protocol note: assign it (right-click) to a channel and note. Clicking
it only changes the model and sends unconfirmed feedback to the host and
assigned devices; a Note On/Off from the host or an assigned device toggles it.
Tremolo is also a row in Crescendo stages, Generals and combinations, and is
never shown as "(Unavailable)".

## Window layout, level meter and concert mode

Tabs, in order: **Instrument, Keyboards, Registers, Swells, Crescendo, Generals,
Combinations, Engine, Console, About**. There is no Master Controls strip: the
green **Rescan MIDI** button sits beside the Panic buttons in the top-right
corner, and a thin centred status bar at the bottom shows the MIDI connection
and scan state (and messages for a few seconds). The RAM / CPU / POLY bars in the
menu bar are joined by a **LEVEL** bar (the loudest output sample, in dBFS; the
tooltip shows the number) and a round limiter lamp that lights while the
built-in engine's limiter works. Combo boxes show a chevron and never change
with the mouse wheel (the wheel scrolls the page); text fields and combo boxes
share the same left text margin.

The **Crescendo** is always present, with or without a MIDI device (pick the
device later, or leave "no device" and use the slider's on-screen control).
Its stage matrix has square cells, the stage headers and the register names stay
in view while the cells scroll, and adding a stage scrolls to the new column.

**Concert mode** (button on the Console tab) makes the window full screen over
the taskbar and shows only the Console: menu entries, tabs and the status bar are
hidden; Panic, Rescan MIDI and the RAM / CPU / POLY / LEVEL strip stay. **Esc**
leaves it (not while a dialog or a drop-down is open). It is not saved: the next
start is a normal window.

In the Combinations controls, **+** and **-** (and the other one-shot buttons)
act once per press, also when a MIDI device mirrors what the app sends back.

## Panic buttons

Two always-visible buttons sit in the top-right corner of the window: **Panic R** (registers) and **Panic K** (keyboards). They act at once and never wait for the host or a device to confirm.

- **Panic R** sends Note Off for every voice, coupler and assigned tremolo, plus All Notes Off / All Sound Off on the register channels, to the host and to devices with a MIDI OUT. In the app every register, coupler (including default unisons) and tremolo goes OFF and the active General and Crescendo are deactivated. Fonds/Anches and Reed/Mixture switches are left alone.
- **Panic K** sends Note Off for all 128 notes plus All Notes Off / All Sound Off on every keyboard channel (1-11 and 16), releases the built-in sound engine's pipes and forgets held notes.

At startup (after the first MIDI scan) the Fonds/Anches switch states (every keyboard and the General) are also sent to the controllers assigned to them, so lamps match the app.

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

Note On activates the control and Note Off deactivates it, using the same state as the checkbox, so it works from any tab.
Other message types are ignored. A device press is a change from outside: the
app applies it and forwards it to the other confirmers of that control (for
example Hauptwerk). Messages ORGANizer sent itself and whose echo is expected
are absorbed instead of being treated as new presses, so loops cannot
re-trigger controls. The same channel and note cannot be assigned to two
controls whose authorized devices overlap, and an assignment that collides with
a voice's or coupler's protocol note is rejected or reported and ignored.

The link works both ways. When a control changes in the app, ORGANizer sends
Note On or Note Off to the devices listed for that control on its assigned
channel and note, as part of the confirmation flow above. For voices and
couplers whose assignment uses a different channel or note than the protocol
one, the device is not a confirmer; it receives the resulting state as
unconfirmed Note On (velocity 127) or Note Off after each change. A control
assigned to "any connected device" sends nothing, because the target would be
ambiguous. Nothing is sent for state that already exists at startup or when a
profile is loaded before the first change, and a missing or unplugged output is
ignored quietly.

Generals are exclusive. Activating a General (from the UI, a device, or
Hauptwerk) switches the previously active General off and sends its Off to that
General's devices, without waiting for a confirmation, so a device that does not
echo does not cause an error for it.

Voices and couplers can also change silently: for example a manual voice change
while a General is active updates the app only and sends nothing. When the
General is left, the difference is sent through the normal confirmation flow.

Every control in the Combinations panel (Cancel, Reset, Trigger, -, +, the
+/-10/100/1000 steps, the truncation buttons, digits 0-9, T0-T9 and Set) can be
assigned. A Note On presses a one-shot button exactly like a mouse click; Note
Off does nothing. Set is a checkbox and follows Note On/Off. Pressing a
one-shot button in the app requests Note On followed by Note Off on its assigned
devices (velocity 100).

Device output always goes out through the Output Port paired with the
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

## Console tab

The **Console** tab is the performance screen: profile name, combination
controls (digit and `T` digit squares on the left, the number, with Cancel/Reset/
Trigger/Set below it, in the middle, +/- steps and truncation on the right; the
number sits at the centre of the whole panel), a steering strip
(hand or the active General), a coupler grid (no per-row cap: as many couplers
per row as fit), one voice group per keyboard side by side and read-only
Crescendo/Swell/General Swell displays. **Settings > Preferences > Register
button size** picks the tiles: *Compact* 45 x 45 px (lamps become small dots,
the full name is in the tooltip), *Medium* 3:2, at least 90 x 60 px and at most
150 px wide (wider when many Generals need indicator room; it shrinks to fit the
window), or *Large* 90 x 90 px. The label font is chosen per size so
"Lieblich gedackt 16'" and "Trompette harmonique 8'" fit; if the chosen size
cannot fit the window, the screen scrolls. A keyboard's group header is
`[<] name SLIDER [>]`: the slider is the swell assigned to that keyboard (pick
it on the Keyboards tab; a swell belongs to one keyboard and then leaves the
bottom row). Couplers are
shaded gray by octave: Super lightest, unison in between, Sub darkest. Each
button shows read-only indicators (Reed and Mixture, lit grey while that reed
or mixture is cancelled; Crescendo; one per General). **Set** works as on the
Combinations tab (they share one state): switch it on, then a digit saves the
current registration into that slot and Set switches off again. The `<` / `>` buttons reorder the keyboard groups
for display only; the order is saved in the active profile. Only the visible tab
refreshes: other tabs catch up when you leave the Console.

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
Checking a stage cell also applies it to all later stages; unchecking only
changes that stage. A new stage starts as a copy of the previous one.

## Engine tab (built-in sound engine)

ORGANizer has a small built-in synthesizer that plays the drawn voices while
you play the keyboards. It runs **alongside** Hauptwerk, not instead of it:
every keyboard note (after channel couplers) still goes to Hauptwerk on
`ORGANizer-Output`, and the same note also sounds every drawn voice of that
keyboard here. Each voice sounds at its footage pitch (8' = concert pitch,
4' an octave up, 2 2/3' a twelfth up) with a simple timbre from its voice type
(flute, string, principal, mixture, reed). Generals, Swells and other control
messages never sound themselves; registers drawn by a General, Crescendo or
combination sound like hand-drawn ones, and cancelled voices are silent. A keyboard's
**Swell** (the one assigned to it on the Keyboards tab) opens and closes its
sound; it stays open while the swell is inactive or has not received a value
in this session (slider, MIDI or General Swell) and its **Tremolo** switch adds a pitch, amplitude and tone wobble.

The sound is chosen per profile in **Simulation** (Synthesizer, Sampler or Off). A4 (380-480 Hz) and the temperament tune the keys.

### Where the pipes stand

Every voice stands like an organ case, on a C side (even notes, left) and a C#
side (odd notes, right), the largest pipes outermost. The **Width** slider of a
voice in Registers (-100..100, double-click: 0) pushes its pipes further apart
or, below 0, draws them to the centre. It is one value per voice, on every
keyboard that carries it.

Each card on the Keyboards tab places its keyboard: **Left-right** (Left,
Center, Right) moves it across the stereo image, **Height** (Bottom, Middle,
Top) and **Depth** (Near, Middle, Far) change its level, tone and a delay of a
few milliseconds; a far keyboard also reaches the reverb more. Everything is
centred by default and a Pedal keyboard stands at the bottom. A Pedal keyboard
is also louder, overall and in the bass. All of this applies to the Synthesizer
and the Sampler.

It also works without Hauptwerk: while the loopMIDI ports are missing and the
Simulation is not Off, registers, Generals and Crescendo change in the app at once,
and nothing is sent to or awaited from Hauptwerk (assigned devices still
confirm). If the Simulation is on but the engine failed, they still change, silently.

The engine runs in its own process. At startup a progress dialog shows its
stages (starting, loading the sound engine and opening the audio device) and
closes when it is ready; if it fails, the dialog shows the error.
The **Engine** tab has:

- **Simulation**: *Synthesizer* plays the drawn voices; *Sampler* plays
  recorded library voices (see below); *Off* stops the engine completely
  (Hauptwerk is unaffected); back to *Synthesizer* starts it again. It is saved
  in the profile.
- **Tuning (A4)** (380-480 Hz, default 440) and **Temperament**: the keys follow
  them, and both are saved in the profile with the Simulation. *Original* (from
  samples) is only selectable with Off until sample sets can be imported in the app.
- **Audio device** (Default or a listed output, shown as
  `name, host API` - for example `Speakers, Windows WASAPI` - because the same
  device appears once per Windows audio API; **Refresh** relists them),
  **Buffer size** and **Sample rate**: changing these reopens the audio stream
  inside the running engine (a short gap). A device saved by bare name in older
  settings opens as its first match. If a stream cannot open, or stops by
  itself (device unplugged), change the buffer size or device, or set the
  Simulation to Off and back, to try again.
- **Driver**: *Windows default (shared)* (the normal Windows mixer) or *WASAPI
  exclusive* (lowest latency; takes the device for itself and lists WASAPI
  devices only). If the exclusive stream fails to open (for example another app
  holds the device) the app switches to shared, reopens the stream and shows a
  warning dialog. A stream that stops later does not change the driver.
- **Max polyphony** (default 2048, up to 16384; pipes sounding at once; beyond it releasing pipes are
  stolen first, then the oldest sounding one) and **Master volume**: applied
  without a restart.
- **Reverb** (saved in the profile): *None*, or a room from the bank (the built-in
  *Small* ~1.5 s, *Medium* ~4 s and *Large* ~7 s; later also impulses imported from
  sample sets). It damps the highest and lowest frequencies like a real room.
  **Dry** is the direct sound of the pipes, **Room** the level of the reverb
  (both 0-100, defaults 100 and 35); Master volume still controls the total.
- **Status** and **Activity** (active pipes, audio underruns), and a
  **Limiter** lamp that lights while the output is loud enough to be limited.

The menu bar shows three small meters in the middle, **RAM**, **CPU** and
**POLY** (active pipes against max polyphony); they turn yellow and red as
they fill, and are hidden when the window is too
narrow. RAM and CPU update about once per second; POLY follows the
engine's stats (about four times per second). Hover a bar for its values.

Held notes are released when MIDI input is restarted (rescan, profile
devices reloaded, start/shutdown) or a device endpoint is disconnected,
reconnected or reconfigured, so no note sticks when its Note Off can no
longer arrive.

Settings are saved in `~/.organizer/sound-engine.json`. Requirements: `numpy`,
`sounddevice` and `psutil` (in `requirements.txt`), the built engine (see
[Run](#run)) and a working audio output device. Without one the engine reports an error and the rest of the app works
as before.

### Voice parameters (synth mode)

With the Simulation set to **synth**, right-click a voice's toggle in the
Registers tab and choose **Parameters...**. The dialog (one per voice, it stays
open beside the app) has sliders for **Aggression** (attack, chiff,
sharpness), **Brightness** (share of the upper harmonics), **Width** (stereo
spread, slight detune, undulation) and **Volume**; **Advanced** adds noise,
attack and release times, the bass-treble progression, **Detune** (the voice is
tuned off concert pitch, so it undulates against other voices), **Quint**,
**Nasal** and, for mixtures, the number of choruses (Auto = by footage). Changes are heard at once, also on held
notes, and are stored in the profile. **Reset to suggestion** clears them,
**Revert** restores the values the dialog opened with.

A voice also sounds as its **name** suggests: `Prinzipal`, `Montre`, `Doppelgedackt`,
`Vox Celeste`, `Krummhorn` and the other common stop names have their own settings
(`sound/synth/presets.py`), and one suffix, `solo`, `major`, `minor` or `klein`,
corrects them; `5x`, `5 fach` or `5 f` sets the ranks of a mixture. The dialog shows
the matched family. A slider you move wins over the name; the others keep following it.
Voice type and footage are never changed, and an unknown name changes nothing.
`python -m tools.dev.render_synth --type principal --notes 36,60` renders WAV
files of the current sound for listening.

## Voice library

The `voicelib` package (see `voicelib/README.md`) imports voices from installed
Hauptwerk sample sets into a voice library folder: `~/.organizer/library`, or
the folder chosen in Preferences. An import copies the sample files there; the
installed set is only read. Copying samples is your own responsibility under the
license of the sample set. The command line tool
`python -m tools.dev.sampler_import --definition NAME [--stops "Principal 8,..."]`
still works too.

### Create an instrument from a sample set

On the Profiles tab, **Create from samples** imports a Hauptwerk sample set and
builds a new Sampler profile from it; **Import library** only fills the library.

1. Pick the sample set folder. The installed Hauptwerk folder
   (`HauptwerkSampleSetsAndComponents`) is found on its own; use *Browse for a
   folder...* for another one. *ZIP archives...* imports straight from one or
   more `.zip` files (the definition and its packages may be in different
   zips): only the files the chosen microphone perspective needs are unpacked,
   into a temporary folder under `%LOCALAPPDATA%\ORGANizer\x` that is removed
   afterwards. Free disk space for that selection plus 1 GB is required.
   RAR and 7z archives are not supported: unpack them with your own tool and
   browse to the folder.
2. Choose the organ, then check the preview: voices are checked unless they look
   like noise; edit name, type, footage and Anches; pick the microphone
   perspective. The totals show disk and RAM (at the sample memory setting)
   and warn when they would not fit. A profile holds at most 256 voices on 6
   keyboards, so **Create profile** is blocked above that (**Import** is not).
   If the set was imported before, choose a new version or replace it.
3. The import shows its progress and can be stopped at any time; a stopped
   import leaves the library as it was. A report lists skipped files.
4. For a new profile, enter its name. The keyboards have **no MIDI device
   yet**, so the instrument is silent until you assign devices in the prompt
   that follows (or later on the Keyboards tab). Swells are created from the
   definition; the tremulant rate becomes the keyboard's Tremolo rate. Couplers
   are not copied (the default unison coupler works as usual). The tuning is set
   to the set's own pitch, temperament *original*; change it on the Engine tab.

**Settings > Sample library...** also has a **Reverbs** list: *Add reverb...* imports
WAV impulse files (mono or stereo) as rooms for the Engine tab's Reverb dropdown, *Remove
reverb...* deletes one (profiles that used it play without reverb). Hauptwerk's own
`.hbw` impulses cannot be read. It lists the imports, opens the folder and deletes
an import, warning first which profiles would go silent.

### Compass extension

Recorded ranks often stop short of the top key. In the import preview, the **Extend
compass** column (on by default for complete voices, off for partial ones) adds the
missing keys up to c4 (pedal: f1), made once by shifting the pipe an octave lower up,
keeping its tone colour, attack and release. The new files sit beside the originals
(`audio/generated/`) and are marked as generated. Later, **Sample library... >
Extend compass...** turns it on or off per voice (and regenerates), and **Remove
generated pipes** deletes them all. Profiles playing a changed voice reload their
samples. The recorded pipes are never changed.

### Sampler mode

With **Simulation: Sampler**, right-click a voice in Registers and choose
**Sample voice...** to pick a library voice, with its own volume (dB) and
tuning (cents). A voice without one shows *No samples*. Samples are loaded into
RAM in the background (a progress dialog with **Stop loading** appears for
longer loads; **Load samples** on the Engine tab loads again). Loading is
refused, or aborted and freed, when it would pass the RAM limit set in
Preferences (default 75 %). The Engine tab shows how many GB are loaded and
whether they are locked in RAM (an unlocked set can be paged out and stutter).
**Sample memory** stores 16 or 24 bit; changing it reloads every sample.

## Theming and dialogs

The interface is styled by a shared QSS stylesheet plus JSON themes (`organizer/themes/`: Graphite
default, Light, Midnight), applied at startup and switchable at runtime without recreating the window.
Messages, confirmations and prompts use custom frameless dialogs (no native message boxes, no system
sounds). See [docs/guides/ui-theming.md](docs/guides/ui-theming.md) for adding themes, editing the JSON files and
replacing icons.
