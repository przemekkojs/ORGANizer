# voicelib

Reads Hauptwerk sample sets and imports them into the ORGANizer voice library.
Qt-free; it imports none of `organizer`, `midi`, `sound` or PySide6. numpy is
imported only lazily, in `voicelib.pitch` (measuring pitch) and
`voicelib.wav.read_frames`, so the app process runs an import in a worker
process. Sample sets are only read, never written.

Copying samples into the library is the user's own responsibility under the
license of the sample set.

## Public API

Everything below is re-exported from `voicelib`.

| Area | Names |
|---|---|
| Source | `SampleSetSource` (`installed(root)`, or the three folder lists), `scan_installation(source) -> list[DefinitionEntry]` |
| Archives | `voicelib.archives`: `ArchiveSource(archives, installed_root=)` (`open`, `sample_set_source`, `prepare`, `close`), `needed_files`, `sweep_extraction_roots`; `.zip` only |
| Preview | `build_preview(source, definition, *, perspective=None, progress=None, cancel=None) -> ImportPreview` with `VoicePreview`, `Problem`, `KeyboardInfo`, `TremulantInfo`, `DefinitionError` |
| Import | `run_import(preview, choices, library, *, progress=None, cancel=None) -> ImportReport`; `ImportChoices`, `VoiceOverride`, `InsufficientSpace`; `repair_library(library)` |
| Progress | `Progress`, `ProgressFn`, `CancelToken`, `ImportCancelled` |
| Library | `Library`, `VoiceRef`, `ImportInfo`, `default_library_root()` |
| Format | `FORMAT_VERSION`, `VoiceFile`, `KeyLayers`, `LayerData`, `AttackData`, `ReleaseData`, `SourceInfo`, `ImportManifest`, `VoiceFormatError` |
| Tuning | `SourceTuning`, `Temperament`, `BUILTIN_TEMPERAMENTS` |
| Audio | `read_wav_info(path) -> WavInfo`, `read_frames(path, info, start, count)` (float32 `(n, channels)`), `Loop`, `UnsupportedAudio` |

`build_preview` raises `DefinitionError`, `ValueError` (unknown perspective) or
`ImportCancelled`. After editing `VoicePreview.selected` call
`preview.recompute_totals()`. Only compacted definitions can be imported.
`.hbw` (encrypted) samples are unsupported; their voices cannot be selected.

`Library`: `imports()`, `imports_of(organ_id, perspective)`, `voices()` (also
returns the broken files), `find_voice`, `load_voice`, `save_voice` (atomic),
`audio_path(rel_path, file)` (refuses `..`), `missing_audio`, `delete_import`.

## Library layout

The root is `default_library_root()` (`~/.organizer/library`) unless the caller
passes another folder (in the app, `UiSettings.library_directory`).

```
<root>/<import folder>/
    import.json                  # ImportManifest (format "organizer-import")
    <slug of the voice name>.voice
    audio/<package id, 6 digits>/<path inside the package>
    audio/generated/<voice_id>/<note>-<hash8>.wav
    audio/generated/<voice_id>/<note>-<hash8>-rel.wav
```

