# Organ Engine Plans: Index, Order and Cross-Plan Conflicts

Spec: `docs/superpowers/specs/2026-12-15-organ-engine-design.md` (Polish). Every plan is executed with superpowers:subagent-driven-development in its own session, on branch `feature/organ-engine` or a worktree branched from it. Gate everywhere: `python -m pytest -q` with no failures except the three known ones listed in plan 1.

## Plans

| # | File | What it delivers | Depends on |
|---|---|---|---|
| 1 | `2026-12-15-engine-1-rust-core.md` | Rust core (`native/organ_engine`, PyO3), NativeMixer, limiter, in-process stream reopen, working without Hauptwerk ports; numba removed | none |
| 2 | `2026-12-15-engine-2-expression.md` | Swell/tremolo modulation, tuning and temperaments, engine mode per profile (profile v3) | 1 |
| 3 | `2026-12-15-engine-3-library-import.md` | `voicelib`: Hauptwerk definition reader, structure, preview, import into the voice library (`.voice`) | none |
| 4 | `2026-12-15-engine-4-sampler.md` | Rust sample sources, sample loader, Sampler mode, `SampleVoiceRef` (profile v4) | 1, 2, 3 |
| 5 | `2026-12-15-engine-5-import-ui.md` | Create from samples / Import library, import worker process, preview, profile creation with unassigned keyboards (profile v5) | 2, 3, 4 |
| 6 | `2026-12-15-engine-6-compass-extension.md` | Automatic compass extension (octave shift with envelope correction), regenerate/remove | 3, 4, 5 |
| 7 | `2026-12-15-engine-7-synthesizer.md` | Synthesizer sources and parameter tables, voice parameters dialog | 1, 2 |
| 7b | `2026-12-15-engine-7b-synth-voicing.md` | Interactive voicing of the synth presets with the user | 7 |
| 8 | `2026-12-15-engine-8-distribution.md` | PyInstaller one-folder build, installer, smoke mode, notices, signing hook | 1, 4, 5 (9 optional) |
| 9 | `2026-12-15-engine-9-archives.md` | Import from .rar/.zip/.7z through a bundled 7-Zip | 3, 5 |

The spec lists plan 6 as depending on 3 and 4 only. Plan 6 as written uses plan 5's worker hook, checkbox and library dialog, so it runs after 5.

## Recommended order and parallelism

```
wave A:  1  ||  3
wave B:  2                     (after 1; see conflict C1: the shared temperament module comes from whichever of 2 and 3 runs first)
wave C:  4                     (after 1, 2, 3)
wave D:  5  ||  7              (5 after 4; 7 after 2 - but see conflicts C10-C13: run 7 after 4 is merged, or merge with care)
wave E:  6  ||  9  ||  7b      (6 and 9 after 5; 7b after 7)
wave F:  8                     (last; after 9 if archive import ships)
```

- 1 and 3 touch disjoint packages (`native/`, `sound/` vs `voicelib/`) and can run fully in parallel.
- 4 and 7 both change the Rust `VoiceState`, the protocol voice messages, the engine control loop, `API_VERSION` and the voice context menu. In parallel worktrees they collide in many places; with one developer, run 4 first, then 7, and apply the C10-C13 resolutions in 7's first task.
- 6 and 9 both touch `voicelib/features.py`, `voicelib/worker_session.py` and the import dialogs; the collisions are small and mechanical.
- 7b needs the user's time and ears; it can run whenever 7 is merged.

## Models per plan (taken from each plan)

