# Pedal Volume, Auto Width, Treble Control, Spectrum and Meters Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Smooth, adjustable treble; a pedal volume; one-button spatial widths; a live spectrum and L/R meters on the Engine tab.

**Architecture:** New sound settings travel in `SettingsChanged`. Auto width is a pure function in the app. The treble filter and the analysis taps are in the Rust engine; the FFT runs in the sound process; the app only paints numbers.

**Tech Stack:** Python 3.11+, PySide6, numpy (sound process only), Rust (`native/organ_engine`, PyO3).

**Spec:** `docs/superpowers/specs/2027-01-01-engine-tone-meters-design.md`

## Global Constraints

- The app process never imports numpy or `organ_engine` (`tests/test_sound_entry.py`). `sound/` imports nothing from `organizer`/`midi`.
- Rust `Engine::render` never allocates, frees or takes a blocking lock. A boundary change bumps `API_VERSION` (Rust) and `REQUIRED_API_VERSION` (`sound/native.py`) together; rebuild with `python tools/build_engine.py`.
- New settings, with clamps: `pedal_volume_db` 0.0 (-12..12), `high_note_db` 2.0 (0..6), `treble_hz` 3000 (1000..10000), `treble_cut_db` 6.0 (0..18). Stored in `SoundSettings`; `SettingsChanged` gets the same four fields with these defaults.
- UI: `SafeSlider`/`SafeComboBox` only, theme colours only, no `QMessageBox`.
- Every pytest run: `python -m pytest <targets> -q > build/test.log 2>&1` in the background (delete the old log first) plus `python -m tools.dev.test_progress`. Full runs: `--ignore=tests/voicelib/test_real_sets.py --ignore=tests/sound/test_sampler_real_sets.py`. Stop the pytest process if it printed its summary and did not exit.
- Work in a worktree on branch `feature/engine-tone-meters` (build the engine there first). Stage only named files. Every edition must still pass `tests/test_stage.py` and `tests/test_stage_import.py`.
- The user manual is not updated.

## Review Focus

- A settings file from before this change, or with text or NaN in the new keys: defaults apply, nothing is lost (Task 1).
- Dragging a slider with keys held: no restart or click for pedal and treble; one file write, on release (Tasks 1, 4).
- Switching Synthesizer → Sampler: the treble filter is off for recordings, and back on when returning (Task 4).
- Engine tab left, closed window, or engine restarted while it is open: analysis stops, and resumes after a restart (Tasks 5, 6).
- Silence and no audio device: the spectrum and meters fall to the floor, with no `-inf`, NaN or frozen last picture (Tasks 5, 6).

---

### Task 1: Pedal volume

**Files:** Modify `sound/settings.py`, `sound/protocol.py`, `sound/core.py` (`_settings_changed`, `_cues`), `sound/process.py` (initial `SettingsChanged`), `organizer/services/sound_service.py`, `organizer/ui/panels/engine_panel.py`. Test `tests/sound/test_settings.py`, `tests/sound/test_core.py` (or the core test file that covers placement), `tests/test_engine_panel.py`.

**Interfaces (Produces):**
- the four `SoundSettings` fields and `SettingsChanged` fields (all added here, used by Tasks 3 and 4);
- `SoundService.preview_settings(settings: SoundSettings) -> None`: sends to the engine without saving; `apply_settings` saves and sends when any of the four changed.

- [ ] **Step 1: Failing tests**
  - `test_new_sound_settings_default_and_clamp`: an old file loads `0.0, 2.0, 3000, 6.0`; `{"pedal_volume_db": 99, "treble_hz": "x", "treble_cut_db": NaN}` loads `12.0, 3000, 6.0`.
  - `test_pedal_volume_scales_only_the_pedal_bus`: after `SettingsChanged(48000, 2048, 0.8, pedal_volume_db=-6.0)` the pedal keyboard's bus gain is `10 ** (-6 / 20)` times its gain before; a manual's is unchanged; a held pedal note is not restarted.
  - `test_pedal_slider`: `engine-pedal-volume` has range -24..24 (half dB); moving it while down sends but does not save; release saves `pedal_volume_db`.
- [ ] **Step 2:** Run them; expected FAIL.
- [ ] **Step 3:** Implement. `_cues` multiplies `BusCues.gain` for a placement with `pedal=True`; `_settings_changed` re-applies placements when the value changed. Label "Pedal volume:" under Master volume, value shown as `+0.0 dB`.
- [ ] **Step 4:** Run; expected PASS.
- [ ] **Step 5:** Commit `feat(engine): pedal volume`.

---

### Task 2: Auto width

**Files:** Create `organizer/services/auto_width.py`; modify `organizer/services/organ_service.py`, `organizer/services/organ_components/voices.py`, `organizer/ui/panels/voices_panel.py`. Test `tests/test_auto_width.py`.

**Interfaces (Produces):** `auto_widths(state: OrganState) -> dict[int, int]`; `OrganService.auto_width() -> None` (sets all, one deferred save).