The `generated` files belong to the compass extension (`voicelib.compass`; the
folder is named after the `.voice` file's stem, because voice ids contain `:`). The hash covers the sources, the algorithm version and the
parameters, so a regenerated file always has a new path. A profile refers to a
voice by `voice_id` and `rel_path` (`"<import folder>/<file>.voice"`).

`run_import` works in `.tmp-*` inside the root and publishes the folder with one
rename, so a failed or cancelled import leaves the library unchanged. A replace
that was interrupted (the process died between its two renames) is repaired by
`repair_library(library)`, which also deletes old leftovers. `run_import` calls
it first; the app should call it at startup (never while an import runs).
Commit renames that fail with `PermissionError` are retried for a few seconds.
A replace can change the content of a file at an unchanged audio path, so a
cache must be keyed on the import id or on the file's size and mtime.
Concurrent imports into one library are not coordinated: run one at a time.

## `.voice` schema, version 1

UTF-8 JSON, `format: "organizer-voice"`. The fields are those of `VoiceFile`
and its parts (`voicefile.py`). Values here are illustrative.

```json
{
 "format": "organizer-voice", "version": 1,
 "voice_id": "4f1c…", "name": "Montre 8", "footage": "8", "voice_type": "principal", "anches": false,
 "source": {"organ": "Caen Surround", "organ_id": "1318", "builder": "Aristide Cavaille-Coll", "location": "",
            "supplier": "Jiri Zurek", "supplier_id": "5", "definition": "Caen St. Etienne, Cavaille-Coll, Surround.Organ_Hauptwerk_xml",
            "stop_id": 52, "stop_name": "GO: Montre 8", "division": "GrandOrgue", "keyboard": "1. manual [lowest]", "perspective": "front"},
 "compass": [36, 96], "partial_compass": false, "warnings": [],
 "source_tuning": {"a4_hz": 436.75, "offsets_cents": [0.9, 0.9, 1.0, 0.7, 0.4, 0.8, 0.3, 0.6, 0.4, 0.0, 0.4, 0.4],
                   "source": "measured", "temperament_name": null, "samples_used": 3402},
 "keys": [{"key": 36, "layers": [{
   "rank": "Front: GO: Montre 8", "pipe_id": 1234, "harmonic": 8.0, "sounding_note": 36, "nominal_hz": 65.406,
   "pitch_hz": 65.43, "pitch_source": "smpl", "tuning_deviation_cents": null, "gain_db": -8.0,
   "sample_rate": 48000, "channels": 2, "bits": 24, "float_samples": false, "generated": false,
   "attack": {"file": "audio/001691/…/036-C.wav", "start": 0, "end": 412345, "loop": [180000, 402000], "loop_crossfade_ms": null},
   "release": {"file": "audio/001691/…/rel/036-C.wav", "start": 0, "end": 210000, "crossfade_ms": null, "auto_scale": true, "phase_align": false},
   "releases_by_hold": [{"max_hold_ms": 150, "release": {"file": "audio/001691/…/rel00150/036-C.wav", "start": 0, "end": 30000, "crossfade_ms": null, "auto_scale": true, "phase_align": false}}]
 }]}]
}
```

Rules for readers:

- Frames are sample frames at the file's own rate; `loop` is
  `[start, end_exclusive]`. Keep the attack from `start` to `loop[1]` (or `end`
  without a loop). The release plays `start..end` of its file, which may be the
  attack file.
- `layer.gain_db` already includes the organ's master adjustment.
- Several layers on a key are several pipes (mixtures, L/R components); each is
  one unit of polyphony.
- `release` may be `null`. `generated: true` marks compass extension layers.
- `release` is the release of the longest hold. `releases_by_hold` (may be
  absent) lists up to 3 shorter ones, ascending: a key held at most
  `max_hold_ms` takes the first entry that covers it. Imports made before this
  key existed have only `release`; import them again to get the others.
  Generated layers never have it.
- Unknown keys are kept when the file is saved again, except inside
  `source_tuning`. A `version` above the
  reader's raises `VoiceFormatError` (the voice is listed as broken). The
  version changes only for a semantic change.

- `loops` (only with more than one) lists up to 8 loops of an attack, by position; `loop`
  stays the longest of them and the frames kept reach the end of the last one.
- `tremmed` (`{"attack", "release"}`, optional per layer) is the same pipe recorded with the
  tremulant running, from a rank named "tremmed" (`ImportChoices.tremmed`).
- `noise_role` (voice, `"blower"` | `"stop"` | `"key"`) marks a noise voice made of noise ranks
  (`organ/noises.py`): its "release" is the sound of the key or knob going back. A key noise
  voice has one key per keyboard key. Its stop id is negative.

## Tuning

`source_tuning` is the tuning the set was recorded in: `a4_hz` and 12 offsets in
cents (C..B, relative to A). Its `source`, in order of preference:

| `source` | From |
|---|---|
| `file` | the temperament file the set ships with: same supplier id, name containing the first two words of the organ name (the standard supplier 1 and the placeholder temperament are excluded) |
| `definition` | pitches stated by the definition, when at least 80% of the pipes state one |
| `measured` | `smpl` chunks, or autocorrelation during the import |
| `unknown` | nothing usable |

Pitch estimates use octave ranks only (no mixtures or celestes), drop outliers
beyond 60 cents and take the median per pitch class. A temperament file wins
over an estimate; more than 25 cents between them is reported as
`tuning-file-mismatch`.

To retune a layer to `(A_t, T_t)` from `(A_s, T_s) = source_tuning`, with
`pc = sounding_note % 12`:

```
f_target = pitch_hz * (A_t / A_s) * 2 ** ((T_t[pc] - T_s[pc]) / 1200)
rate     = f_target / pitch_hz * sr_file / sr_out
```

- "Original" temperament: `T_t = T_s`, so only A shifts.
- `sounding_note = null` (unpitched): `rate = A_t / A_s * sr_file / sr_out`.
- `source == "unknown"`: **no correction at all**, `rate = sr_file / sr_out`.
  Its `a4_hz` of 440 and zero offsets are placeholders; the pipes play at their
  recorded pitch.

The formula keeps each pipe's own deviation (celestes).

## Import phases

1. `scan_installation`: the definitions and their missing packages (fast).
2. `build_preview`: reads the definition and every sample header (phase
   `headers`; minutes per large set on a cold disk).
3. Choose: voices, overrides, and replace or new version
   (`library.imports_of(preview.organ_id, preview.perspective)`).
4. `run_import`: phases `copy` (with `bytes_done`/`bytes_total`), `pitch` (only
   layers whose pitch is not stated) and `write`, then one rename.

Progress callbacks run on the importing thread. `CancelToken.cancel()` may be
called from any thread; the running call raises `ImportCancelled`.
`InsufficientSpace` carries `needed` and `free`. Changing the perspective needs
a new preview.

## Import worker (for an app that must stay numpy-free)

`voicelib.worker.run(inbox, outbox)` is the spawn target of a separate process
(`multiprocessing` spawn, two one-way pipes). Messages are frozen picklable
dataclasses in `voicelib.worker_protocol`; every request has a `request_id` and
gets exactly one final reply.

| App -> worker | Final reply |
|---|---|
| `OpenSource(spec)` (`ImportSourceSpec("installed", root)`) | `SourceOpened(entries)` |
| `BuildPreview(definition, perspective, library_root)` | `PreviewReady(PreviewSummary)` |
| `Recompute(selected, extend)` | `TotalsReady(disk, ram_16, ram_24, extension_ram_16, extension_ram_24)` |
| `RunImport(choices, library_root, extend_compass)` | `ImportDone(ReportSummary)` |
| `CompassJob(library_root, items)` (rel_path, True = extend/regenerate, False = remove) | `CompassDone(notes, changed voice ids)` |
| `Cancel(request_id)`, `Shutdown` | - |

Any request may instead end in `Cancelled` or `Failed(kind, message)` with kind
`space`, `source` or `error`. `ProgressReport` messages come in between (at most
every 0.1 s). The worker keeps the heavy `ImportPreview`; the app only sees
summaries. A reader thread turns `Cancel` into `CancelToken.cancel()`. If the
worker does not stop in time, the app terminates it and calls
`worker_repair.repair_after_kill(root, before, replace_folder)`, which removes
new `.tmp-*` folders and renames a lone new `.trash-*` back when a replaced
import's folder is missing. `voicelib.features` (`COMPASS_EXTENSION`,
`ARCHIVES`) are switches; `COMPASS_EXTENSION` is on.