| Plan | Controller | Implementers (by task) | Final whole-branch review |
|---|---|---|---|
| 1 | Opus 5.5 (Task 0 with the user) | Sonnet for wiring/docs; Opus for engine/process; Fable 5.2 for the Rust core and threading (T3, T4) | Fable 5.2 |
| 2 | Opus 5.5 | Sonnet / Opus mix | Opus 5.5 |
| 3 | Opus 5.5 | Sonnet for readers/names; Opus for structure, switch walk, pitch, importer | Fable 5.2 |
| 4 | Opus 5.5 (T12 with the user) | Opus/Fable for the Rust sampler (T2 Fable); Sonnet for UI | Fable 5.2 |
| 5 | Opus 5.5 (T11 with the user) | Opus for model loosening, worker, profile building; Sonnet for dialogs | Opus 5.5 (worker session reviewed by Fable 5.2) |
| 6 | Opus 5.5 (listening with the user) | Fable 5.2 for the DSP (T2); Opus for rendering/extension; Sonnet for UI | Opus 5.5 |
| 7 | Opus 5.5 | Opus/Fable for sources and tables (T2 Fable); Sonnet for UI | Fable 5.2 |
| 7b | Opus 5.5, interactive, no subagents except optional Haiku render batches | - | Sonnet 5.5 |
| 8 | Opus 5.5 (decisions and clean-machine test with the user) | Sonnet; Opus for frozen multiprocessing (T2) | Sonnet 5.5 |
| 9 | Opus 5.5 (7-Zip download and real archives with the user) | Opus for validation and extraction; Sonnet for UI | Fable 5.2 (security review) |

Fable 5.2 (claude-fable-5-2) is reserved for the hardest numerical or concurrent code and for security boundaries; Haiku 5.5 only reviews docs and trivial tasks. **Fallback:** wherever Fable 5.2 is unavailable, use Opus 5.5; where Fable was both implementer and reviewer of a task, add a second independent Opus 5.5 review with a fresh context. Each plan's "Execution models" section repeats this.

## Prerequisites

| Plan | Before it starts |
|---|---|
| 1 | Rust via rustup, MSVC Build Tools (C++ workload), `maturin`; plan 1 Task 0 installs them with the user |
| 3 | none; optional real-set tests use the installed Hauptwerk folder read-only |
| 4 | a working plan 1 build; enough RAM to test the 16/24-bit loads |
| 5 | none beyond 2/3/4; Task 11 needs the user and an installed Hauptwerk set |
| 6 | none; Task 6 listening session needs the user |
| 7, 7b | plan 1 build; 7b needs the user for listening |
| 8 | PyInstaller, Inno Setup (or the user's choice), the user's decisions on signing, licence and installer |
| 9 | the user's consent to download 7-Zip (or the MSI provided by the user) |

## Known cross-plan conflicts and how to resolve them

Each entry names the plan that must change. The executing controller of that plan applies the change in the task named, and mentions it in the task report.

**C1. Two temperament tables (plans 2 and 3).** Plan 2's `sound/tuning.py` `TEMPERAMENT_CENTS` (exact, deviation from equal temperament per pitch class C..B) and plan 3's `voicelib/temperament.py` `BUILTIN_TEMPERAMENTS` (rounded, relative to A) disagree once both are expressed relative to A: Kirnberger III by up to 0.47 cents (E and B), meantone by up to 0.1, Werckmeister III and Vallotti by rounding only. The sampler would then tune a profile's temperament differently from the synth. **Single source:** a numpy-free, dependency-free module `voicelib/temperaments.py` holding the exact values relative to A (index 9 = 0.0), computed from the comma fractions (plan 2's numbers minus their A value). Plan 3 runs in wave A and plan 2 in wave B, so plan 3 usually gets there first: **whichever of plans 2 and 3 runs first creates it** (plan 2 in Task 1, plan 3 in Task 6, plus `voicelib/__init__.py` if absent), and the other imports it and adds no table. **Plan 2** derives `TEMPERAMENT_CENTS` from it (`sound` may import `voicelib`; `voicelib` must never import `sound`). **Plan 3** Task 6 builds `BUILTIN_TEMPERAMENTS` from it instead of its rounded table, keeps its "verified against the installed Hauptwerk files" test with a 0.5-cent tolerance, and calls the Vallotti entry "Vallotti" (not "Vallotti-Young": the two differ). If plan 3 runs before plan 2, plan 3 Task 6 creates the module and plan 2 consumes it.

**C2. Plan 1 NativeMixer leaks sources.** Sources are cached by `Layer.source_key`; for `VirtualPipe` the key is the pipe object, so every voice rebuild or removal leaves its sources in the engine until `close()`. **Plan 1** (Task 6): key sources by `(voice_id, note, layer index, model params)`, add `NativeMixer.remove_sources(predicate)` (the name plan 7 already uses), and call it from the core on `VoiceRemoved` and on voice rebuild. Plan 7 then reuses it instead of adding it.

