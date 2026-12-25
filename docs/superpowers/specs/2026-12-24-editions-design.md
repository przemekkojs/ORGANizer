# Editions built from one codebase - design

## Intent

ORGANizer is to be sold later as closed-source editions (for example lite,
standard, full). One codebase builds all of them. What an edition does not
include is absent from its package, so it cannot be switched back on by editing
files or poking at the `.exe`.

## Goals

- One command builds any edition: `.\tools\release.ps1 -Version X -Edition lite`.
- Editions differ only in: maximum polyphony, maximum number of voices,
  sampler, synthesizer, Fit (matching a synth voice to recorded pipes), and
  voice tuning (the per-voice synthesizer "Parameters..." dialog).
- An excluded feature's Python modules and Rust code are not in the package.
- Limits are compiled into the Rust engine as well as checked in the app.
- Moving between editions never destroys user data.
- With no edition given, and when running from source, everything is on.

## Non-goals

- The console itself does not differ between editions: keyboards, couplers,
  Generals, Crescendo, combinations, swells, tremolo, concert mode, temperament,
  A4 and reverb are in every edition.
- License keys, activation, in-app upgrades. Upgrading means installing another
  edition.
- Nuitka compilation, the license change and making the repository private
  (separate work, below).
- Changing how Fit works.

## Starting point

Fit is in `main` (design: `2026-12-23-synth-fit-design.md`).

## Anti-goals

- A disabled feature that is merely hidden in the UI while its code ships.
- `if edition == "lite"` checks. Code asks for a capability, never for a name.
- A lite edition that damages a profile made in full.

## Approaches

Chosen by the owner: **B**, in two stages (this design is stage one).

| | What someone taking the `.exe` apart gets | Cost |
|---|---|---|
| A. Exclusion only (PyInstaller, as today) | Python largely recoverable, its limits patchable | Smallest |
| **B. Exclusion, then Nuitka** | Mostly machine code, with readable names and strings | Medium: longer builds, risk with Qt and child processes |
| C. Rewrite sensitive parts natively | Less than B | Very large |

No option is a full guarantee: machine code can still be patched. Until stage
two, the limits enforced in Python are only as strong as approach A.

## Design

### Edition definitions

`packaging/editions.toml`, one table per edition. The values below are
placeholders the owner edits:

| key | lite | standard | full |
|---|---|---|---|
| `synth` | yes | yes | yes |
| `sampler` | no | yes | yes |
| `voice_params` | no | yes | yes |
| `fit` | no | no | yes |
| `max_voices` | 32 | 128 | 256 |
| `max_polyphony` | 256 | 2048 | 16384 |

Upper bounds are today's: 256 voices, 16384 polyphony. `voice_params` requires
`synth`; `fit` requires `voice_params` (a fit writes slider values). The build
refuses a definition that breaks this. `fit` does not require `sampler`.

### The `edition` package

A new top-level package `edition/`, with no dependencies, holds these values as
constants. It is the only new thing `organizer`, `sound` and `voicelib` may all
import. In the repository it describes "full"; the build writes its own copy.

### What each switch removes

| Off | Gone from the package and the UI |
|---|---|
| `sampler` | sample playback: the sampler voice and loader, "Sample voice...", sample loading, compass extension, the Rust sampler |
| `sampler` and `fit` | also the voice library: sample-set import, the voice part of the Library dialog, sample planning, and `voicelib` except what reverb and temperaments need |
| `synth` | `sound/synth/`, `voice.py`, `pipes.py`, the parameter dialog, the Rust synthesizer |
| `voice_params` | the "Parameters..." item and dialog |
| `fit` | `sound/fit/`, the Fit dialog, button and session, the harmonic correction in the synth |
| `synth` and `sampler` | also the whole sound engine, the Engine tab's sound controls, numpy, sounddevice and `organ_engine`: a controller-only edition |

Reverb, including the user's own WAV impulses, stays in every edition with sound.

