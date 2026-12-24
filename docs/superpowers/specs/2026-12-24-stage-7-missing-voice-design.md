# Stage 7: a missing stop from the synthesizer — design

Status: proposed, not yet reviewed by the owner. Experimental: success is judged by ear.

## Why

A small sample set lacks stops. No competitor synthesizes one that matches the set.

## Starting point

`feat/synth-fit` (not yet merged, design `2026-12-23-synth-fit-design.md` there) already fits a synth
voice to a library voice: a per-harmonic correction plus volume, noise and attack. **It must be merged
first.** This stage reuses it and adds no analysis of its own.

## Design

- In sampler mode a voice can be **"Synthesized"** instead of sampled; it uses the synth voice.
- **"Match to sample set..."** in its menu: pick 1–3 sampled voices of the set as references and a
  strength (0–100 %, default 100).
- Each reference is fitted **as its own type and footage**, so its correction says how this set differs
  from the synthesizer. The corrections are averaged, scaled by the strength and applied to the new
  voice, which keeps its own type. Volume, noise and attack are averaged the same way.
- "Remove fit" restores the voice.

## Approaches

- **Transfer the reference's correction (chosen):** no new analysis, no engine change.
- A second analysis mapping the set onto a few sliders: less detail, duplicates Fit.
- Transpose samples of another stop: not a different stop.

## Success

The owner hears the matched stop as belonging to the organ clearly more often than the unmatched one.
If not, only the "Synthesized" voice (Tasks 1–2) is kept.

## Estimated time

1.5–2.5 h with tests, plus listening.