**C3. Plan 1 `Bus::prepare(frames) -> Option<&[f32]>` does not borrow-check** in the render loop (it borrows the bus while other buses are written). **Plan 1** (Task 3): adopt plan 2's split into `prepare(frames)` (fills the buffer, returns nothing) and `pitch(i) -> f32` / slice access after all buses are prepared. Plan 2 then only adds its buses.

**C4. Plan 1 drains commands only inside `render`.** With the stream closed (a failed reopen), `remove_source` and `flush` never run, so memory is not freed. Plan 4 adds an idle command pump; plan 1 lacks one. **Plan 1** (Task 7): add the idle pump in the process control loop (drain the engine's command queue when no stream is running, every 50 ms). **Plan 4** then drops its own copy.

**C5. Plan 1 Task 8 QSS uses `{{text_muted}}`,** which no theme defines (`organizer/themes/*/colors.json` has `text_secondary`, `disabled_text`, ...). **Plan 1**: use `{{text_secondary}}` (or `{{disabled_text}}` for disabled-looking text).

**C6. Plan 2's tuning change frees sampler samples.** `_install_mixer` closes the old mixer, which removes every source it uploaded, so a tuning or sample-rate change would drop all loaded samples. Plan 4's `SourceRef` (sources not owned by the mixer) resolves it. **Plan 2**: state this in its "Interfaces for later plans" and keep `_install_mixer` the only place that rebuilds the mixer; **plan 4** keeps its test `test_tuning_change_shifts_pitch_without_reloading`.

**C7. Profile version numbers.** Today `ProfileStore.VERSION = 2`. Plan 2 -> 3 (engine options), plan 4 -> 4 (`Voice.sample`), plan 5 -> 5 (`device_id = ""` on keyboards and swells). `engine_mode_migration` must accept every version up to the current one and must never rewrite a file to a lower version (plan 4 writes 3 for v1-v3 files and accepts v4; **plan 5** extends it to accept v5). Plan 7's `Voice.synth` is additive without a bump; an older build would silently drop it on save, which is acceptable only because an older build already refuses v5. Each plan regenerates `tests/golden/profile_tree.json` in the task that bumps.

**C8. `API_VERSION` bumps.** Plan 1 sets `API_VERSION = 1`; plan 2 bumps once, plan 4 once (Task 3), plan 7 twice (Tasks 1 and 2). Final value depends on the merge order. **All plans**: tests must compare `organ_engine.API_VERSION == sound.native.REQUIRED_API_VERSION` and never assert a literal number; each bump changes both in the same commit.

**C9. Plan 3 treats "unknown" source tuning as A = 440 Hz.** Its `.voice` rate rule (`f_target = pitch_hz * (A_t / A_s) * ...`) applies the placeholder 440 Hz with zero offsets, which retunes a set of unknown pitch as if it were at 440. Plan 4's `playback_rate` exempts "unknown" (plays the recorded pitch). **Plan 3** (Task 9 docs and README rule): exempt `source == "unknown"` exactly like plan 4. **Plan 6** keeps `pitch_source` and the import tuning unchanged for generated layers (written into plan 6).

**C10. Voice context menu, two designs.** Plan 4: `VoicesPanel._voice_menu_actions(voice)`, QMenu `objectName "voice-menu"`, item "Assign MIDI...". Plan 7: `MainWindow._make_voice_context_menu(widget, voice_id, label)`, `objectName "voice-context-menu"`, items "MIDI assignment..." and "Parameters...". **Plan 7** (first UI task): use plan 4's hook (`_voice_menu_actions` returning `(text, callback)` pairs, menu `"voice-menu"`, item text "Assign MIDI...") and add "Parameters..." through it. If plan 7 is merged first, plan 4 adopts plan 7's names instead; either way one menu, one object name.

**C11. Protocol fields "last".** Plan 4 adds `sample` and plan 7 adds `synth` as the last field of `VoiceAdded`/`VoiceChanged`; plan 5 adds `tremolo_rate_hz` as the last field of `KeyboardModulation`. **All plans**: give each new field a default and construct these messages with keyword arguments only; the second plan to merge appends after the first. Tests must not build them positionally.

**C12. Engine control-thread loop.** Plan 4 adds an event queue, `flush_pending` and a poll interval of 0.05 s; plan 7 adds idle prewarming (`core.idle`) and a zero poll timeout. **The later of 4 and 7** merges both: one loop that waits on the pipe with timeout 0.05 s, then drains the loader event queue, then runs `core.idle()` with a time budget (at most 5 ms per pass) while no message is waiting.

**C13. Rust `VoiceState` changes.** Plan 4 adds `pos2`; plan 7 grows `aux` from 8 to 16 and adds `BlockCtx.params`. **The later plan** rebases its struct change on the earlier one; both keep `VoiceState` `Copy` and its size documented in the plan 1 perf test.

**C14. Library folder setting.** Plan 3 says plan 5 owns a new preference key `library_root`. The setting already exists since commit aa23577: `UiSettings.library_path` (JSON key `library_path`) and `UiSettings.library_directory`, edited in Preferences, with `memory_limit_percent`. **Plan 3**: drop the `library_root` remark; plans 4 and 5 use the existing names (written into plan 5).

**C15. Plan 3 says plan 5 runs the import "on a worker thread" in the app.** `run_import` measures pitch with numpy, which the app process must never import (CLAUDE.md, `tests/test_sound_entry.py`). **Plan 3**: change the Architecture sentence to "in plan 5's import worker process"; nothing in plan 3's code changes (numpy is already lazy in `measure_pitch`). Plan 5 adds `"numpy" not in sys.modules` to its own slow test; plan 1's rewrite of `tests/test_sound_entry.py` keeps its parent-side checks (`numba`, `organ_engine`), and should add `numpy`.

**C16. Generated audio names.** Plan 3's layout says `audio/generated/<voice_id>/<note>.wav`; plan 4's bank is keyed by path and range and assumes "a regenerated file has a new path". **Plan 6** uses `<note>-<hash8>.wav` / `<note>-<hash8>-rel.wav` (hash of sources, algorithm version and parameters). **Plan 3** updates the layout line in its README task.

**C17. `KeyboardModulation` and `Tremolo` grow.** Plan 5 adds `Tremolo.rate_hz` (persisted, optional) and `KeyboardModulation.tremolo_rate_hz`, and `NativeMixer.set_modulation` sends `BUS_TREMOLO_RATE`. This is the extension plan 2's interfaces anticipated; **plan 2** needs no change, but must keep `set_modulation` tolerant of an extra keyword.

**C18. Spec dependency of plan 6.** Spec section 12 says 6 depends on 3 and 4; plan 6 also needs plan 5 (worker hook, preview checkbox, library dialog). Run it after 5 (see order above).

**C19. Keyboards without a device.** Plan 5 introduces `UNASSIGNED_DEVICE = ""` for keyboards and swells and loosens `KeyboardManager`/`ChannelPlanner` validation. Any later plan that adds code iterating `keyboard.device_id` (plans 6-9 do not) must filter with `is_assigned`.

## Questions only the user can decide (collected from all plans)

- Plan 2: what an inactive swell means for the sound (full open or last value).
- Plan 3: Caen's "Compass Selector" default (Hauptwerk's default selects the `_050` attacks).
- Plan 5: tuning of a created profile ("original" temperament at the set's own A, proposed) versus equal temperament at 440; default CCs for imported swells (11, 12, ... proposed); whether more than 6 keyboards should be merged rather than blocked.
- Plan 6: preferred envelope-correction strength after the listening test.
- Plan 8: installer technology, code-signing certificate, per-user versus per-machine install, licence of the bundle, version and update channel.
- Plan 1 / 4: whether to move the audio stream into Rust (plan 1 Task 10), only if dropouts are measured with the Python callback.
- Plan 4: a volume or cents change on a voice restarts its held notes (retrigger) instead of changing them live; acceptable for now?
- Plan 9: whether `find_7zip` may fall back to an installed `%ProgramFiles%\7-Zip` (unpinned version); the plans default to the bundled, `vendor/7zip` or `ORGANIZER_7Z` copy only.
- Plan 9: consent to download 7-Zip (or the MSI supplied by the user); bundling 7-Zip versus requiring an installed one; acceptance of the 7-Zip/unRAR licence terms in the distribution.