Rules: `width = round(20 * log2(8 / footage_value(voice.footage))) + family`, footage term 0 without footage; family: flute -10, principal 0, string 10, reed 0, mixture 10. Voices of one keyboard with equal values, in `voice_sort_key` order, get offsets `0, +4, -4, +8, -8, ...`; a voice on several keyboards is placed with the first; noise voices (`noise_role`) keep their width; clamp -100..100.

- [ ] **Step 1: Failing tests**
  - `test_footage_and_family`: principal 8 → 0, flute 8 → -10, string 8 → 10, principal 16 → -20, 4 → 20, 2 → 40, 1 → 60.
  - `test_equal_widths_are_spread`: three principals 8' on one keyboard → `{0, 4, -4}`.
  - `test_noise_voice_untouched`, `test_same_result_twice`.
  - `test_auto_width_button`: clicking `voices-auto-width` on Registers sets the model and the `voice-width-<id>` sliders.
- [ ] **Step 2:** Run; expected FAIL.
- [ ] **Step 3:** Implement. Button "Auto width" above the keyboard groups, shown when the width sliders are; the handler uses `_perform` and refreshes Registers.
- [ ] **Step 4:** Run; expected PASS.
- [ ] **Step 5:** Commit `feat(registers): auto width`.

---

### Task 3: Softer, adjustable high-note loudness

**Files:** Modify `sound/synth/balance.py`, `sound/synth/pipe.py`, `sound/core.py`, `organizer/ui/panels/engine_panel.py`. Test `tests/sound/test_synth_balance.py`, core tests, `tests/test_engine_panel.py`.

**Interfaces (Produces):** `balance.level_db(f0: float) -> float` uses the current slope; `balance.set_high_note_db(db_per_octave: float) -> None`; `harmonic_db` and `HARMONIC_*` are removed (Task 4 replaces them).

Curve, with `x = log2(f0 / 261.63)`, `W = 0.5`: `level_db = -slope * W * log2(1 + 2 ** (x / W))`, default slope 2.0.

- [ ] **Step 1: Failing tests** (replace the old balance assertions)
  - `test_level_is_smooth`: `level_db(261.63) == approx(-1.0)`; `level_db(2093.04) == approx(-6.0, abs=0.05)`; `level_db(32.7) > -0.05`; on 1/12-octave steps from 100 to 4000 Hz the second difference stays below 0.05 dB.
  - `test_slope_setting`: after `set_high_note_db(0)`, `level_db(4000) == 0`.
  - `test_new_slope_rebuilds_pipes`: core: a `SettingsChanged` with another `high_note_db` removes the sources and restarts held notes (as `TuningChanged` does); the same value does not.
  - `test_high_notes_slider`: `engine-high-notes` 0..60 (tenths), applies only on release.
- [ ] **Step 2:** Run; expected FAIL.
- [ ] **Step 3:** Implement. `rebase` and the fit process use the default slope, so a fit does not depend on the slider. Label "High notes:", value `-2.0 dB/oct`.
- [ ] **Step 4:** Run `tests/sound` and `tests/test_engine_panel.py`; update other expectations that only encoded the old balance, and list them in the commit message.
- [ ] **Step 5:** Commit `feat(synth): smooth, adjustable high-note level`.

---

### Task 4: Live treble filter

**Files:** Create `sound/treble.py`; modify `native/organ_engine/src/{shelf.rs,engine.rs,command.rs,py.rs}`, `sound/native.py`, `sound/native_mixer.py`, `sound/core.py`, the fakes in `tests/sound`, `organizer/ui/panels/engine_panel.py`. Test Rust tests in `engine.rs`/`shelf.rs`, `tests/sound/test_treble.py`, core and panel tests.

**Interfaces (Produces):**
- Rust `Engine::set_treble(hz: f32, cut_db: f32)` (non-finite ignored; clamps as in Global Constraints), Python `Engine.set_treble`, `API_VERSION` 15.
- `NativeMixer.set_treble(hz: float, cut_db: float)`.
- `sound.treble.response_db(freq: float, hz: float, cut_db: float, sample_rate: int) -> float` (numpy-free, the same RBJ coefficients, slope 0.5), used by Task 6.

A high shelf of slope 0.5, gain `-cut_db`, smoothed like the bus shelves; one instance on the summed buses and one on the reverb send, before the reverb. `Shelf` gets a slope and a settable frequency; the bus shelves keep slope 1. Cut 0 bypasses.

- [ ] **Step 1: Failing tests**
  - Rust `treble_cut_is_gentle`: at 3000 Hz, cut 12: 200 Hz within 0.5 dB of 0, 3000 Hz within 0.7 of -6, 16000 Hz within 1.5 of -12; cut 0 leaves samples bit-identical.
  - `test_response_matches_engine`: rendered level change of a sine at 500, 3000 and 10000 Hz differs from `response_db` by under 0.5 dB.
  - `test_filter_off_in_sampler_mode`: core sends `set_treble(3000, 0.0)` in sampler mode, `(3000, 6.0)` after returning to synth.
  - `test_new_mixer_gets_treble` (sample-rate change, FullSync).
  - `test_treble_sliders`: `engine-treble-hz` (logarithmic 1000..10000) and `engine-treble-cut` (0..36, half dB) preview while dragged, save on release.
