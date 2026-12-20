# Sample pitch mismatches: retune on playback (short design)

## Intent
Some sample sets use recordings whose real pitch differs from the key slot they sit in (Lipiny: 212 of 1308 layers, 70 cents to 6 semitones; e.g. Viola di Gamba 8' key 44 plays G, key 50 plays C). The embedded pitch (smpl chunk) and the audio agree, so the data is truthful; the sampler ignores recorded pitch on purpose (so celeste detunes survive) and therefore plays these at the wrong note. Hauptwerk retunes them.

## Goals
- Every layer sounds at its slot's pitch, in the voice's source tuning.
- Real detunes (celeste, temperament) are kept.
- Works on existing imports, without re-importing.

## Non-goals / anti-goals
- No generated or corrected WAV files, no library or `.voice` format change.
- No extra CPU or RAM; no formant-preserving shifting. Not a failure: large shifts (3-6 semitones) colour the tone like in Hauptwerk.
- Never touch layers whose deviation is natural.

## Approaches
1. **Retune on playback (chosen)**: per-layer correction added to the existing playback rate; zero cost.
2. Generated corrected WAVs: disk growth, import time, regeneration; same sound quality. Rejected (CPU is not the issue, files add nothing).
3. Borrow the closest-sounding neighbour sample: more machinery; the author already borrowed. Not needed; may be revisited if the 3-6 semitone cases sound bad.

## Design
- Deviation of a layer = (recorded pitch vs slot nominal pitch, in cents) minus the source tuning's A4 offset and the pitch-class temperament offset. Data from Lipiny and Caen: natural deviations are 0-40 cents, mismatches start at 70 cents, nothing in between.
- If `abs(deviation) >= 50` cents the layer is a mismatch: `retune_cents = -deviation` (full correction to the slot pitch, residual 0); otherwise 0.
- Not applied when the layer has no `pitch_hz`, no sounding note, or the source tuning is `"unknown"` (existing rule: no retuning at all).
- Computed in `sound/samples.py` `plan_voice` from fields already in the `.voice`; carried in `LayerPlan.retune_cents`; added to the cents argument of `playback_rate` in `sound/sampler_voice.py`. The sample bank key is unchanged (same audio). Numpy-free.
- Constant `MISMATCH_CENTS = 50` in `sound/sample_pitch.py`.

## Tests
Synthetic layers: natural deviation untouched, 80 cents and 3.8 semitones corrected exactly, unknown tuning and missing pitch untouched, the A4 offset respected (444.74 vs 440). A real-set check against Lipiny that skips without the library.

## Left to the builder
Where the retune is surfaced (a count in the voice's load info, optional).
