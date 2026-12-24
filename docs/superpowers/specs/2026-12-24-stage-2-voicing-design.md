# Stage 2: voicing of sampled voices — design

Status: proposed, not yet reviewed by the owner.

## Why, and a correction

The competitor analysis said sampled voices have no volume or tuning control. That was wrong:
`SampleVoiceRef` already has both, in the "Sample voice..." dialog. What is missing compared with
Hauptwerk and GrandOrgue is **release truncation** (dry out a wet sample set) and **per-key voicing**.

## Design

- **Release limit** per voice: Full (default) or 50–3000 ms. After key release the recorded release
  fades out so that it ends at the limit. Heard from the next key release; no reload.
- **Per key:** volume (-20..+10 dB) and tuning (±50 cents) offsets on top of the voice values. A
  "Keys" page in the existing dialog; a key pressed on the keyboard selects its row.
- Both are stored in the voice's sample reference, so they belong to the profile, not the library.
- Changes are heard on the next note, held notes restart (as volume and tuning do today).

## Approaches

- **Runtime fade in the engine (chosen):** instant, no memory cost.
- Cut the release when loading: saves RAM but every change reloads the set.
- Per-key values in the `.voice` file: shared by all profiles, and re-import would destroy them.

## Non-goals

Per-key filters, synth voices (they have their own parameters).

## Estimated time

1–2 h with tests, without listening checks.
