# Hauptwerk mirror spike — findings

Captured 2026-11-03 with `tools/capture_mirror.py` against real Hauptwerk
(button type "Stop or hold-piston: MIDI note on/off", note 60, channel 15;
Hauptwerk listens on `ORGANizer-Output`, mirrors on `ORGANizer-Input`).

| Sent (on ORGANizer-Output) | Mirror (on ORGANizer-Input) | Delay |
|---|---|---|
| Note On  `9E 3C 64` | `9E 3C 64` | ~2.5 ms |
| Note Off `8E 3C 00` | `8E 3C 7F` | ~2.7 ms |

- Channel and note are mirrored exactly; Note On/Off type is preserved.
- **Velocity is not mirrored exactly for Note Off** (sent 0, returned 127).
  The engine must match on kind/channel/note only, as the design's
  "velocity ignored when matching" rule already states. Do not match velocity.
- Loopback self-echo on the port we send to arrives within ~0.2 ms; nothing is
  read from that port in the engine design.

## Not yet verified
Only voice-style Note On/Off (channel 15) was tested. Coupler notes (ch 12),
CC mirroring and mirror-on-external-change behaviour still need a Hauptwerk
setup to check; the engine tests use fakes and assume the same behaviour.
