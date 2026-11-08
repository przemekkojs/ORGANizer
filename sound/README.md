# sound

Built-in sound engine. Qt-free; never imports `organizer` or `midi`. It runs in
its own process and is driven only by the messages in `protocol.py`.

## Pipes and voices

- `pipes.py`: `VirtualPipe(note, footage, sample_rate, params=None)` and one
  subclass per voice type (`PIPE_CLASSES`: flute, string, principal, mixture,
  reed). `make_sound()` returns one band-limited period (`TABLE_SIZE` float32
  samples, peak 0.9) built with a single `np.fft.irfft`; inaudible pipes
  (above 0.45 x sample rate) return an empty array.
- `frequency.py`: pitch from MIDI note and footage (8' = concert pitch).
- `voice.py`: `Voice(voice_id, name, voice_type, footage, sample_rate)` caches
  one pipe per note (`pipe(note)`); `update(...)` / `set_sample_rate(...)`
  drop the cache.

## Mixing

- `mixer.py`: `Mixer(sample_rate, max_polyphony, attack_ms, release_ms, seed)`
  with `note_on(key, pipe, gain=DEFAULT_GAIN)`, `note_off`, `release_all`,
  `process(frames)` (a reused buffer) and `set_master` / `set_max_polyphony`.
  Slots start at a random phase; beyond the polyphony limit releasing slots
  are stolen first, then the oldest sounding one (fast ramp-out, no click).
  Per-note bookkeeping (free-slot stack, age heaps for stealing, incremental
  active count) never scans all slots and is independent of the slot count,
  so the cap can be raised (`MAX_POLYPHONY` 16384) cheaply.
- `kernel.py`: the numba `render` kernel (`cache=True`), ending in a `tanh`
  safety limiter; it returns the sounding plus releasing slot count.

## Protocol and core

- `protocol.py`: frozen, picklable messages. App -> engine: `VoiceAdded`,
  `VoiceChanged`, `VoiceRemoved`, `KeyboardsChanged`, `DrawnState`,
  `NoteEvent`, `SettingsChanged`, `ReleaseAll` (release every pipe and forget
  held notes; voices, keyboards and the drawn state stay), `Shutdown`,
  `FullSync`. Engine -> app: `Stage`, `Ready`, `Failed`, `Stats`.
- `core.py`: `SoundEngineCore(mixer_factory)` with `handle(message)` and
  `process(frames)`; what sounds is held notes x drawn voices of the keyboard
  on that channel.

## Process

- `entry.py`: `run(inbox, outbox, settings, backend_factory=None)`, the light
  spawn target (the app never imports numba); it calls
  `process.run_sound_process`.
- `process.py`: opens the audio backend (`SoundDeviceBackend` or an injected
  one), reports `Stage`s then `Ready` or `Failed`, then `Stats` every
  `STATS_INTERVAL` (0.25 s). Only the audio callback thread touches the core; a new sample rate
  reopens the stream in the same process.
- `devices.py`: `list_output_devices()` returns `"<name>, <host API>"`;
  `resolve_output_device(name, sd)` maps a saved (qualified or bare) name to a
  PortAudio index.
- `settings.py`: `SoundSettings` / `SoundSettingsStore` (JSON, clamped);
  `driver` is `"shared"` or `"wasapi-exclusive"`.
- Exclusive mode: `process.py` opens a WASAPI exclusive stream
  (`devices.filter_devices` / `resolve_output_device(..., driver)`); if it
  fails the engine reports `Failed` (the app then falls back to shared).