- [ ] **Step 2:** `cargo test --manifest-path native/organ_engine/Cargo.toml` and pytest; expected FAIL.
- [ ] **Step 3:** Implement; rebuild the engine. Labels "Treble frequency:" (`3.0 kHz`) and "Treble cut:" (`6.0 dB`).
- [ ] **Step 4:** Both test commands; expected PASS.
- [ ] **Step 5:** Commit `feat(engine): live treble filter`.

---

### Task 5: Analysis taps in the sound process

**Files:** Modify `native/organ_engine/src/{engine.rs,py.rs}`, `sound/native.py`, `sound/protocol.py`, `sound/process.py`; create `sound/spectrum.py`. Test Rust tests, `tests/sound/test_spectrum.py`, process tests.

**Interfaces (Produces):**
- Rust `Engine::set_tap(on: bool)`, `Engine::read_tap(out: &mut [f32]) -> usize`: frames of `[dry mono, wet mono, out left, out right]`, through a preallocated lock-free ring (full ring drops new frames); `API_VERSION` 16. Dry = buses after the treble filter and the Dry gain; wet = reverb after Room; left/right = after master, before the limiter.
- `spectrum.BANDS = 96`, `FLOOR_DB = -90.0`, `FFT_SIZE = 4096`, `band_frequencies() -> tuple[float, ...]` (logarithmic 30..16000), `class Analyzer(sample_rate)`: `push(frames: ndarray[n, 4])`, `bands(column: int) -> tuple[float, ...]` (Hann; a full-scale sine reads 0 dB), `peaks() -> tuple[float, float]` (linear, since the last call).
- `protocol.AnalysisWatch(on: bool, wet: bool)` (app → engine); `protocol.Analysis(dry: tuple[float, ...], wet: tuple[float, ...], left: float, right: float)` (engine → app), every 0.05 s while on; `wet` is `()` unless asked.

- [ ] **Step 1: Failing tests**
  - Rust: `tap_off_delivers_nothing`, `tap_separates_dry_and_wet` (no reverb: wet all 0), `full_ring_does_not_block`.
  - `test_sine_peaks_in_its_band` (1000 Hz, amplitude 1: highest band holds 1000 Hz, within 1.5 dB of 0), `test_silence_is_the_floor` (all -90.0, finite).
  - `test_process_sends_analysis_only_while_watched`; `test_no_stream_sends_floor` (with no open stream the values are the floor and zero peaks).
- [ ] **Step 2:** Run; expected FAIL.
- [ ] **Step 3:** Implement; the main thread of the process reads the tap and analyses, never the callback.
- [ ] **Step 4:** Run cargo tests and `tests/sound`; expected PASS.
- [ ] **Step 5:** Commit `feat(engine): dry, wet and stereo taps`.

---

### Task 6: Spectrum, meters and the dB volume slider

**Files:** Create `organizer/ui/widgets/spectrum_view.py`, `organizer/ui/widgets/stereo_meter.py`; modify `organizer/services/sound_service.py`, `organizer/ui/panels/engine_panel.py`, the theme JSON files only if a colour role is missing, `CLAUDE.md`, `sound/README.md`. Test `tests/test_engine_panel.py`, `tests/test_spectrum_view.py`.

**Interfaces:**
- Consumes: `Analysis`, `AnalysisWatch`, `spectrum.band_frequencies` (copy the two constants into a numpy-free place, `sound/treble.py`, and have `spectrum.py` import them), `treble.response_db`.
- Produces: `SoundService.watch_analysis(on: bool, wet: bool)` (remembered and resent after `Ready`), signal `analysis(object)`.

Layout: on the Engine tab a "Output" block: `SpectrumView` (`engine-spectrum`, dry line, optional wet line, filter curve, frequency labels 100/1k/10k, dB -90..0), checkbox `engine-spectrum-wet` "Wet", and beside the master slider a `StereoMeter` (`engine-meter`, bars L and R, -60..0 dB). The master slider becomes dB: positions -120..0 in half dB, the minimum is mute (`master_volume` 0), otherwise `master_volume = 10 ** (dB / 20)`.

- [ ] **Step 1: Failing tests**
  - `test_watch_follows_tab_visibility`: on when the Engine tab is shown, off when left and on window close; resent after an engine restart.
  - `test_wet_checkbox_adds_second_line`: `view.lines()` is `("dry",)` or `("dry", "wet")`.
  - `test_filter_curve_follows_sliders` (and is flat in sampler mode).
  - `test_meter_floor_and_levels`: `set_levels(0.0, 0.5)` → `(-60.0, approx(-6.02))`; engine stopped → both at the floor, lines empty.
  - `test_master_slider_in_db`: stored 0.8 shows -2.0; minimum stores 0.0; opening the tab does not rewrite the stored value.
  - The menu-bar meter tests stay unchanged.
- [ ] **Step 2:** Run; expected FAIL.
- [ ] **Step 3:** Implement; document the new settings, messages and taps in `CLAUDE.md` and `sound/README.md`.
- [ ] **Step 4:** Full test run; expected PASS.
- [ ] **Step 5:** Commit `feat(engine tab): spectrum and stereo meters`.