## Compass extension

`voicelib.compass` makes the missing top keys of a voice (up to c4 = 96 on manuals,
f1 = 65 on the pedal; `target_top`) from the pipe an octave lower (two octaves when
that key is missing too). Only `targets` (plan: `plan_extension`, `missing_top_keys`) is
numpy-free; `dsp`, `render` and `extend` run in the import worker.

- `dsp.octave_shift`: peak-locked phase vocoder (frame 4096 at 48 kHz, hop a quarter), each
  spectral peak region rotated by its own instantaneous frequency, so partials land at
  exactly twice the frequency and every duration (attack, release) is kept; a static
  cepstral envelope (running maximum of the sustain spectrum, smoothed) gives the gain
  curve `(E(f) / E(f / 2)) ** envelope_strength`, clamped to -24..+6 dB (`ShiftParams`).
- `render.render_layer`: shifts attack and release, sets the level from the trend of the
  top 12 real keys (-1.0..+0.5 dB per semitone), rebuilds a loop of whole new periods with a
  baked crossfade (so the layer has `loop_crossfade_ms = None`), writes 24-bit files named
  `<note>-<hash8>.wav` and `-rel.wav`, peak limited to -0.1 dBFS.
- `extend.extend_voice / remove_extension / regenerate`: renders into a `.tmp-*` folder,
  moves the files, saves the voice atomically, deletes unreferenced files. The record is
  `VoiceFile.extra["compass_extension"]` (`algorithm`, `params`, `target_top`, `keys`,
  `skipped`). Layers without a pitch are reused; layers whose shifted pitch would pass
  8372 Hz are reused unshifted (a break back). Originals are never modified.
