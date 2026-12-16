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

## Measurements

2026-12-16, Intel Core i7-9700KF (8 cores, 8 threads), Windows 10 19045,
release build of `organ_engine`, 48000 Hz, 60 s per run, silent. Load: 200
table sources of 65536 float32 (52 MB). Other programs were running and may
have loaded the machine or held a device (Hauptwerk, loopMIDI, Avast, Google
Drive; about 4 % CPU when checked).

`tests/sound/test_engine_perf.py` (`ORGANIZER_PERF=1`, offline, 2000 pipes,
512 frames, 8 threads): p50 0.856 ms, p99 1.930 ms, max 3.236 ms.

`tools/engine_dropout_check.py` could not open the default output ("USB Audio
CODEC", probably in use by another program): all three loads failed in shared
mode (`Device unavailable [PaErrorCode -9985]`) and in wasapi-exclusive mode
(`Invalid device [PaErrorCode -9996]`). The lines below are from a second "USB
audio CODEC" output chosen with `--device` (shared: MME; exclusive: WASAPI).

| driver | buffer / pipes | result |
|---|---|---|
| shared | 512 / 2000 | `underruns=0 p99_render_ms=1.262 max_render_ms=1.723 threads=8` |
| shared | 256 / 1000 | `underruns=0 p99_render_ms=0.422 max_render_ms=1.025 threads=8` |
| shared | 128 / 500 | `underruns=0 p99_render_ms=0.184 max_render_ms=0.364 threads=8` |
| wasapi-exclusive | 512 / 2000 | `underruns=0 p99_render_ms=1.041 max_render_ms=1.234 threads=8` |
| wasapi-exclusive | 256 / 1000 | `underruns=0 p99_render_ms=0.345 max_render_ms=0.416 threads=8` |
| wasapi-exclusive | 128 / 500 | `underruns=0 p99_render_ms=0.161 max_render_ms=0.323 threads=8` |

No underruns at 512 / 2000 in shared mode, so the default `max_polyphony` is
2048 (saved settings keep their value).
