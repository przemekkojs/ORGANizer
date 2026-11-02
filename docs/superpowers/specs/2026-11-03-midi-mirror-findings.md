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

## Second capture: wire channel 11 (logical 12, couplers) and CC

Command: `python -m tools.capture_mirror --note-test 11:60 --cc-test 11:7`

| Sent (on ORGANizer-Output) | Mirror (on ORGANizer-Input) | Delay |
|---|---|---|
| Note On  `9B 3C 64` | `9B 3C 64` | ~2.7 ms |
| Note Off `8B 3C 00` | `8B 3C 7F` | ~4.2 ms |
| CC 7 = 64  `BB 07 40` | `BB 07 40` | ~21 ms |
| CC 7 = 100 `BB 07 64` | `BB 07 64` | ~19 ms |

- Coupler-channel notes mirror exactly (Note Off again returns velocity 127).
- CC mirrors channel, controller number AND value exactly, so the strict
  three-way match in the confirmation contract holds for CC.
- CC mirror latency is ~20 ms, about 5-8x slower than notes. The default 1.0 s
  confirmation timeout is ample; CC bursts will have several mirrors in flight,
  which is what the last-value-wins policy handles.

## Not yet verified
Mirror behaviour when a control is changed inside Hauptwerk (external change)
and whether every mirrored value of a fast CC burst is returned or only some.
An earlier attempt with wire channels 12/13 produced no mirror because those
controls were not mapped in Hauptwerk at that time.
