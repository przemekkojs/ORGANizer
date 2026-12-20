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

## Third capture: fast CC bursts (CC 7, wire channel 11)

Command: `python -m tools.capture_mirror --cc-burst 11:7:COUNT[:GAP_MS]`
(ascending values 0..127, sent back-to-back or with a gap).

| Burst | Sent | Mirrored on Input | Last value mirrored |
|---|---|---|---|
| 128 values, no gap (send took 4 ms) | 128 | 1 (only 127) | yes, ~33 ms after start |
| 500 values, no gap (send took 17 ms) | 500 | 3 (98, 114, 127) | yes, ~19 ms after start |
| 128 values, 1 ms gap (send took 232 ms) | 128 | 114 (14 dropped), in order | yes, ~236 ms after start |

- Hauptwerk **coalesces** CC under load: an unthrottled burst yields only a few
  mirrors, 1-3 intermediate/last values. With ~1 ms spacing ~89% come back.
- In every run the **final value was mirrored**, and mirrors stayed in order.
- Per-value confirmation of a CC burst would therefore time out and roll back
  almost every time. The decision "only the last value sent needs confirmation"
  is confirmed as necessary, not just convenient. Superseded intermediate
  values may or may not be mirrored; the tracker's tombstones absorb the ones
  that are, the rest simply never arrive.
- Confirmation timeout must be counted from the *last* request of the key and
  comfortably exceed the ~20-35 ms burst-tail latency (1.0 s default is fine).

## Not yet verified
Whether the final value is *always* mirrored under heavier mixed traffic
(several controls bursting at once); Hauptwerk's changes made inside Hauptwerk
were stated by the user to produce the same messages as above.
