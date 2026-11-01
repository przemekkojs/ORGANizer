# ORGANizer

ORGANizer is a Qt Widgets desktop console for managing organ keyboards,
couplers, MIDI controllers, and per-keyboard voices. It uses the repository's
`midi` package for MIDI I/O, channel assignments, routing, and message
processing.

## Run

Python 3.11 or newer is required.

```powershell
python -m pip install -r requirements.txt
python -m organizer.main
```

The application stores organ objects and discovered MIDI endpoint information
in `%USERPROFILE%\.organizer\organizer.json` on Windows, or in
`~/.organizer/organizer.json` on other platforms. MIDI backend settings are
stored alongside it in `midi-backend.json`. Use **File > Export configuration**
or **File > Import configuration** to move an organ setup.

The MIDI driver and device discovery run outside the UI thread. The automatic
keyboard scan listens on each currently enumerated physical input and selects
the endpoint whose callback received the first message. RtMidi does not expose
a portable hardware serial identifier; endpoint IDs are derived from port
names and duplicate-name occurrence, so identical devices may need manual
selection after their enumeration order changes. Controller scans wait for the
first Control Change from any physical input; combination scans wait for a
NoteOn or NoteOff. These scans update both the selected device and the detected
CC or note number.

Controller values can be inverted or disabled for output while still receiving
MIDI updates. Host MIDI arriving through the ORGANizer virtual input updates
the matching controller, and changes made in the UI are sent to both the
assigned device and the virtual output.

Organ couplers route MIDI events to the virtual port on the receiving
keyboard's logical channel. An A/B coupler is directional: playing B sends
events on B and A, while playing A does not trigger B. Octave couplers keep the
played keyboard's event and add the shifted event on the coupled channel.
Same-manual A/A couplers act as keyboard switches; without A/A enabled, that
keyboard's own input does not emit its channel. Voices currently provide
persistent UI state only and do not send registration messages.