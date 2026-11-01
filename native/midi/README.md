# Native MIDI backend

The `organizer_midi_native` extension owns only OS-level virtual MIDI endpoints
and MIDI message transport. Routing, device assignments, and couplers remain in
the Python MIDI engine.

## Development setup

Install CMake 3.21+, a C++20 compiler, and Python development headers. Ninja is
recommended; MSVC Build Tools 2022, GCC/Clang, and Apple Clang are suitable
compilers. Install the package in editable mode from the repository root:

```powershell
python -m pip install -e .\native\midi
```

On Linux or macOS, use `python -m pip install -e ./native/midi`.

On Linux, install the ALSA Sequencer development package (for example,
`libasound2-dev`) and `pkg-config` before building. CMake compiles only the
backend selected for the build host.

VS Code can configure this directory with CMake Tools. The repository
recommends the CMake Tools, C/C++, and Python extensions. No repository-local
virtual environment is assumed; select the project's Python environment using
the Python extension when opening the workspace.

## API

`organizer_midi_native.create_backend()` returns an object with `start()`,
`stop()`, `send(bytes)`, `receive()`, and a `status` property. `receive()`
returns `(message_bytes, timestamp)` pairs; timestamps use the units supplied
by the operating-system API. Callbacks enqueue native-owned messages and never
call Python.

The application treats this backend as optional. Failure to create endpoints
is exposed through `MidiDriver.virtual_midi_status` and does not prevent
physical device discovery or MIDI routing.

## Platform support and limitations

- **Linux:** ALSA Sequencer creates `ORGANizer Input` and `ORGANizer Output`
  application ports. An ALSA Sequencer service/device must be available.
- **macOS:** CoreMIDI creates a virtual destination for `ORGANizer Input` and a
  virtual source for `ORGANizer Output`.
- **Windows:** the extension currently reports Windows MIDI Services virtual
  endpoints unavailable and creates no ports. The `MidiVirtualDeviceManager`
  / `MidiVirtualDevice` implementation still needs the Windows MIDI Services
  App SDK and runtime integration. It must not be treated as a working native
  Windows backend. No WinMM virtual-port fallback is attempted. If the native
  extension is unavailable, physical MIDI still starts and virtual availability
  is reported as an error.

The Windows API integration should use the official [Windows MIDI
Services](https://aka.ms/midi) App SDK. External-application compatibility,
including legacy MIDI 1.0 applications, requires manual verification on
supported hosts.
