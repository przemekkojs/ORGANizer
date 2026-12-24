# Stage 5: easy start — design

Status: proposed, not yet reviewed by the owner.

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
4. **Second Console window** for another monitor, showing chosen keyboards (jambs). The Console
   becomes a widget that can exist twice.
5. **Signing:** `tools/build_app.py` already signs with `ORGANIZER_SIGN_THUMBPRINT`. Only a
   certificate is missing; buying one is the owner's decision.

## Approaches

- No loopMIDI: **make the host optional (chosen)**. Own virtual ports need a signed Windows driver
  or a licensed library.
- Second window: **extract the Console into a widget (chosen)**; a screen-mirroring copy could not
  show different keyboards.

## Owner decisions

Buy a signing certificate? (Not part of the plan's tasks.)

## Estimated time

4–5 h with tests; the Console extraction is about half of it.
