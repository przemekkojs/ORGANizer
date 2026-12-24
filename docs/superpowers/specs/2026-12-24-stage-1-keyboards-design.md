# Stage 1: MIDI keyboards — design

Status: proposed, not yet reviewed by the owner.

## Why

One device is one logical channel today, and the incoming channel is ignored. A console that sends
several manuals over one port on different MIDI channels cannot be used, a single keyboard cannot be
split, and a manual cannot be played from two sources.

## Design

A keyboard has one or more **inputs**: `(device, channel or Any, lowest key, highest key, transpose)`.
The first input is today's `device_id` with defaults Any, 0, 127, 0.

- A note goes to every keyboard whose input matches, so overlapping ranges layer.
- A device whose keyboards all have default inputs behaves exactly as today, shared channel included.
- Otherwise each keyboard on that device gets its own logical channel; a note matching no input is dropped.
- Couplers are keyed by the keyboard's logical channel, not by the device (two keyboards can now
  share a device).
- Non-note messages (pistons, swell CC) are not affected.
- UI: "Inputs..." on each Keyboards card. One row per input; "Learn" takes device and channel from a
  key press, then the lowest and highest key.

## Approaches

- **Routing zones in `midi/` (chosen).** One table used by the driver; host and sound engine both see
  the result.
- Split in the sound engine only: smaller, but Hauptwerk would still receive one merged manual.
- One virtual device per channel: reuses the current model but cannot express ranges.

## Non-goals

Velocity curves, aftertouch, more than 6 keyboards.

## Estimated time

1.5–2.5 h of implementation with tests, without checks on hardware.
