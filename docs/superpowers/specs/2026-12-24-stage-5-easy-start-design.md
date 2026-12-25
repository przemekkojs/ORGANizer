# Stage 5: easy start — design

Status: tasks 1-3 merged; the second console window design approved 2026-12-25.

## Why

A new user must install loopMIDI, create two ports with exact names, and build an instrument by
hand before hearing anything.

## Design

1. **External organ program is optional.** Preferences: "Use an external organ program (Hauptwerk,
   GrandOrgue)". Off: the two ports are not opened and nothing warns about them. Default: on when
   existing profiles or the ports are found, otherwise off.
2. **MIDI wizard.** Per keyboard: press the lowest key, then the highest. It takes device, channel and
   range (stage 1 inputs), then the pedal and swell pedals, and creates the profile.
3. **Ready instruments.** Three synth instruments (small: 2 manuals and pedal, medium, large) shipped
   as data and created through `create_profile_from_plan`.
4. **Second Console window** for another monitor: the other half of the console
   (see below). The Console becomes a widget that can exist twice.
5. **Signing:** `tools/build_app.py` already signs with `ORGANIZER_SIGN_THUMBPRINT`. Only a
   certificate is missing; buying one is the owner's decision.

## Second console window (approved by the owner, 2026-12-25)

It replaces the earlier idea of a window showing chosen keyboards: while the second window is
open the Console is split in two, automatically; closed, the main window shows everything again.

**Split.** Keyboards in Console order; the main window (left) takes the first half rounded down,
the second window (right) the rest. An even count: each side has the couplers whose destination is
one of its keyboards. An odd count: all couplers are on the side with fewer keyboards (the main
window).

| Keyboards | Main window | Second window |
|---|---|---|
| 1 | couplers | keyboard 1 |
| 2 | keyboard 1 + its couplers | keyboard 2 + its couplers |
| 3 | couplers + keyboard 1 | keyboards 2, 3 |
| 4 | keyboards 1, 2 + their couplers | keyboards 3, 4 + their couplers |
| 5 | couplers + keyboards 1, 2 | keyboards 3, 4, 5 |
| 6 | keyboards 1-3 + their couplers | keyboards 4-6 + their couplers |

**In both windows:** profile name, the combination setter, Generals, Crescendo, the general
R/M/A/F row, and the bottom swells and General Swells not assigned to a keyboard.
A keyboard's divisionals and assigned swell go with it. The order arrows stay (global order), so
they move a keyboard to the other side.

**Only in the main window:** transposer and recording, Panic, meters, the Concert mode button.

**Window.** Menu View > Second console window (checkable, on/off). Ordinary Windows frame.
F11 toggles full screen, Esc leaves it; concert mode does not change the second window.
Position, size, maximised and full screen are remembered; a window open at exit opens again at the
next start; a saved position on no monitor moves to the primary one. Closing the main window
closes it. Errors and dialogs appear on the main window.

## Later, not to be implemented now

The owner is also thinking about a separate screen-configuration screen for 2 or more monitors,
where one assigns what is shown where. The fixed split above is not meant to block it: a console
view is a widget given a list of keyboards, couplers and shared panels.

## Approaches

- No loopMIDI: **make the host optional (chosen)**. Own virtual ports need a signed Windows driver
  or a licensed library.
- Second window: **extract the Console into a widget (chosen)**; a screen-mirroring copy could not
  show different keyboards. Rejected for the split: chosen keyboards only; a full copy of the
  console on both monitors.

## Owner decisions

Buy a signing certificate? (Not part of the plan's tasks.)

## Estimated time

4–5 h with tests; the Console extraction is about half of it.
