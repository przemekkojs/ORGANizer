# Stage 3: releases by key duration — design

Status: approved by the owner on 2026-12-24, with the change under "Import option"; implemented.

## Why

Sample sets ship separate releases for short and long notes. The importer keeps only the one for the
longest hold, so staccato playing gets the full tail of a held chord.

## Design

- The importer keeps up to 4 releases per layer: the longest (as today, `release`) plus
  `releases_by_hold: [{"max_hold_ms": N, "release": {...}}]`, ascending.
- At key release the engine takes the first entry with `max_hold_ms >= held time`, else `release`.
  Each has its own phase alignment.
- The `.voice` version stays 1: the key is additive, old readers keep working.
- **Existing imports must be imported again** to get the extra releases.
- **Import option** (replaces the planned Engine tab switch): the import preview has
  "Import multiple releases" (default on). Off imports only the longest release. The RAM and disk
  estimates follow the checkbox. The extra RAM is accepted as the cost of a sampler.
- Generated (compass extension) pipes keep one release.

## Approaches

- **Choose among recordings (chosen):** what the sample set intends.
- Shorten the long release for short notes: no re-import, but it sounds like truncation, not like the pipe.

## Estimated time

1.5–2.5 h with tests.