### Untangling

The core may not import an optional module unconditionally. Today it does:

- `organizer/models` and `organ_components/voices.py` import
  `sound.synth.params`;
- `sound/core.py` imports the synthesizer and the sampler;
- `sound/native_mixer.py` and `process.py` import the sampler;
- `sound_service.py` imports `voicelib` and the synthesizer presets;
- `main_window.py` and the panels build sampler and synthesizer UI.

Each optional feature gets one entry module, imported only when its capability is
on. The names tests use stay on the facades.

### Rust engine

Cargo features `synth` and `sampler`, both on by default. The two limits are read
at compile time, so the engine itself refuses more voices or a higher polyphony
than the edition allows. `API_VERSION` and `REQUIRED_API_VERSION` go up, and
each edition is built into its own directory.

### Data across editions

All editions share `~/.organizer`. Nothing is deleted or rewritten just because
an edition cannot use it.

- **More voices than the limit:** the profile opens with all of them. The first
  `max_voices` in registry order work; the rest show as "(Unavailable)" and stay
  in the file. Adding a voice is blocked. Import previews and new profiles use
  the same limit.
- **Mode the edition lacks:** a `synth` profile without a synthesizer (or
  `sampler` without a sampler) is silent, and the Engine tab says why. The
  stored mode is unchanged.
- **Higher saved polyphony:** the edition's maximum applies; the saved number is
  kept.
- **Hand-set voice parameters without `voice_params`:** kept in the profile but
  not applied; the voice sounds by its name preset. Otherwise editing the JSON
  would unlock the feature.
- **Sample references without a sampler:** kept and ignored.
- **A fitted voice without `fit`:** the fit is kept in the profile but not
  applied, for the same reason as hand-set parameters.

### Build and release

- `build_app.py --edition NAME` copies the sources to
  `build/stage/<edition>/`, deletes the excluded modules, writes `edition/`,
  builds the engine with the matching features, then packages from the staging
  copy. The repository's own files are never changed.
- Overrides for one-off builds: `--no-synth`, `--no-sampler`,
  `--no-voice-params`, `--no-fit` (switching off a requirement also switches off
  what needs it), `--max-voices N`, `--max-polyphony N`. The
  package is then marked `-custom`.
- `release.ps1 -Edition NAME` builds that edition; without it, every edition in
  the file. It forwards the override flags, which only work with `-NoPush`.
- Output: `dist/ORGANizer-<version>-<edition>-win64.zip`. The About tab names the
  edition.

### Checks

- Tests run on the sources as today, plus tests that set each capability off.
- A test builds every edition's staging copy and imports the app from it, so a
  forgotten import fails before packaging.
- `--self-test` in each package checks that excluded modules cannot be imported
  and that the engine refuses to exceed its limits.

## Follow-up work, not in this design

1. **Nuitka spike, early.** Check that today's app (Qt, `spawn` child processes,
   the Rust module) builds and runs with it. If it does not, approach B is
   reconsidered. The staging copy above means only the last build step changes.
2. **License.** Private repository and an end-user license instead of GPL v3.
   Versions already released stay GPL. Qt (LGPL) may stay, under its
   conditions. Worth a lawyer's look before selling.

## Left to the builder

Module boundaries and file names inside each package, how the engine counts
voices, the exact wording of messages, and the order of the untangling steps.

## Features added since the design (2026-12-25, planner's reading of the rules above)

- Console features are in every edition: keyboard inputs, second console window, divisionals,
  bass/melody couplers, transposer, MIDI and audio recording, ready instruments, setup wizard,
  optional external program. A controller-only edition has no audio recording.
- Sample playback features (releases by hold, several loops, recorded tremulant, noise voices)
  go with `sampler`.
- A synthesized voice in sampler mode needs `synth` and `sampler`; "Match to sample set" also
  needs `fit`.
- A controller-only edition always uses the external organ program.