- `python -m tools.dev.compass_listen <voice> --out <folder>` writes real/generated pairs.

## Reverbs

`reverbs.py` (numpy-free) keeps room impulses in `<library>/reverbs/<id>/`:
`impulse.wav` (a copy of the chosen file) and `reverb.json` (`version` 1, `name`,
`source_file`, optional `meta`: `rt60_ms`, `predelay_ms`, `level_db`,
`wet_percent`, `supplier`). `ReverbLibrary(library_root)`: `reverbs()`, `find(id)`,
`impulse_path(id)` (plain ids only), `import_wav(path, name=None)` (mono or
stereo, 64 frames to 60 s, 8 kHz or more; `ReverbImportError` otherwise; the
folder appears with one rename), `remove(id)`. The bank id is `library:<id>`.
`Library` ignores the `reverbs` folder (it has no `import.json`).

Hauptwerk's own reverbs (`ImpulseResponseReverbs`) are an XML definition
(`.ImpulseResponseReverbDefinition_Hauptwerk_xml`: name, `ApproxRT60ReverbTimeMs`,
`IncludedPredelayMs`, level adjust, default wet mix) plus the audio in `.hbw`
files (header `HPW3`, 44.1/48/96 kHz variants), a closed format that is **not
read**. A WAV with the same stem as such a definition (for instance an export
the user has the right to make) gets its name and numbers from it. The engine
process reads the WAV (`sound/reverb/library_impulse.py`: FFT resample, at most
10 s, silent tail trimmed, unit energy).

## Survey of an installation

```powershell
python -m tools.dev.voicelib_survey [--root PATH] [--perspective P] [--import-small]
```

The default root is the standard Hauptwerk samples folder on drive D, or
`ORGANIZER_HAUPTWERK_ROOT`. `tests/voicelib/test_real_sets.py` checks known
sets there and is skipped without the folder.

## ZIP archives

`ArchiveSource` turns `.zip` files into a `SampleSetSource`. Archives are untrusted:
`safe_relative`/`check_listing` refuse names that leave the folder (`..`, drives, UNC,
`:` streams, reserved device names, links), encrypted or unsupported entries, size bombs,
paths over 250 characters and case duplicates; `extract_entries` writes each validated
entry itself (mode `xb`, size and CRC checked) and never uses `extractall`. `open` extracts
only definitions and temperaments, `prepare(definition, perspective)` only the sample files
`needed_files` lists (the ones `build_preview` reads). The folder is
`%LOCALAPPDATA%\ORGANizer\x\<8 hex>`; `close()` removes it, and
`sweep_extraction_roots()` (run when the import worker starts) removes folders of dead
processes. Free space for the selection plus 1 GiB is required. `.rar` and `.7z` are not
supported (unRAR licence; no third-party binary).
