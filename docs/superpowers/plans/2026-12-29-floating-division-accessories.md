# Floating Division and Accessories Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement your tasks, with superpowers:test-driven-development. Steps use checkbox (`- [ ]`) syntax for tracking. Do only the tasks of your session (see "Sessions").

**Goal:** A fixed Floating Division (Chamade 16' 8' 4', Tuba 8' 4') and seven per-keyboard accessories, one of each per instrument.

**Architecture:** One shared "section" in the sound engine: every fixed voice has a list of feeds (keyboard channel, key range, shift) and sounds each pitch once. The driver reports the notes that reach a keyboard at unison; the app owns the switches ("aux registers") that behave like the Tremolo.

**Tech Stack:** Python 3.11, PySide6, numpy (engine process only), Rust/PyO3 (`native/organ_engine`), pytest.

**Spec:** `docs/superpowers/specs/2026-12-29-floating-division-accessories-design.md`

## Global Constraints

- No new notes or protocol messages to Hauptwerk; an aux register reaches MIDI only through an explicit assignment.
- No pistons, Tutti or RV change an aux register; A/F/R/M, C/O, cancellers and the General Coupler never silence or couple them.
- Octave couplers never add notes to the section.
- `midi/` and `sound/` stay Qt-free; `sound/` imports neither `organizer` nor `midi`; the app process imports no numpy.
- User voice IDs 0..255 and their protocol notes stay the user's; fixed voices are 256 and up and do not count against `MAX_VOICES`.
- Editions: present wherever there is a sound engine, including synth-only; hidden in controller-only. New optional files go into `tools/stage.py`.
- Profile version 15, additive; old profiles open with everything off.
- No recordings are shipped. The user manual is not touched.
- Commit after each task; messages end with `Co-Authored-By: Claude Sonnet 5.6 <noreply@anthropic.com>`.

## Review Focus

1. The same note held on two keyboards that share a floating stop, then one released: it keeps sounding, once (Task 3).
2. An aux register switched off, or a coupler removed, while keys are held: the note stops, nothing hangs (Task 3).
3. A keyboard removed or renamed with its accessories on: its entries vanish from state, Generals, Crescendo and combinations (Task 7).
4. Playing back a recording: the section sounds as it did when recorded (Task 6).
5. A broken, empty, huge or non-WAV sample file: a message, the accessory "(Unavailable)", no engine failure (Task 12).

## Sessions

| Wave | Session | Tasks | Owns |
|---|---|---|---|
| 0 | the planning session | 1 | the contract |
| 1 | **A, engine** | 2-5 | `native/`, `sound/` |
| 1 | **B, registration** | 6-9 | `midi/`, `organizer/models`, `organizer/services` |
| 2 | **C, interface** | 10-11 | `organizer/ui` (except `aux_menu.py` and the sample dialog) |
| 2 | **D, samples** | 12-13 | sample store, `aux_menu.py`, sample dialog, engine loading |
| 3 | the planning session | 14 | merge, checks, `CLAUDE.md`, final review |

Each session works in its own worktree from `feature/floating-division` and does not push or merge. Wave 2 starts after wave 1 is merged.

---

### Task 1: Contract

(Windows reserves the file name `aux`, so no module or file may be named `aux.*`.)

**Files:**
- Create: `sound/section.py`, `organizer/models/aux_registers.py`, `organizer/services/organ_components/section_switches.py`, `organizer/ui/panels/aux_menu.py`
- Modify: `sound/protocol.py`, `organizer/models/organ_objects.py`, `organizer/services/organ_service.py`, `tools/stage.py` (if needed)
- Test: `tests/test_aux_model.py`, `tests/sound/test_section_catalogue.py`

**Interfaces (produced, used by every session):**

```python
# sound/section.py (numpy-free; the one catalogue)
FIXED_VOICE_BASE = 256

@dataclass(frozen=True)
class FixedVoice:
    voice_id: int; key: str; name: str; kind: str   # "reed" | "drone" | "struck" | "damped"
    voice_type: str; footage: str
    manuals: bool; pedal: bool                      # which keyboards offer it
    low: int = 0; high: int = 127                   # manual keys that play it
    pedal_low: int = 0; pedal_high: int = 127; pedal_shift: int = 0
    fold: int | None = None                         # every key plays this note
    drone_notes: tuple[int, ...] = ()

STOPS: tuple[FixedVoice, ...]        # 256 chamade16, 257 chamade8, 258 chamade4, 259 tuba8, 260 tuba4
ACCESSORIES: tuple[FixedVoice, ...]  # 261 zimbelstern, 262 orage, 263 glocken, 264 celesta,
                                     # 265 xylophone, 266 grancassa, 267 bells
def fixed(voice_id: int) -> FixedVoice | None
```

```python
# sound/protocol.py
Feed(channel: int, low: int = 0, high: int = 127, shift: int = 0)
SectionEntry(voice_id: int, feeds: tuple[Feed, ...])   # () = off
SectionChanged(entries: tuple[SectionEntry, ...])      # every switched-on voice
UnisonNote(channel: int, note: int, on: bool)
FullSync(..., section: tuple[SectionEntry, ...] = ())
```

```python
# organizer/models/aux_registers.py
def stop_key(voice_id) -> str            # "stop:257"
def couple_key(keyboard_id) -> str       # "couple:<id>"
def accessory_key(name, keyboard_id) -> str   # "acc:glocken:<id>"
def keys_for(keyboards) -> list[str]     # only accessories that fit each keyboard's type
class AuxRegister                        # key + the fields and drawn/is_enabled rules of Tremolo
# OrganState: aux: dict[str, AuxRegister]; fixed_voices: dict[int, Voice]; ensure_aux(); voice(voice_id)
# OrganService
aux_enabled(key) -> bool                 # hand state
aux_effective(key) -> bool
set_aux_enabled(key, enabled) -> bool
add_aux_listener(listener(key)) -> remover
# organizer/ui/panels/aux_menu.py (no-op until Task 13)
def attach_aux_menu(window, widget, key: str) -> None
```

`organ_components/section_switches.py` follows `tremolos.py` (announce effective changes once). `set_voice_synth`, `set_voice_width` and `set_voice_sample` accept fixed voice ids.

- [ ] **Step 1:** Tests: the catalogue has the ids above, `glocken.low, high == 48, 84`, `celesta.low, high == 36, 96`, `xylophone == (48, 84)`, `bells`: `(48, 79)`, pedal `(36, 67)`, `pedal_shift == 12`; `grancassa`: pedal only, `(36, 47)`, `fold == 36`; `orage.drone_notes == (36, 37, 38)`, footage `"16"`, pedal only. Glocken, celesta, xylophone footage `"4"`, bells `"8"`.
- [ ] **Step 2:** Tests: a pedal keyboard offers orage, grancassa, bells, zimbelstern and no glocken; a manual offers zimbelstern, glocken, celesta, xylophone, bells; `ensure_aux` is idempotent and drops keys of removed keyboards; `set_aux_enabled` notifies once, not under a General override; `state.voice(257).footage == "8"`.
- [ ] **Step 3:** Run, see them fail; implement; run `python -m pytest tests/test_aux_model.py tests/sound/test_section_catalogue.py tests/test_stage_import.py -q`; all pass.
- [ ] **Step 4:** Commit `feat: contract of the Floating Division and accessories`.

---

## Session A: engine

### Task 2: Native support

**Files:** Modify `native/organ_engine/src/{params.rs,voice_limit.rs,engine.rs,py.rs,lib.rs}`, create `src/pcm.rs`; modify `sound/native.py`, `sound/native_mixer.py`, `sound/sources.py`. Test: crate tests, `tests/sound/test_engine_pcm.py`.

**Interfaces:** Produces `Engine.add_pcm(samples: np.ndarray[f32], rate: float, loop: bool, release_ms: float | None, voice: int) -> source_id` (`None` = rings out on release), built in every feature set; a `PcmData` layer type in `sources.py` that `NativeMixer` uploads. `MAX_PARAM_BLOCKS = 272`; voice numbers >= 256 are not counted by `VoiceLedger`; `API_VERSION` 14.

- [ ] Tests (crate): `ledger_ignores_fixed_voices` (with the ledger full, voice 256 is still allowed and does not use a place); `pcm_rings_out_after_release`; `pcm_fades_when_release_is_set`; `pcm_loops`; `param_block_271_is_accepted`.
- [ ] Test (Python): a built engine with `voice_limit` full accepts `add_pcm(..., voice=261)`; non-finite or empty samples raise `ValueError`.
- [ ] Implement; `render` still never allocates. `cargo test --manifest-path native/organ_engine/Cargo.toml`, `python tools/build_engine.py`, `python -m pytest tests/sound -q`, and a synth-only feature build passes. Commit.

### Task 3: The section in the core

**Files:** Create `sound/section_core.py`; modify `sound/core.py`, `sound/process.py`. Test `tests/sound/test_section_core.py`.

**Interfaces:** Consumes Task 1 protocol. Fixed voices arrive as ordinary `VoiceAdded/Changed` (ids 256+). Mixer keys `("floating", voice_id, pitch)`, except Orage, which uses the pedal keyboard's bus (the keyboard whose placement is `pedal`). The bus `"floating"` has `Placement("center", "top", "far", False)`.

Rules: pitch = `fold` if set, else `note + feed.shift`, for notes in `feed.low..feed.high`; wanted pitches = union over all feeds of the unison notes held on their channel; a drone wants `drone_notes` whenever it has a feed. A pitch already sounding is not struck again. `ReleaseAll` clears unison holds.

- [ ] Tests: `test_two_keyboards_one_note_sounds_once_until_both_release`; `test_switch_off_while_held_stops_the_note`; `test_pedal_bells_key_40_sounds_52_once_with_manual_52`; `test_grancassa_any_key_of_the_lowest_octave_and_none_above`; `test_orage_sounds_three_pipes_with_no_key`; `test_release_all_keeps_drones`; `test_keyboard_events_alone_do_not_play_fixed_voices`; `test_sample_rate_change_restores_drones_and_held_notes`; `test_synth_only_edition_builds_fixed_voices`.
- [ ] Implement; `python -m pytest tests/sound -q`. Commit.

### Task 4: Percussion and Zimbelstern

**Files:** Create `sound/percussion.py` (numpy), `tools/dev/render_section.py`; modify `sound/synth_part.py`, `tools/stage.py`. Test `tests/sound/test_percussion.py`.

**Interfaces:** `make_percussion(voice_id, sample_rate, tuning) -> object with pipe(note)` returning a pipe whose `layers()` yield `PcmData`. Deterministic (seeded). Struck sounds are built from decaying partials (bar ratios for xylophone and glocken, tubular-bell ratios for bells, a noise burst over a low drum mode for grancassa); Zimbelstern is a looped, seamless random pattern of small bells, at least 6 s long.

- [ ] Tests: glocken note 60 has its strongest partial within 1% of the key frequency x 2 (4'); bells of note 60 within 1% of its strike note; xylophone decays 40 dB in under 1.5 s, glocken takes over 1.5 s; grancassa's energy is mostly below 200 Hz; every buffer is finite with peak <= 1; Zimbelstern's loop seam has no jump larger than its largest inner sample step; celesta has a release, glocken does not.
- [ ] Implement; render each with `python -m tools.dev.render_section` into `renders/`. Commit.

### Task 5: Chamades and Tubas

**Files:** Modify `sound/synth/presets.py`, `sound/synth/voicing.py`, `sound/section_core.py` (gain). Test `tests/sound/test_high_pressure.py`.

**Interfaces:** Preset families `Chamade` (bright, aggressive) and `Tuba` (darker, broad), matched by those names; per-stop gain for fixed reeds.

- [ ] Tests, rendered through the core: a C major chord on Chamade 8' and on Tuba 8' is each >= the RMS (pre-limiter) of the same chord on every voice of `organizer/assets/instruments/large.json` (read the JSON in the test; `sound` code does not); Chamade's spectral centroid is above Tuba's; no non-finite samples with all five stops and ten keys, and the output peak stays <= 1.
- [ ] Implement, tune, render WAVs for the owner. Commit.

---

## Session B: registration and MIDI

### Task 6: Unison notes

**Files:** Modify `midi/couplers.py`, `midi/driver.py`, `midi/recorder.py`, `organizer/services/midi_recording.py`. Test `tests/test_unison_notes.py`.

**Interfaces:** `MidiDriver.add_unison_note_listener(listener(channel 1..16, note, on)) -> remover`. Reported: own notes (when not coupling, or when the channel's own unison route exists), routes with shift 0, bass/melody routes with shift 0, after transpose and Sostenuto; held counts like `_note_holds`, so retargets report differences. Takes store unison events as polyphonic pressure (`0xA0 | ch`, note, 127 or 0); playback hands them to the unison listeners and never sends them out.

- [ ] Tests: a 4' octave coupler adds nothing; a II/I unison coupler adds the note on II; own unison off (a route I->II present, no I->I) reports only II; removing a coupler while held reports the Off; transposer shifts; a recorded take replayed reports the same unison events and sends no `0xA0` to any port.
- [ ] Implement, run `python -m pytest tests/test_router.py tests/test_unison_notes.py tests/test_sostenuto.py -q` and the recording tests. Commit.

### Task 7: Stored registration

**Files:** Modify `organizer/models/{organ_objects.py,serialization.py}`, `services/organ_components/{generals,crescendo,combinations,panic,keyboards,profiles,section_switches}.py`, `services/{organ_service.py,profile_store.py,profile_validation.py,combination_controller.py}`. Test `tests/test_aux_registration.py`.

**Interfaces:** `RegisterGeneral.aux_states`, `CrescendoStage.aux_actions`, `CombinationPreset.aux_states`, `Divisional.aux_states` (the keyboard's `acc:` keys only), all `dict[str, bool]`; `OrganService.set_general_aux_state(general_id, key, enabled)`; `set_crescendo_route(stage, "aux", key, state)`. Saved only when on; `ProfileStore.VERSION = 15`; fixed voices save only non-default `synth`, `sample`, `width`.

Follow `tremolo_states` / `tremolo_actions` at every place they appear (`git grep -n tremolo organizer`). Pistons and RV leave aux registers to the hand.

- [ ] Tests: General, stage (with the cascade), combination and divisional round-trips; a piston and RV change nothing aux; Cancel, Reset, Panic switch all off; save/load round-trip and a version-14 profile loads all off; removing a keyboard drops its keys everywhere; a divisional never stores `couple:`.
- [ ] Implement, `python -m pytest -q -k "general or crescendo or combination or profile or aux or panic"`. Commit.

### Task 8: MIDI assignments

**Files:** Modify `services/organ_components/midi_assignments.py`, `services/midi_components/{assignments.py,switch_output.py}`, `services/midi_service.py`. Test `tests/test_aux_midi.py`.

**Interfaces:** control id `midi_control_id("aux", key)`; same paths as `tremolo:` (Note On/Off toggles, unconfirmed lamp feedback, host echo absorbed, sent once at startup).

- [ ] Tests mirror the tremolo assignment tests for one accessory and one floating coupler; an unassigned aux register sends nothing to the host.
- [ ] Implement, run, commit.

### Task 9: Engine sync

**Files:** Modify `services/sound_service.py`. Test `tests/test_sound_section_sync.py`.

**Interfaces:** `_snapshot` includes `state.fixed_voices` (synthesized when they have no sample, in either mode); `_section() -> tuple[SectionEntry, ...]` from effective aux states: a stop that is on gets one feed per coupled keyboard; an accessory gets one feed per keyboard that has it on, with that keyboard's channel, range and pedal shift. `sync()` sends `SectionChanged` on difference; `FullSync.section`; the unison listener sends `UnisonNote` like the note tap. `OrganService.aux_available(key) -> bool` follows the registers rule: false when mode is off or the edition has no engine.

- [ ] Tests with the fake process: feeds for a pedal bells switch are `(channel, 36, 67, 12)`; a stop coupled to nothing has no entry; a stop that is off has none; Drone accessory feeds exist with no keys; FullSync carries fixed voices and section; unison events are forwarded only when ready.
- [ ] Implement, run, commit.

---

## Session C: interface

### Task 10: Console

**Files:** Modify `organizer/ui/widgets/console_view.py`, `ui/console_layout.py`, `ui/panels/console_panel.py`, `ui/console_split.py` (only if needed). Test `tests/test_console_floating.py`.

**Interfaces:** Consumes `aux_*`, `keys_for`, `aux_menu.attach_aux_menu` (call it on every aux toggle). Widgets: group `console-floating` (main Console only) with `console-stop-<voice_id>` and `console-couple-<keyboard_id>`; `console-acc-<name>-<keyboard_id>` in `console-accessoires-<keyboard_id>` after the Tremolo. Titles: "Floating Division", "Couple to".

- [ ] Tests: the panel and its eight-or-so tiles exist; clicking toggles the model; General lamps and Crescendo marks follow as for Tremolo; pedal shows no Glocken; unavailable tiles read "(Unavailable)"; the panel is absent from the second window and in a controller-only edition; `fit` still returns a size at 1280x720 with three keyboards.
- [ ] Implement, run the Console tests, commit.

### Task 11: Registers and matrices

**Files:** Modify `ui/panels/{voices_panel.py,generals_panel.py,crescendo_panel.py,keyboards_panel.py}`, `ui/widgets/{generals_matrix.py,crescendo_matrix.py}`, `ui/render_scope.py` users, `ui/main_window.py`. Test `tests/test_aux_panels.py`, `tests/test_refresh_scopes.py`.

**Interfaces:** Registers: each keyboard's "Accessoires" lists `aux-<key>` checkboxes; a "Floating Division" card has stops and couplers; matrices get "Accessoires" rows per keyboard and a "Floating Division" section; MIDI assignment is offered on each, as for Tremolo.

- [ ] Tests: toggle, General cell, Crescendo cell and refresh scopes for one stop, one coupler, one accessory.
- [ ] Implement, run, commit.

---

## Session D: samples for the section

### Task 12: Sample store and playback

**Files:** Create `voicelib/percussion.py` (numpy-free store), `sound/section_samples.py`; modify `organizer/models/aux_registers.py`, `organ_components/section_switches.py`, `services/{sound_service.py,profile_store.py,profile_validation.py}`, `sound/{protocol.py,section_core.py}`. Test `tests/voicelib/test_percussion_store.py`, `tests/sound/test_section_samples.py`.

**Interfaces:** `PercussionStore(library_root).import_files(accessory_name, paths) -> set_id` copies WAVs into `<library>/percussion/<set_id>/` named `<midi note>.wav` (one `loop.wav` / `hit.wav` for Zimbelstern / Grancassa; Orage `36.wav`..`38.wav`); notes come from file names (`60`, `c1`, `C4`-style rejected with a message naming the file). `OrganService.set_accessory_sample(name, ref: SampleVoiceRef | str | None)`: a library voice or a percussion set id, saved in the profile. In Sampler mode an accessory without one is silent and `aux_available` is false; in Synth mode refs are ignored and kept. Missing notes use the nearest given note, resampled. Floating stops keep the ordinary voice sample path.

- [ ] Tests: import and round-trip; a path outside the library, a non-WAV, an empty file and a file over 50 MB are refused with a message; nearest-note pitch is right within 1%; a set deleted from disk gives silence and "(Unavailable)", no exception; sources are never written.
- [ ] Implement, run, commit.

### Task 13: Choosing samples

**Files:** Modify `ui/panels/aux_menu.py`; create `ui/dialogs/aux_sample_dialog.py`. Test `tests/test_aux_sample_dialog.py`.

**Interfaces:** `attach_aux_menu` gives an `aux-menu` with "Assign MIDI...", "Samples..." (Sampler mode, accessories) and, for floating stops, "Parameters..." and "Sample voice..." through the existing voice menu actions. `AuxSampleDialog` (a `BaseDialog`): choose a library voice or WAV files, or remove; errors through `ui/dialogs/messages.py`.

- [ ] Tests: menu items per mode and kind; choosing files stores a set id; a refused file shows its message and stores nothing.
- [ ] Implement, run `tests/test_dialogs.py tests/test_safe_inputs.py` too, commit.

---

### Task 14: Integration (planning session)

- [ ] Merge the branches of each wave; resolve conflicts; `python tools/build_engine.py`, `cargo test`, full `python -m pytest`.
- [ ] End-to-end test `tests/test_section_end_to_end.py`: a key on I with II/I and a floating coupler on II yields a `UnisonNote` and a `SectionChanged` that sound one pipe in the real core.
- [ ] `CLAUDE.md`, `sound/README.md`: the section, aux registers, API 14, profile 15.
- [ ] Final review of the whole branch by a fresh reviewer; one fix pass; then superpowers:finishing-a-development-branch.
