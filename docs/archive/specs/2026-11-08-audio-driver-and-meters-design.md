# Audio driver option, resource meters and higher polyphony - design

Date: 2026-11-08. Status: draft for approval. Builds on
`2026-11-07-sound-engine-design.md` (the sound engine, already on
`feature/sound-engine`).

## Intent

Three follow-ups to the sound engine, from the owner's first listening round:

1. **Much lower latency.** The only goal behind "ASIO" is lower latency, not
   ASIO itself. Start with WASAPI exclusive, which needs no custom PortAudio
   build; ASIO stays possible later because drivers are not mutually exclusive.
2. **Resource meters** visible on every tab: RAM, CPU and polyphony load, so
   the owner can see how close the machine and the engine are to their limits.
3. **Higher polyphony.** The cap of 1024 is too low; the setting may go up to
   16384.

## Goals

- An audio **Driver** dropdown in the Engine tab. Two entries for now:
  *Windows default (shared)* (today's behaviour) and *WASAPI exclusive*.
  Adding ASIO later is one more entry plus the PortAudio build, not a redesign.
- Three equal-size horizontal bars (RAM, CPU, POLY) centred in the menu bar,
  shown on all tabs.
- The Max polyphony setting accepts up to 16384.

## Non-goals

- Building PortAudio with ASIO, or any ASIO support now. The design only keeps
  the door open.
- Writing an ASIO driver. Automatic latency measurement or reporting.
- Per-process or per-core CPU breakdown. History graphs. Changing the sound
  model or mixer algorithm.

## Anti-goals (failure even if it "works")

- Choosing exclusive mode must never crash the app or leave it without a way
  back; a device that cannot be opened exclusively is an error message, not a
  hang. A failed exclusive open falls back to shared mode with a warning
  dialog (see "Failure fallback").
- The meters must not slow the UI or the MIDI path (no blocking system calls
  on the UI thread's hot path; sampling is cheap and periodic).
- The meters must not overlap or push the menus in a narrow window.

## Decisions made by the owner

- Start with WASAPI; ASIO later, when needed.
- A **dropdown** (not a checkbox) chooses the driver. Layout approved in a
  mockup: a "Driver" row above "Device" in the Engine tab. The Device list
  shows only devices that work with the chosen driver.
- If exclusive mode cannot open (for example another app holds the device),
  the app keeps running and falls back to shared mode with a warning dialog.
- Meters: three horizontal bars, **same width and height**, **centred in the
  menu bar** (the "A" layout in the mockup). Fall back to a strip under the
  menu bar was the owner's alternative only if the menu bar did not work;
  it works in the mockup, so the menu bar is the plan.
- RAM bar: system RAM usage, read from the system; if it cannot be read, use
  a 32 GB placeholder total. CPU bar: usage as a share of all cores, with the
  core count read from the system; if it cannot be read, use 8 cores. POLY
  bar: `active_pipes / max_polyphony`.
- Bars are green, turn amber, then red as they fill.
- Narrow window: the bars shrink, and below some width they hide rather than
  overlap the menus.
- Polyphony cap: 16384.

## Design

### Driver option

- New persisted setting `driver` in `SoundSettings` (`sound-engine.json`),
  default the current behaviour. Unknown or missing values load as the default
  (same clamp-and-validate rule as the other settings).
- The Device list is filtered by the host API that belongs to the driver
  (the existing `"<name>, <host API>"` names already carry it). "Windows
  default (shared)" keeps listing today's devices.
- Exclusive mode is requested through `sounddevice`'s WASAPI settings when the
  stream opens (`SoundDeviceBackend.open`). A failure to open raises a clear
  error that reaches the app as the existing `Failed` message and shows in the
  Engine status line and startup dialog.
- Changing the driver is a restart-class change like device and buffer: it is
  debounced and restarts the engine process. If the saved device does not
  belong to the new driver, the builder picks the first device of that driver
  (my call) and shows it.
- Exclusive mode usually needs a sample rate the device supports natively; an
  unsupported rate is reported as the open error, not silently changed (my
  call).

### Polyphony 16384

- `SoundSettings` clamp raised from 1024 to 16384, and the spin box range
  follows. The default stays 256 (my call).
- The mixer allocates `2 * max_polyphony` slots; at 16384 that is small
  arrays. The builder checks that the render loop's cost does not scale with
  allocated capacity instead of active pipes, and that raising the limit while
  playing stays safe on the audio thread.

### Meters

- A Qt widget placed in the menu bar's centre (the corner area already holds
  the window buttons on the right). It is part of the main window, not of a
  tab, so every tab shows it.
- Sampling: RAM and CPU on a UI timer of about one second, reading the system
  with `psutil` (new dependency in `requirements.txt`). Sampling happens in
  the UI process and is cheap; CPU is the machine total divided by the core
  count, as a fraction of 1.
- POLY: the engine already sends `Stats(active_pipes, underruns)`, once per
  second. For a readable bar the builder raises the rate to about 4 per
  second (my call) and `SoundService` exposes the latest values. With the
  engine off or stopped the bar shows empty. The polyphony limit comes from
  the saved settings.
- Each bar has a short label and a tooltip with exact values ("RAM 14.2 /
  32 GB", "CPU 20%", "Polyphony 717 / 16384"). Colours come from the theme
  roles, never hard-coded (codebase rule): green below about 60 %, amber up
  to about 85 %, red above (my call; thresholds are constants).
- Narrow window: the widget computes the width left between the menus and the
  window buttons and scales the bars down to a minimum; below it the widget
  hides.

## Constraints from the codebase

- `sound/` stays Qt-free and never imports `organizer`/`midi`; `psutil` is used
  only on the app side.
- Settings changes go through the existing debounce/restart rules; the
  startup dialog and `Failed` path are reused.
- Tests: sound tests stay in `tests/sound/`. No test may need real audio
  hardware; the backend is faked as before.

## Left to the builder

- How the driver maps to PortAudio host API names and settings; how to list
  only matching devices; whether exclusive mode needs extra fallback handling.
- Widget structure for the bars and how it sits in the menu-bar corner layout
  (`ui/window_chrome.py`).
- Exact thresholds, sizes, label text and sampling intervals within the above.

## Failure fallback (decided by the owner)

If WASAPI exclusive fails to open (unsupported sample rate, device held by
another app, anything else), the app **switches the driver setting back to
Windows default (shared)**, saves it, restarts the engine in shared mode, and
shows a **warning dialog** (frameless `BaseDialog` family, per the codebase
rule) saying exclusive mode failed, why, and that shared mode is now in use.
The Engine tab shows the shared driver afterwards. If shared mode also fails,
the normal error state applies (status line plus startup dialog), with the
Engine tab settings still editable. The fallback happens once per failure and
must not loop. (Builder: the device stays the same if it exists under shared
mode, otherwise the first available device, as in the driver-change rule.)

## Clarifications from the builder check

- Device lists: *Windows default (shared)* lists the devices of every host API
  as today (the lists overlap with exclusive mode's WASAPI devices; that is
  fine). *WASAPI exclusive* lists only WASAPI devices. (my call)
- Changing max polyphony needs no mixer rebuild: `Mixer.set_max_polyphony`
  already grows the slot arrays in place, so raising or lowering the limit
  while playing does not cut sound (lowering steals the surplus). The POLY bar
  shows the live saved setting.
- The meter widget passes mouse events through, so dragging and double-click
  maximise on the menu bar still work over it. (my call)
- Sampling of RAM and CPU pauses while the window is minimised. (my call)

## Calls I made (not decided by the owner)

- The default driver is today's behaviour; the default polyphony stays 256.
- "Windows default (shared)" and "WASAPI exclusive" as the entry names.
- CPU means whole-machine CPU, not ORGANizer's own.
- Amber/red thresholds (about 60 % and 85 %) and the ~4 per second stats rate.
- An unsupported sample rate in exclusive mode is an error, not auto-adjusted.
- When the driver changes, the device falls back to the first device of that
  driver if the old one does not belong to it.
