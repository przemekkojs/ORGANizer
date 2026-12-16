# Organ Engine Plan 5: Import UI and Profile Creation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

> **Process (mandatory):** read `docs/superpowers/plans/2026-12-15-engine-process.md` first: models, a commit, push and summary after every task, a pull request at the end, short messages.

**Goal:** Turn the disabled "Create from samples" and "Import library" buttons into a working flow. The user picks a source (the installed Hauptwerk folder first), sees an editable preview of the voices with disk and RAM estimates, imports into the voice library with progress and cancel, reads a report, and with "Create from samples" gets a new Sampler profile whose keyboards have no MIDI devices yet, followed by a prompt to assign them.

**Architecture:** The whole Hauptwerk pipeline of plan 3 (`voicelib`: definition parsing, WAV headers, pitch measurement with numpy, copying) runs in a separate **import worker process** (`multiprocessing` spawn, target `voicelib.worker.run`, the same pattern as `sound.entry.run`). The app process talks to it through two one-way pipes with small picklable messages (`voicelib/worker_protocol.py`) and never imports numpy. The worker keeps the heavy `ImportPreview` and sends the app a `PreviewSummary`. A reader thread in the worker turns `Cancel` into `CancelToken.cancel()`. If the worker does not answer within a grace period, the app terminates it and repairs the library from what it knows. On the app side, a Qt `ImportSession` polls the pipe, and Qt-free modules turn a finished import into an `InstrumentPlan`, which `OrganService.create_profile_from_plan` builds through the existing managers. The model learns "no device yet" (`UNASSIGNED_DEVICE = ""`) for keyboards and swells.

**Tech Stack:** Python 3.11+, PySide6, `multiprocessing` (spawn), `voicelib` (plan 3), psutil (already used by `ui/meters.py`), pytest.

**Spec:** `docs/superpowers/specs/2026-12-15-organ-engine-design.md` (Polish): section 5 (import, "Create from samples", "Import library", limits), section 4 (library, re-import "zastąp"/"dodaj jako nową wersję", deleting warns about profiles), section 7 (the per-voice compass checkbox, made effective by plan 6), section 10 (UI), section 11. It builds on the "Interfaces for later plans" of plans 2, 3 and 4 (`docs/superpowers/plans/2026-12-15-engine-{2-expression,3-library-import,4-sampler}.md`). Plans 2, 3 and 4 must be merged first.

## Global Constraints

- **Qt tests without pytest-qt.** The repo has no pytest-qt and this plan must not add it. A `qtbot` parameter in a test signature below is shorthand: write the test without it, create the application with `tests.fakes.qt_app()`, wait for signals with `tests.fakes.wait_until(predicate, timeout)` (it pumps `QCoreApplication.processEvents()`), and close/`deleteLater` widgets in the test.
- Python 3.11+, Windows 10. `midi/`, `sound/` and `voicelib/` stay Qt-free; `voicelib/` imports nothing from `organizer`, `midi` or `sound` (spec 5: "Biblioteki zewnętrzne i importer nie zależą od Qt").
- **The app process never imports numpy, numba or `organ_engine`** (CLAUDE.md, `tests/test_sound_entry.py`). Every `voicelib` call that may touch numpy (`run_import`'s pitch phase, `read_frames`, plan 6 DSP) runs only in the import worker process.
- Sources: first the installed Hauptwerk folder (`OrganDefinitions/` + `OrganInstallationPackages/`); archives come with plan 9 (spec 5). Never write into a source folder.
- Preview before import: voices checked by default except noise-looking ones, type/footage editable, microphone perspective (default front), compass extension per voice, disk and RAM estimates (spec 5).
- Unreadable/missing files are skipped and reported; a cancelled import leaves no garbage; free disk space is checked before starting (spec 5).
- "Create from samples" creates keyboards with no MIDI devices, then asks the user to assign devices; without them the instrument is silent. Voices: type and footage guessed from names, `anches` from "Anches" divisions; swells from the definition (division is not keyboard); one Tremolo per keyboard as today, with the definition's tremulant rate as its default rate; couplers are not transferred (the default unison coupler works as today). Limits 6 keyboards / 256 voices: excess is reported (spec 5).
- Library folder: the existing Preferences setting `UiSettings.library_path` / `UiSettings.library_directory` (commit aa23577). Plan 3's suggestion of a new key `library_root` is superseded; no new key is added for it. RAM limit: the existing `UiSettings.memory_limit_percent`.
- Profile mode of a created profile: Sampler (spec 5, plan 4). All dialogs are `BaseDialog` subclasses; no `QMessageBox`/`QInputDialog` (`tests/test_dialogs.py`); colours only through theme roles (existing roles: `warning`, `info`, `error`, `success`, `text_secondary`, `disabled_text`).
- Known failures on the base commit (from plan 1): `tests/test_engine_benchmark.py::test_no_loss_at_1000_msgs_per_second_mixed`, `tests/test_engine_benchmark.py::test_keyboard_path_p99_under_2ms`, `tests/test_theme_integration.py::test_full_window_builds_with_stylesheet_applied`. Every task's gate is "no failures except these three". This plan adds no tab.

## Review Focus

1. **The user cancels while the worker is stuck** (a 20 MB definition being parsed, a slow network drive, a crash). The dialog must close within the grace period, the worker must be gone, and the library must hold no `.tmp-*` folder and, for "replace", still hold the old import. Pinned by Task 4 `test_unresponsive_worker_is_killed_and_library_repaired` and `test_kill_during_replace_restores_the_old_folder`.
2. **The worker process dies** (out of memory, killed by antivirus) during preview or import. The app shows an error, never hangs, and a new session works. Pinned by Task 4 `test_dead_worker_is_reported_once`.
3. **Two keyboards, an enclosure shared by two divisions, a tremulant that names no keyboard, more than 6 keyboards or 256 voices, a voice whose division no keyboard plays, or two "Pedal"-like keyboards.** Profile creation must still succeed (or be blocked with a clear message for the limits) and never half-create a profile. Pinned by Task 8 `test_shared_enclosure_goes_to_the_first_keyboard`, `test_second_pedal_becomes_a_manual`, `test_voice_without_keyboard_stays_library_only`, `test_failure_rolls_back_to_the_previous_profile` and Task 6 `test_limits_block_create_but_not_library_import`.
4. **A profile with unassigned keyboards and swells** is loaded, rescanned, edited, saved and exported. Nothing crashes, nothing tries to open a device named `""`, every unassigned keyboard keeps its own channel, and assigning a device later works even if that device already plays another keyboard. Pinned by Task 1 `test_unassigned_keyboards_get_distinct_channels`, `test_assign_device_to_unassigned_keyboard_takes_the_device_channel` and Task 1 `test_midi_service_ignores_unassigned_devices`.
5. **The app process imports numpy through a careless import** (`voicelib.pitch`, a type hint, plan 6). Pinned by Task 4 `test_app_process_stays_numpy_free_during_a_real_import` (a real spawned worker importing a generated set whose pitches must be measured).

---

## Decisions this plan makes

- **Worker process, not a thread.** Plan 3 runs `run_import` "on a worker thread", but its pitch phase imports numpy, which the app process must never do. The worker is spawned when the import dialog opens and shut down when it closes. Preview and import run in the same worker, which keeps the `ImportPreview` (with its `OrganStructure` and `WavInfo` maps, too large to send) between requests.
- **Requests carry a `request_id`.** Replies echo it; the app drops replies to superseded requests (for example a perspective change during a preview).
- **Cancellation:** the worker's reader thread handles `Cancel` at once (`CancelToken.cancel()`), so plan 3's `check()` calls end the job with `ImportCancelled` and the library unchanged. The app waits `CANCEL_GRACE_S = 15.0` for the matching `Cancelled`/`Failed`/`Done`. After that it terminates the process and repairs the library (`voicelib.worker_repair.repair_after_kill`). It removes `.tmp-*` folders that were not there when the import started, and when a "replace" import's folder is missing and exactly one new `.trash-*` folder exists, it renames that back. Plan 3 does not report its temp folder names; the "before" snapshot makes that unnecessary.
- **Unassigned device = `""`** (`UNASSIGNED_DEVICE` in `organizer/models/organ_objects.py`). `device_id` stays `str`, so no call site changes type. Serialization accepts `""` for keyboards and swells (other controllers keep requiring a device). An unassigned keyboard still gets its own channel from `DEVICE_LOGICAL_CHANNELS`, so the engine's per-channel keyboard map and a later assignment keep working. Assigning a device that already plays another keyboard moves the keyboard to that device's channel (the existing "same device shares a channel" rule).
- **Profile version 5** (`ProfileStore.VERSION = 5`, `SUPPORTED_VERSIONS = (1, 2, 3, 4, 5)`): an older build would reject `"device_id": ""` with a confusing "Invalid device_id value"; with the bump it says "Unsupported profile version". `engine_mode_migration` accepts 5 and never downgrades. (Index conflict list: version numbers across plans.)
- **Tremolo rate from the definition:** `Tremolo.rate_hz: float | None` (persisted as `"rate_hz"` only when set, range 0.5..15 like `BUS_TREMOLO_RATE`). `KeyboardModulation` gains `tremolo_rate_hz: float | None = None` (plan 2 named this extension). Depth stays the plan 2 default: no verified depth field exists in the definitions (plan 3 marks them inferred).
- **Pedal detection:** a keyboard is "Pedal" when its name matches `ped|pédal|pedal|pedał|pedale` (casefold) or, failing that, it has at most 32 keys starting at note 36. Only the first such keyboard (by definition order) is Pedal; the rest are Manual (the model allows one Pedal).
- **Keyboards created:** only definition keyboards that carry at least one selected voice, Pedal first, then manuals in definition order (that order becomes the Console order). Names come from `KeyboardInfo.name`. Voices whose division no keyboard plays (`keyboard_id is None`) are imported into the library but not into the profile, and the report says so.
- **Swells:** one Swell controller per created keyboard that has an enclosure in `keyboard_enclosure`, named after the enclosure, `device_id = UNASSIGNED_DEVICE`, CC `11 + index` (placeholders the user changes when assigning), linked with `set_keyboard_swell`. An enclosure shared by several keyboards goes to the first one (swells are exclusive per keyboard); the report lists the others.
- **Tuning of a created profile:** temperament `"original"` and `tuning_a4 = round(source A4, 1)` when the source tuning is known and inside 380..480 Hz; otherwise `"original"` at 440.0. The new instrument then sounds as recorded (St. Maximin at 390 Hz in its meantone) without pitch-shifting every sample; the user can change both on the Engine tab. (Listed as a question for the user.)
- **Limits:** the preview blocks "Create" (not "Import") while more than 256 voices are selected or selected voices sit on more than 6 keyboards; the message names the counts. "Import library" has no limit.
- **Compass extension checkbox:** shown per voice from this plan on, default `not partial_compass`, sent to the worker as `RunImport.extend_compass`. It is enabled only when `voicelib.features.COMPASS_EXTENSION` is `True` (plan 6 sets it); until then the column is disabled with the tooltip "Arrives with compass extension." and the worker ignores the set.
- **Archives:** the source picker shows "ZIP archives..." only when `voicelib.features.ARCHIVES` is `True` (plan 9 sets it). This plan defines the source spec and the worker message that plan 9 fills in.

---

## File Structure

| File | Change |
|---|---|
| `organizer/models/organ_objects.py`, `organizer/models/serialization.py` | `UNASSIGNED_DEVICE`, keyboards/swells may be unassigned, `Tremolo.rate_hz` |
| `organizer/services/organ_components/keyboards.py` | unassigned keyboards: channel choice and validation |
| `organizer/services/midi_components/{channels,endpoints,scanner,organ_output}.py`, `organizer/services/midi_service.py` | skip `UNASSIGNED_DEVICE` |
| `organizer/services/profile_store.py`, `organizer/services/engine_mode_migration.py` | version 5 |
| `sound/protocol.py`, `sound/native_mixer.py`, `sound/core.py`, `organizer/services/sound_service.py` | tremolo rate per keyboard |
| `voicelib/features.py` | Create: `COMPASS_EXTENSION = False`, `ARCHIVES = False` |
| `voicelib/worker_protocol.py` | Create: messages, `PreviewSummary`, `VoiceRow`, `ImportedVoice`, `ReportSummary`, `ImportSourceSpec`, `summarize` |
| `voicelib/worker_session.py` | Create: `WorkerSession` (request loop, reader thread, cancel) |
| `voicelib/worker.py` | Create: light spawn target `run(inbox, outbox)` |
| `voicelib/worker_repair.py` | Create: `library_snapshot`, `repair_after_kill` |
| `organizer/services/import_session.py` | Create: `ImportSession` (Qt: spawn, poll, signals, cancel, kill, repair) |
| `organizer/services/import_sources.py` | Create: Hauptwerk folder detection (Qt-free) |
| `organizer/services/import_rules.py` | Create: preview editing rules, limits, totals text (Qt-free) |
| `organizer/services/instrument_builder.py` | Create: `InstrumentPlan`, `build_instrument_plan` (Qt-free) |
| `organizer/services/organ_components/instrument_import.py`, `organizer/services/organ_service.py` | Create/Modify: `create_profile_from_plan` |
| `organizer/ui/theming/settings.py` | `UiSettings.import_source_root` |
| `organizer/ui/dialogs/import_source_dialog.py`, `import_preview_dialog.py`, `import_progress_dialog.py`, `import_report_dialog.py`, `assign_devices_dialog.py`, `library_dialog.py` | Create |
| `organizer/ui/panels/import_flow.py` | Create: `ImportFlow` mixin on `MainWindow` |
| `organizer/ui/main_window.py`, `organizer/ui/panels/keyboards_panel.py`, `organizer/ui/panels/controllers_panel.py`, `organizer/styles/main.qss` | Modify |
| `tests/golden/profile_tree.json` | Regenerate (version 5) |
| `CLAUDE.md`, `README.md`, `voicelib/README.md` | Modify |

---

### Task 1: Unassigned keyboards and swells in the model; profile version 5

**Model:** implementer Sonnet 5.5 (medium); reviewer Sonnet 5.5 (medium). It loosens validation that the MIDI side relies on; a mistake shows up as a device named `""` being opened, or as two keyboards on one channel.

**Files:**
- Modify: `organizer/models/organ_objects.py`, `organizer/models/serialization.py`, `organizer/models/__init__.py` (re-export `UNASSIGNED_DEVICE`), `organizer/services/organ_components/keyboards.py`, `organizer/services/organ_components/controllers.py`, `organizer/services/organ_components/tremolos.py`, `organizer/services/organ_service.py`, `organizer/services/midi_components/channels.py`, `organizer/services/midi_components/endpoints.py`, `organizer/services/midi_components/scanner.py`, `organizer/services/midi_components/organ_output.py`, `organizer/services/midi_service.py`, `organizer/services/profile_store.py`, `organizer/services/engine_mode_migration.py`, `tests/test_profiles.py` (version 5), `tests/golden/profile_tree.json`
- Test: `tests/test_unassigned_devices.py`

**Interfaces:**
- Produces: `UNASSIGNED_DEVICE = ""`; `is_assigned(device_id: str) -> bool` (both in `organ_objects.py`).
- Produces: `Tremolo.rate_hz: float | None = None` (last field, persisted as `"rate_hz"` only when not `None`; loading clamps to `TREMOLO_RATE_RANGE = (0.5, 15.0)` and drops non-finite values); `OrganService.set_tremolo_rate(keyboard_id: str, rate_hz: float | None) -> None` (validates, saves, tells tremolo listeners so the engine resyncs).
- Produces: `OrganService.add_keyboard(name, keyboard_type, device_id, channel=None)` accepts `UNASSIGNED_DEVICE`. `OrganService.add_controller("Swell", name, UNASSIGNED_DEVICE, cc)` is allowed; `"Crescendo"` and `"Combinations"` still need a device.
- Produces: `ProfileStore.VERSION = 5`, `SUPPORTED_VERSIONS = (1, 2, 3, 4, 5)`; `engine_mode_migration` accepts `(1, 2, 3, 4, 5)` and never changes a file's version downwards.

Rules:
- `KeyboardManager.suggested_channel(device_id, excluding)` and `ChannelPlanner.suggested_channel`: the "same device shares its channel" shortcut applies only when `is_assigned(device_id)`; an unassigned keyboard always gets the first free channel (occupied = every other keyboard's channel, assigned or not, plus driver reservations for the planner).
- `_validate_channel_assignment(device_id, channel, excluding)`: the "same device must share a channel" check applies only when both device ids are assigned; channel uniqueness applies between every pair whose device ids differ or are both unassigned.
- `assign_keyboard(object_id, device_id, channel)` keeps refusing `UNASSIGNED_DEVICE` (unassigning is not a feature here).
- Every MIDI-side set of "assigned device ids" (`MidiService._assigned_device_ids`, `EndpointManager` line ~325, `DeviceScanner`, `ChannelPlanner._cc_controller_device_ids`, `OrganOutput` coupler routes) filters with `is_assigned`. `ensure_assigned_devices` never tries to open `""`.

- [ ] **Step 1: Write the failing tests** in `tests/test_unassigned_devices.py` (`OrganService(tmp_path / "organizer.json")`, `MidiService(organ, rtmidi_module=FakeRtMidi([...]))` from `tests.fakes`)

```python
def test_unassigned_keyboards_get_distinct_channels(tmp_path):
    # three add_keyboard(..., UNASSIGNED_DEVICE) -> channels 1, 2, 3; all device_id == ""
def test_unassigned_keyboard_round_trips_through_a_profile(tmp_path):
    # create_empty_profile, add unassigned keyboard + swell, save_profile, load_profile -> same device "" and channel
def test_assign_device_to_unassigned_keyboard_takes_the_device_channel(tmp_path):
    # keyboard A on "Keys" ch 1; unassigned B on ch 2; assign_keyboard(B, "Keys", suggested_channel("Keys", B)) -> B.channel == 1
def test_assigning_unassigned_device_is_refused(tmp_path):   # assign_keyboard(B, "", 3) -> ValueError
def test_crescendo_and_combinations_still_need_a_device(tmp_path)
def test_tremolo_rate_round_trip_and_clamp(tmp_path):
    # set_tremolo_rate(kb, 6.2) -> saved "rate_hz": 6.2; a file with 99 loads as 15.0, "x" or NaN loads as None; None writes no key
def test_midi_service_ignores_unassigned_devices(tmp_path):
    # profile with an unassigned keyboard and swell; start + rescan with FakeRtMidi(["Keys"]): no endpoint named "" opened, no error_occurred
def test_profile_version_is_5_and_older_versions_load(tmp_path)
def test_migration_accepts_v5_and_never_downgrades(tmp_path)
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_unassigned_devices.py -v`
Expected: FAIL (`ImportError: UNASSIGNED_DEVICE`).

- [ ] **Step 3: Implement** the rules above; update `tests/test_profiles.py` (version 5), then regenerate the golden snapshot: `$env:ORGANIZER_UPDATE_GOLDEN=1; python -m pytest tests/test_profile_golden.py; Remove-Item Env:ORGANIZER_UPDATE_GOLDEN`. Check with `git diff tests/golden` that only hashes and sizes changed, and say so in the task report.

- [ ] **Step 4: Run the full suite**

Run: `python -m pytest -q`
Expected: only the three known failures.

- [ ] **Step 5: Commit**

```bash
git add organizer tests
git commit -m "feat: keyboards and swells without a MIDI device; tremolo rate; profile version 5"
```

---

### Task 2: Tremolo rate reaches the engine

**Model:** implementer Sonnet 5.5 (medium); reviewer Sonnet 5.5 (medium). One optional field through an existing message path.

**Files:**
- Modify: `sound/protocol.py`, `sound/native_mixer.py`, `sound/core.py`, `organizer/services/sound_service.py`, `tests/sound/fakes.py` (`RecordingMixer.set_modulation` records the rate)
- Test: `tests/sound/test_native_mixer.py`, `tests/sound/test_core.py`, `tests/test_sound_service.py`

**Interfaces:**
- Consumes: plan 2 `KeyboardModulation`, `NativeMixer.set_modulation`, `DEFAULT_TREMOLO`, `BUS_TREMOLO_RATE`; Task 1 `Tremolo.rate_hz`.
- Produces: `KeyboardModulation.tremolo_rate_hz: float | None = None` (last field); `NativeMixer.set_modulation(keyboard_id, swell, tremolo, tremolo_rate_hz: float | None = None)` also sends `BUS_TREMOLO_RATE` = the given rate or `DEFAULT_TREMOLO.rate_hz`; `SoundService._modulation()` fills it from `state.tremolos[kb].rate_hz`; the core passes it through and counts a rate change as a modulation change.

- [ ] **Step 1: Write the failing tests**

```python
# tests/sound/test_native_mixer.py
def test_tremolo_rate_is_sent_with_the_modulation():   # set_modulation("SW", None, True, 6.5) -> (bus, BUS_TREMOLO_RATE, 6.5) recorded
def test_missing_rate_sends_the_default():             # None -> DEFAULT_TREMOLO.rate_hz
# tests/sound/test_core.py
def test_rate_only_change_is_a_modulation_change()
# tests/test_sound_service.py
def test_modulation_carries_the_keyboard_tremolo_rate(setup)  # rate_hz 6.2 -> KeyboardModulation(..., tremolo_rate_hz=6.2)
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/sound/test_native_mixer.py tests/sound/test_core.py tests/test_sound_service.py -q`
Expected: the new tests FAIL.

- [ ] **Step 3: Implement.** Construct `KeyboardModulation` with keywords everywhere (it has several defaulted trailing fields after plans 2 and 5).

- [ ] **Step 4: Run the full suite**

Run: `python -m pytest -q`
Expected: only the three known failures.

- [ ] **Step 5: Commit**

```bash
git add sound organizer tests
git commit -m "feat(sound): per-keyboard tremolo rate from the profile"
```

---

### Task 3: Import worker: protocol, session and spawn target

**Model:** implementer Sonnet 5.5 (medium); reviewer Sonnet 5.5 (medium). A request loop with a cancel thread around a pipeline that copies gigabytes; every exit path must answer exactly once and leave the library intact.

**Files:**
- Create: `voicelib/features.py`, `voicelib/worker_protocol.py`, `voicelib/worker_session.py`, `voicelib/worker.py`
- Modify: `tests/voicelib/test_imports.py` (add the four modules to the numpy-free import check)
- Test: `tests/voicelib/test_worker_session.py`

**Interfaces:**
- Consumes: plan 3 `SampleSetSource`, `scan_installation`, `build_preview`, `ImportPreview`, `run_import`, `ImportChoices`, `Library`, `CancelToken`, `ImportCancelled`, `InsufficientSpace`, `Progress`, `Problem`, `SourceTuning`, `KeyboardInfo`, `TremulantInfo`, `DefinitionEntry`.
- Produces (`voicelib/features.py`): `COMPASS_EXTENSION = False`, `ARCHIVES = False`.
- Produces (`voicelib/worker_protocol.py`, numpy-free, every class a frozen dataclass):

```python
@dataclass(frozen=True)
class ImportSourceSpec:
    kind: str                         # "installed" | "archives" (plan 9)
    root: str | None = None           # installed: HauptwerkSampleSetsAndComponents folder
    archives: tuple[str, ...] = ()    # plan 9
# app -> worker
@dataclass(frozen=True) class OpenSource: request_id: int; spec: ImportSourceSpec
@dataclass(frozen=True) class BuildPreview: request_id: int; definition: str; perspective: str | None; library_root: str
@dataclass(frozen=True) class Recompute: request_id: int; selected: frozenset[int]
@dataclass(frozen=True) class RunImport: request_id: int; choices: ImportChoices; library_root: str; extend_compass: frozenset[int]
@dataclass(frozen=True) class Cancel: request_id: int
@dataclass(frozen=True) class Shutdown: pass
# worker -> app
@dataclass(frozen=True) class SourceOpened: request_id: int; entries: tuple[DefinitionEntry, ...]
@dataclass(frozen=True) class ProgressReport: request_id: int; progress: Progress
@dataclass(frozen=True) class PreviewReady: request_id: int; summary: "PreviewSummary"
@dataclass(frozen=True) class TotalsReady: request_id: int; disk_bytes: int; ram_16: int; ram_24: int
@dataclass(frozen=True) class ImportDone: request_id: int; report: "ReportSummary"
@dataclass(frozen=True) class Cancelled: request_id: int
@dataclass(frozen=True) class Failed: request_id: int; kind: str; message: str   # kind: "space" | "source" | "error"
@dataclass(frozen=True)
class VoiceRow:                       # a VoicePreview without its file sets
    stop_id: int; name: str; raw_name: str; voice_type: str; footage: str | None; anches: bool
    selected: bool; noise: bool; keyboard_id: int | None; division: str; keys: tuple[int, ...]
    partial_compass: bool; layer_count: int; bytes_16: int; bytes_24: int; problems: tuple[Problem, ...]
@dataclass(frozen=True)
class PreviewSummary:
    definition: str; organ: str; organ_id: str; builder: str; supplier: str; version: str
    perspectives: tuple[str, ...]; perspective: str | None
    keyboards: tuple[KeyboardInfo, ...]; enclosures: tuple[tuple[int, str], ...]
    keyboard_enclosure: tuple[tuple[int, int], ...]; tremulants: tuple[TremulantInfo, ...]
    voices: tuple[VoiceRow, ...]; tuning: SourceTuning
    disk_bytes: int; ram_16: int; ram_24: int; problems: tuple[Problem, ...]
    existing_imports: tuple[tuple[str, str], ...]     # (folder, manifest.created) from Library.imports_of
@dataclass(frozen=True)
class ImportedVoice: stop_id: int; library_voice_id: str; rel_path: str; name: str; voice_type: str; footage: str | None; anches: bool
@dataclass(frozen=True)
class ReportSummary:
    folder: str; voices: tuple[ImportedVoice, ...]; copied_files: int; copied_bytes: int
    skipped: tuple[Problem, ...]; measured_layers: int; tuning: SourceTuning; replaced: str | None
    extension_notes: tuple[str, ...] = ()            # plan 6 fills it
def summarize(preview: ImportPreview, existing: list[ImportInfo]) -> PreviewSummary
```
- Produces (`voicelib/worker_session.py`):

```python
CompassHook = Callable[[Library, ReportSummary, frozenset[int], ProgressFn, CancelToken], ReportSummary]
class WorkerSession:
    def __init__(self, inbox, outbox, *, compass_hook: CompassHook | None = None) -> None
    def serve(self) -> None   # returns after Shutdown or EOF on the inbox
```
- Produces (`voicelib/worker.py`): `run(inbox, outbox) -> None`, which imports `voicelib.worker_session` inside the function and calls `WorkerSession(inbox, outbox).serve()`.

Behaviour:
- Threads: the **reader thread** receives every message. `Cancel(rid)` cancels the token of the running request if its id is `rid` (otherwise ignored); `Shutdown` or `EOFError` cancels the running token, queues a stop and ends the reader. Everything else goes to a `queue.SimpleQueue`. The **main thread** (in `serve`) takes requests one at a time; it is the only writer to the outbox. A request that arrives while one runs waits; a request whose id is lower than one already queued is answered with `Cancelled` without running.
- Every request gets exactly one final reply: `SourceOpened`, `PreviewReady`, `TotalsReady`, `ImportDone`, `Cancelled` (on `ImportCancelled`) or `Failed`. `InsufficientSpace` -> `Failed(rid, "space", f"Not enough disk space: {needed/2**30:.1f} GB needed, {free/2**30:.1f} GB free.")`. A missing or unreadable source root -> `Failed(rid, "source", ...)`. Any other exception -> `Failed(rid, "error", f"{type(exc).__name__}: {exc}")`.
- Progress: plan 3's callbacks become `ProgressReport` messages, rate-limited to one per 0.1 s plus the first of each phase.
- `OpenSource` with kind `"installed"` builds `SampleSetSource.installed(Path(root))` and replies with `scan_installation(...)`. Kind `"archives"` replies `Failed(rid, "source", "Archive import is not available yet.")` unless `features.ARCHIVES` (plan 9 replaces this branch).
- `BuildPreview` keeps the resulting `ImportPreview` as the session's current preview; `Recompute` sets each `VoicePreview.selected = stop_id in selected`, calls `recompute_totals()` and replies `TotalsReady`. `RunImport` requires a current preview (else `Failed(rid, "error", "No preview")`), applies `choices.selected_stop_ids` to the preview's selection, runs `run_import`, then maps each `VoiceRef` to `ImportedVoice` through `library.load_voice(ref.rel_path).source.stop_id`, then calls `compass_hook` when `extend_compass` is not empty and the hook is set (plan 6 passes it in `worker.run`), and replies `ImportDone`.

- [ ] **Step 1: Write the failing tests** in `tests/voicelib/test_worker_session.py`. They run `WorkerSession.serve` in a thread with `multiprocessing.Pipe(duplex=False)` pairs and plan 3's `mini_set` fixture; `tmp_library` from `tests/voicelib/conftest.py`.

```python
def test_open_preview_import_round_trip(mini_set, tmp_path):
    # OpenSource(1, ImportSourceSpec("installed", str(mini_set.root))) -> SourceOpened with the mini definition
    # BuildPreview(2, definition, None, lib) -> ProgressReport(s) then PreviewReady; summary.perspective == "front"; Blower row not selected
    # RunImport(3, ImportChoices(selected), lib, frozenset()) -> ImportDone; report.voices map to stop ids of the selection
def test_recompute_changes_totals(mini_set, tmp_path)            # deselect Principal -> TotalsReady.ram_16 lower than the preview's
def test_cancel_during_copy_replies_cancelled_and_leaves_library_unchanged(mini_set, tmp_path):
    # a progress hook (test-only WorkerSession attribute) sends Cancel(3) from the app side at the 2nd "copy" report
def test_cancel_for_another_request_is_ignored(mini_set, tmp_path)
def test_superseded_preview_is_answered_cancelled(mini_set, tmp_path)   # BuildPreview(2) and BuildPreview(3) queued while 1 runs -> 2 gets Cancelled, 3 runs
def test_insufficient_space_is_a_space_failure(mini_set, tmp_path, monkeypatch)
def test_exception_is_a_failure_with_its_type(mini_set, tmp_path, monkeypatch)   # build_preview raises KeyError -> Failed(..., "error", "KeyError: ...")
def test_archives_kind_is_not_available_yet(tmp_path)
def test_eof_ends_the_session(tmp_path)                          # closing the app end of the inbox ends serve() within 2 s
def test_compass_hook_runs_only_for_a_non_empty_selection(mini_set, tmp_path)
def test_worker_modules_are_numpy_free()                         # via tests/voicelib/test_imports.py
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/voicelib/test_worker_session.py -v`
Expected: FAIL (`ModuleNotFoundError: voicelib.worker_session`).

- [ ] **Step 3: Implement** the four modules.

- [ ] **Step 4: Run the voicelib suite**

Run: `python -m pytest tests/voicelib -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add voicelib tests/voicelib
git commit -m "feat(voicelib): import worker session with cancel and picklable summaries"
```

---

### Task 4: App-side `ImportSession`: spawn, poll, cancel, kill and repair

**Model:** implementer Sonnet 5.5 (medium); reviewer Sonnet 5.5 (medium). Qt wiring around a process, following `SoundService`'s `_SpawnedProcess`; the reviewer checks the kill-and-repair path and the numpy-free proof.

**Files:**
- Create: `voicelib/worker_repair.py`, `organizer/services/import_session.py`
- Test: `tests/test_import_session.py`, `tests/voicelib/test_worker_repair.py`

**Interfaces:**
- Consumes: Task 3 messages and `voicelib.worker.run`.
- Produces (`voicelib/worker_repair.py`, numpy-free): `library_snapshot(root: Path) -> frozenset[str]` (names of the root's dot folders `.tmp-*` and `.trash-*`); `repair_after_kill(root: Path, before: frozenset[str], replace_folder: str | None) -> list[str]` (removes `.tmp-*` folders not in `before`; if `replace_folder` is set and missing and exactly one new `.trash-*` exists, renames it back; returns one line per action for the log).
- Produces (`organizer/services/import_session.py`):

```python
CANCEL_GRACE_S = 15.0
POLL_MS = 50
ProcessFactory = Callable[[], "WorkerHandle"]   # send, poll, recv, is_alive, terminate, join, close (like SoundProcessHandle)
class ImportSession(QObject):
    source_opened = Signal(object)    # SourceOpened
    progress = Signal(object)         # ProgressReport
    preview_ready = Signal(object)    # PreviewReady
    totals_ready = Signal(object)     # TotalsReady
    import_done = Signal(object)      # ImportDone
    cancelled = Signal(int)           # request id
    failed = Signal(str, str)         # kind, message ("crash" when the worker died)
    def __init__(self, process_factory: ProcessFactory | None = None, parent=None) -> None
    def open_source(self, spec: ImportSourceSpec) -> int
    def build_preview(self, definition: str, perspective: str | None, library_root: Path) -> int
    def recompute(self, selected: frozenset[int]) -> int
    def run_import(self, choices: ImportChoices, library_root: Path, extend_compass: frozenset[int]) -> int
    def cancel(self) -> None          # Cancel(current id); starts the grace timer
    @property
    def busy(self) -> bool
    def shutdown(self) -> None        # Shutdown, join 2 s, terminate if alive; idempotent
```
Rules: the real factory spawns `voicelib.worker.run` with `multiprocessing.get_context("spawn")`, two one-way pipes, `daemon=True`, name `organizer-import`, and closes the child ends in the parent. The worker starts lazily on the first request. Replies whose `request_id` is not the latest of their kind are dropped (a `ProgressReport` only for the current request). `run_import` records `library_snapshot(root)` and `choices.replace_folder` before sending. When the grace timer fires, or the poll finds the process dead while a request is pending: terminate, join, run `repair_after_kill` if an import was running, emit `failed("crash", ...)` once (or `cancelled(id)` when the user had cancelled), and drop the process, so the next request spawns a new worker.

- [ ] **Step 1: Write the failing tests**

```python
# tests/voicelib/test_worker_repair.py
def test_new_tmp_folders_are_removed_old_ones_kept(tmp_path)
def test_kill_during_replace_restores_the_old_folder(tmp_path):
    # before = {}; root has ".trash-x" (with import.json) and no "caen-front" -> renamed back to "caen-front"
def test_ambiguous_trash_is_left_alone(tmp_path)          # two new .trash-* -> nothing renamed, both reported
# tests/test_import_session.py (FakeWorkerHandle: scripted replies, controllable liveness)
def test_replies_reach_their_signals(qtbot)
def test_stale_preview_reply_is_dropped(qtbot)            # build_preview twice; reply to the first -> no preview_ready
def test_unresponsive_worker_is_killed_and_library_repaired(qtbot, tmp_path, monkeypatch):
    # CANCEL_GRACE_S patched to 0.1; run_import, a new .tmp-abc appears, cancel(); no reply -> terminate called,
    # .tmp-abc removed, cancelled emitted once; next request creates a new handle
def test_dead_worker_is_reported_once(qtbot)              # is_alive False with a pending request -> failed("crash", ...) once
def test_shutdown_is_idempotent(qtbot)
@pytest.mark.slow
def test_app_process_stays_numpy_free_during_a_real_import(tmp_path):
    # subprocess (python -E -c ...): build a mini set with make_mini_set(root, with_smpl_pitch=False) (forces pitch measuring
    # in the worker), drive a real ImportSession with a QCoreApplication event loop through open -> preview -> import;
    # assert ImportDone, report.measured_layers > 0, and "numpy" not in sys.modules of the parent; print "ok"
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_import_session.py tests/voicelib/test_worker_repair.py -v`
Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement** both modules.

- [ ] **Step 4: Run the tests, including the slow one**

Run: `python -m pytest tests/test_import_session.py tests/voicelib/test_worker_repair.py -v -m "slow or not slow"`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add voicelib/worker_repair.py organizer/services/import_session.py tests
git commit -m "feat: import session runs the importer in a worker process with cancel, kill and repair"
```

---

### Task 5: Source picker (installed Hauptwerk folder first)

**Model:** implementer Sonnet 5.5 (medium); reviewer Sonnet 5.5 (medium). A dialog and a small Qt-free detection module.

**Files:**
- Create: `organizer/services/import_sources.py`, `organizer/ui/dialogs/import_source_dialog.py`
- Modify: `organizer/ui/theming/settings.py` (`import_source_root`)
- Test: `tests/test_import_sources.py`

**Interfaces:**
- Produces (`import_sources.py`, Qt-free):

```python
HAUPTWERK_ROOT_ENV = "ORGANIZER_HAUPTWERK_ROOT"
def is_hauptwerk_root(path: Path) -> bool                       # has an OrganDefinitions folder
def normalize_root(path: Path) -> Path | None                   # the path, or its HauptwerkSampleSetsAndComponents child, if is_hauptwerk_root
def candidate_roots(remembered: str | None, drives: Iterable[str] | None = None) -> list[Path]
```
`candidate_roots` order: the remembered folder, the environment variable, then for each existing drive letter `X:\` (default: `os.listdrives()` on 3.12+, else `string.ascii_uppercase` filtered by `Path(f"{d}:\\").exists()`): `X:\Hauptwerk Virtual Pipe Organ\HauptwerkSampleSetsAndComponents`, `X:\Program Files\Hauptwerk\Samplesets\HauptwerkSampleSetsAndComponents`, `X:\Hauptwerk\HauptwerkSampleSetsAndComponents`. Only paths that pass `normalize_root` are returned, without duplicates (case-insensitive).
- Produces: `UiSettings.import_source_root: str | None` (saved as `"import_source_root"`), `UiSettings.save_import_source_root(path: str | None) -> None`.
- Produces (`ImportSourceDialog(BaseDialog)`): title "Choose a sample set"; `QListWidget#import-source-roots` (detected roots; an item "Browse for a folder..." at the end; when `voicelib.features.ARCHIVES`, an item "ZIP archives..." before it, which plan 9 handles); `QLabel#import-source-rar-hint` with the text "RAR archives: unpack them first (for example with WinRAR or 7-Zip), then browse to the folder."; "Browse for a folder..." accepts any folder holding `OrganDefinitions/` and `OrganInstallationPackages/`, installed or unpacked by the user; `QListWidget#import-source-definitions` (filled from `SourceOpened.entries`: `f"{entry.organ} ({entry.supplier}, format {entry.version})"`; entries with `version == "error"` or missing packages are listed disabled with the reason as tooltip); `QLabel#dialog-error`; buttons "Cancel" and "Next" (enabled when a definition is selected). The dialog takes the `ImportSession`, calls `open_source(ImportSourceSpec("installed", str(root)))` when a root is chosen, and remembers the chosen root with `save_import_source_root`. `result() -> tuple[ImportSourceSpec, str] | None` (spec, definition path).

- [ ] **Step 1: Write the failing tests**

```python
def test_normalize_accepts_root_and_parent(tmp_path)
def test_candidates_put_the_remembered_root_first_and_dedupe(tmp_path, monkeypatch)
def test_candidates_skip_folders_without_definitions(tmp_path)
def test_dialog_lists_definitions_and_disables_broken_ones(qtbot, tmp_path)   # fake session emits SourceOpened
def test_dialog_remembers_the_chosen_root(qtbot, tmp_path)
def test_archive_entry_hidden_until_the_feature_exists(qtbot, monkeypatch)
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_import_sources.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run** `python -m pytest tests/test_import_sources.py tests/test_dialogs.py -q`. Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add organizer tests/test_import_sources.py
git commit -m "feat(ui): sample set source picker with Hauptwerk folder detection"
```

---

### Task 6: Preview dialog (voices, perspective, estimates, limits)

**Model:** implementer Sonnet 5.5 (medium); reviewer Sonnet 5.5 (medium). A table dialog over clear rules; the reviewer checks the rules module against the spec (defaults, limits, overrides).

**Files:**
- Create: `organizer/services/import_rules.py`, `organizer/ui/dialogs/import_preview_dialog.py`
- Modify: `organizer/styles/main.qss` (`QLabel#import-totals[state="warning"]`, `[state="error"]`)
- Test: `tests/test_import_rules.py`, `tests/test_import_preview_dialog.py`

**Interfaces:**
- Consumes: Task 3 `PreviewSummary`, `VoiceRow`; plan 3 `ImportChoices`, `VoiceOverride`; `organizer.models.voice_types.VoiceType`, `normalize_footage`; `UiSettings.memory_limit_percent`; `SoundSettings.sample_bits`.
- Produces (`import_rules.py`, Qt-free):

```python
MAX_VOICES = 256          # organizer voice registry
@dataclass
class RowEdit: selected: bool; name: str; voice_type: str; footage: str | None; anches: bool; extend: bool
def initial_edits(summary: PreviewSummary) -> dict[int, RowEdit]   # selected = row.selected; extend = not row.partial_compass
def validate_footage(text: str) -> str | None                      # "" -> None; else normalize_footage or ValueError
def create_blockers(summary: PreviewSummary, edits: dict[int, RowEdit]) -> list[str]
    # [] or messages: f"{n} voices are selected; a profile holds at most 256." and
    # f"The selected voices sit on {k} keyboards; a profile holds at most 6." (keyboards = distinct non-None keyboard_id of selected rows)
def library_only_rows(summary, edits) -> list[VoiceRow]           # selected rows with keyboard_id None
def choices(summary, edits, *, mode: str, replace_folder: str | None) -> tuple[ImportChoices, frozenset[int]]
    # overrides only where an edit differs from the row; second value = selected stop ids with extend True
def totals_text(disk: int, ram_16: int, ram_24: int, bits: int, ram_total: int, limit_percent: int, disk_free: int) -> tuple[str, str]
    # (text, state) state "" | "warning" | "error":
    # f"Disk: {disk/2**30:.1f} GB (free {disk_free/2**30:.1f} GB). RAM at {bits} bit: {ram/2**30:.1f} GB of {limit/2**30:.1f} GB allowed."
    # "error" when disk * 1.05 + 64 MiB > disk_free; "warning" when ram > limit_percent % of ram_total
```
- Produces (`ImportPreviewDialog(BaseDialog)`), constructed with the session, the `PreviewSummary`, the purpose (`"create"` or `"library"`), the library root and the sample bits:
  - Header: organ, builder, supplier; `QComboBox#import-perspective` (from `perspectives`; a change calls `session.build_preview` with the new perspective and shows "Reading the set..." until `preview_ready` replaces the rows; edits are kept by `stop_id`).
  - `QTableWidget#import-voices`, one row per `VoiceRow` in definition order, columns: checkbox (selected); Name (editable); Type (`QComboBox` with the five `VoiceType` values); Footage (`QLineEdit`, validated on edit with `validate_footage`, invalid -> red border via property `invalid="true"` and the error in the tooltip); Anches (checkbox); Keyboard (keyboard name, or "-" with tooltip "No keyboard plays its division: library only."); Keys (`f"{len(keys)} ({first}-{last})"`); Extend compass (checkbox, enabled only when `voicelib.features.COMPASS_EXTENSION`, else disabled with tooltip "Arrives with compass extension."); RAM (MB at the current sample bits); Problems (count, with the messages as tooltip; `warning`/`error` colour by the worst severity). Noise rows are unchecked by default and their name is shown with `text_secondary`.
  - Buttons above the table: "Select all", "Select none", "Hide noise" (toggle).
  - Tuning line: `f"Source tuning: A = {a4:.2f} Hz ({source})"`, plus "unknown: the voices play uncorrected" when `tuning.source == "unknown"`.
  - Problems list (`QListWidget#import-problems`) for the summary's own problems.
  - Totals `QLabel#import-totals` from `totals_text`, refreshed on every selection change after `session.recompute(...)` answers (`totals_ready`); `disk_free` from `shutil.disk_usage` of the first existing parent of the library root, RAM from `psutil.virtual_memory().total`.
  - When `existing_imports` is not empty: `QRadioButton#import-new-version` "Add as a new version" (default) and `QRadioButton#import-replace` "Replace <folder> (profiles that use it keep working)", with the latest folder.
  - Blockers (`create_blockers`, purpose `"create"` only) and a disk `"error"` disable the action button and show the messages in `QLabel#dialog-error`.
  - Buttons: "Cancel" and the action button: "Create profile" (purpose `"create"`) or "Import" (`"library"`). `result_choices() -> tuple[ImportChoices, frozenset[int]]`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_import_rules.py (hand-built PreviewSummary with 4 rows: principal, celeste (partial), blower (noise), orphan (keyboard None))
def test_initial_edits_follow_the_preview()          # blower unselected; celeste extend False; others extend True
def test_footage_validation()                        # "2 2/3" ok, "" -> None, "8'" per normalize_footage, "abc" -> ValueError
def test_limits_block_create_but_not_library_import():
    # 257 selected rows -> one blocker naming 257; 7 keyboards -> keyboard blocker; purpose "library" ignores blockers (dialog test)
def test_choices_contain_only_real_overrides()       # name unchanged -> no override; type changed -> VoiceOverride(voice_type=...)
def test_library_only_rows()
def test_totals_text_states()                        # disk too large -> "error"; RAM over limit -> "warning"
# tests/test_import_preview_dialog.py (fake session)
def test_rows_and_defaults_are_shown(qtbot)
def test_unchecking_recomputes_totals(qtbot)          # session.recompute called with the new selection; totals label updated on totals_ready
def test_perspective_change_requests_a_new_preview_and_keeps_edits(qtbot)
def test_invalid_footage_disables_the_action(qtbot)
def test_replace_choice_sets_the_mode(qtbot)          # result_choices()[0].mode == "replace", replace_folder == latest
def test_extend_column_disabled_until_the_feature_exists(qtbot, monkeypatch)
def test_limits_block_create_but_not_library_import(qtbot)
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_import_rules.py tests/test_import_preview_dialog.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run** `python -m pytest tests/test_import_rules.py tests/test_import_preview_dialog.py tests/test_dialogs.py -q`. Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add organizer tests
git commit -m "feat(ui): import preview with editable voices, perspective, estimates and limits"
```

---

### Task 7: Progress and report dialogs

**Model:** implementer Sonnet 5.5 (medium); reviewer Sonnet 5.5 (medium). Two themed dialogs on fixed messages.

**Files:**
- Create: `organizer/ui/dialogs/import_progress_dialog.py`, `organizer/ui/dialogs/import_report_dialog.py`
- Test: `tests/test_import_progress_dialog.py`

**Interfaces:**
- Produces: `ImportProgressDialog(BaseDialog)` (modal; title "Importing samples"): `QLabel#import-phase`, `QProgressBar#import-progress`, `QLabel#import-detail`, button "Stop" (`import_cancel_button`, calls `session.cancel()`, then shows "Stopping..." and disables itself). Phase texts: `"headers"` "Reading sample headers", `"copy"` "Copying samples", `"pitch"` "Measuring pitch", `"write"` "Writing voice files", `"extend"` "Extending compasses" (plan 6), `"list"`/`"extract"` (plan 9: "Reading archives", "Unpacking archives"). Detail: `f"{done} / {total} files"` plus, when `bytes_total`, `f", {bytes_done/2**30:.1f} / {bytes_total/2**30:.1f} GB"`. Closing the window with the title-bar button acts like Stop. The dialog closes itself on `import_done`, `cancelled` or `failed`, and keeps the outcome in `outcome: tuple[str, object]` (`("done", ReportSummary)`, `("cancelled", None)`, `("failed", (kind, message))`).
- Produces: `ImportReportDialog(BaseDialog)` (title "Import finished"): a summary line `f"{len(voices)} voices imported into {folder}: {copied_files} files, {copied_bytes/2**30:.1f} GB."`, the tuning line, `QListWidget#import-report-skipped` (one item per skipped `Problem`, colour by severity), the extension notes, and for "Create from samples" the profile notes from Task 8 (`InstrumentPlan.notes`). Button "Close".

- [ ] **Step 1: Write the failing tests**

```python
def test_progress_texts_per_phase(qtbot)
def test_stop_cancels_once_and_waits(qtbot)          # two clicks -> one session.cancel(); button disabled
def test_outcomes_close_the_dialog(qtbot)            # done / cancelled / failed each set outcome and close
def test_report_lists_skipped_files_and_notes(qtbot)
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_import_progress_dialog.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run** `python -m pytest tests/test_import_progress_dialog.py tests/test_dialogs.py -q`. Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add organizer tests/test_import_progress_dialog.py
git commit -m "feat(ui): import progress and report dialogs"
```

---

### Task 8: Instrument plan and profile creation

**Model:** implementer Sonnet 5.5 (medium); reviewer Sonnet 5.5 (medium). It writes a whole profile through many managers; partial failure must roll back.

**Files:**
- Create: `organizer/services/instrument_builder.py`, `organizer/services/organ_components/instrument_import.py`
- Modify: `organizer/services/organ_service.py` (facade `create_profile_from_plan`)
- Test: `tests/test_instrument_builder.py`

**Interfaces:**
- Consumes: Task 3 `PreviewSummary`, `ReportSummary`, `ImportedVoice`; Task 1 `UNASSIGNED_DEVICE`, `set_tremolo_rate`; plan 2 `set_engine_mode`, `set_tuning`; plan 4 `SampleVoiceRef`, `set_voice_sample`.
- Produces (`instrument_builder.py`, Qt-free):

```python
PEDAL_NAME = re.compile(r"ped|p[ée]dal|peda[lł]|pedale", re.IGNORECASE)
@dataclass(frozen=True) class PlannedVoice: name: str; voice_type: str; footage: str | None; anches: bool; library_voice_id: str; rel_path: str
@dataclass(frozen=True) class PlannedKeyboard: source_keyboard_id: int; name: str; keyboard_type: str; voices: tuple[PlannedVoice, ...]
                                              swell_name: str | None; tremolo_rate_hz: float | None
@dataclass(frozen=True) class InstrumentPlan: keyboards: tuple[PlannedKeyboard, ...]; tuning_a4: float; temperament: str; notes: tuple[str, ...]
def build_instrument_plan(summary: PreviewSummary, report: ReportSummary) -> InstrumentPlan
```
Rules: rows come from `report.voices` joined to `summary.voices` by `stop_id`; voices are grouped by `VoiceRow.keyboard_id` in definition voice order; voices with `None` add one note "`<n>` voices are in the library only: no keyboard plays their division." Keyboard type per the Decisions section (one Pedal at most, Pedal first, then manuals in definition order). `swell_name` from `keyboard_enclosure`/`enclosures`, first keyboard wins, the others add a note. `tremolo_rate_hz`: the `frequency_hz` of the first tremulant whose `keyboard_ids` contain the keyboard, clamped to 0.5..15, else `None`. Tuning per the Decisions section. If more than 6 keyboards or 256 voices remain (the dialog should have blocked it), raise `ValueError` with the counts.
- Produces: `OrganService.create_profile_from_plan(name: str, plan: InstrumentPlan) -> str` (facade -> `InstrumentImporter.create`). Steps: remember the active profile id; `create_empty_profile(name)`; for each planned keyboard `add_keyboard(name, type, UNASSIGNED_DEVICE)`, then per voice `add_voice(kb, name, VoiceType(type), footage, anches)` and `set_voice_sample(id, SampleVoiceRef(library_voice_id, rel_path))`, then the swell (`add_controller("Swell", swell_name, UNASSIGNED_DEVICE, 11 + index)` and `set_keyboard_swell`), then `set_tremolo_rate`; then `set_engine_mode("sampler")`, `set_tuning(plan.tuning_a4, plan.temperament)`, `save_profile()`. On any exception: `delete_profile(new_id)`, `load_profile(previous_id)` when there was one, re-raise.

- [ ] **Step 1: Write the failing tests** in `tests/test_instrument_builder.py` (hand-built summaries and reports)

```python
def test_keyboards_voices_and_refs():                  # 2 keyboards, 3 voices -> plan order Pedal first; refs from the report
def test_second_pedal_becomes_a_manual()
def test_pedal_by_compass_when_the_name_does_not_say():   # "Clavier I" with 30 keys from 36 -> Pedal
def test_shared_enclosure_goes_to_the_first_keyboard()    # note mentions the second keyboard
def test_tremolo_rate_from_the_tremulant_and_clamped()    # 4.3 -> 4.3; 30 -> 15.0; none -> None
def test_voice_without_keyboard_stays_library_only()
def test_tuning_original_at_the_source_a4():             # 390.003 -> (390.0, "original"); unknown -> (440.0, "original"); 300 -> (440.0, "original")
def test_too_many_keyboards_raise()
def test_create_profile_from_plan_builds_the_profile(tmp_path):
    # OrganService: keyboards unassigned with distinct channels; voices with sample refs and anches; swell linked;
    # tremolo rate set; engine_mode "sampler"; temperament "original"; profile saved and listed
def test_failure_rolls_back_to_the_previous_profile(tmp_path, monkeypatch):
    # set_voice_sample raises on the 2nd voice -> no new profile in list_profiles(); the previous profile is active again
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_instrument_builder.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run the full suite**

Run: `python -m pytest -q`
Expected: only the three known failures.

- [ ] **Step 5: Commit**

```bash
git add organizer tests/test_instrument_builder.py
git commit -m "feat: build a Sampler profile from an import (keyboards without devices, swells, tremolo rates)"
```

---

### Task 9: Main-window flow, device prompt and unassigned display

**Model:** implementer Sonnet 5.5 (medium); reviewer Sonnet 5.5 (medium). Window wiring across dialogs; the reviewer checks the order "profile created -> `_render_all` -> `sync_registry` -> device prompt" and that no path leaves a worker running.

**Files:**
- Create: `organizer/ui/panels/import_flow.py` (`ImportFlow` mixin), `organizer/ui/dialogs/assign_devices_dialog.py`
- Modify: `organizer/ui/main_window.py` (inherit `ImportFlow`, enable and connect the two buttons, `closeEvent` shuts the session down), `organizer/ui/panels/keyboards_panel.py`, `organizer/ui/panels/controllers_panel.py`, `organizer/styles/main.qss`, `tests/test_engine_options.py` (the placeholder test is replaced by `test_import_buttons_are_enabled`), `tests/test_refresh_scopes.py`
- Test: `tests/test_import_flow.py`

**Interfaces:**
- Consumes: Tasks 4-8; plan 4 `SoundService.sync_sampler_config`, `sync_registry`; `MidiService.suggested_channel`, `validate_channel_assignment`, `ensure_assigned_devices`; `DeviceComboBox`.
- Produces (`ImportFlow`):
  - `_start_import(purpose: str) -> None` ("create" | "library"), connected to `create_from_samples_button` / `import_library_button`. Sequence: `ImportSession` (one per flow, `self._import_session`) -> `ImportSourceDialog` -> `build_preview` (an `ImportProgressDialog` shows the `"headers"` phase and allows Stop) -> `ImportPreviewDialog` -> `run_import` with `ImportProgressDialog` -> on done: purpose "library": `ImportReportDialog`; purpose "create": `name, accepted = ask_text(self, "New profile", "Profile name", text=f"{summary.organ} ({summary.perspective or 'all'})")` (the real signature in `ui/dialogs/messages.py` is `ask_text(parent, title, label, text="", *, validator=None) -> tuple[str, bool]`; `accepted` false or an empty name ends the flow like a user cancel), `build_instrument_plan`, `_perform(lambda: organ_service.create_profile_from_plan(name, plan))`, `_render_all()`, `sound_service.sync_registry()`, `ImportReportDialog` (with `plan.notes`), then `AssignDevicesDialog`. On cancel or failure at any step: the matching message (`show_error` for failures, nothing for a user cancel) and `self._import_session.shutdown()`. The session is always shut down when the flow ends.
  - `_library_root() -> Path` = `self._ui_settings_or_default().library_directory` (plan 4 helper).
- Produces (`AssignDevicesDialog(BaseDialog)`, title "Assign MIDI keyboards"): text "The new instrument is silent until its keyboards have MIDI devices."; one row per keyboard with `device_id == UNASSIGNED_DEVICE`: name and a `DeviceComboBox` (`midi_service.device_infos`, `device_status`); buttons "Assign later" and "Assign". Accept assigns each chosen device through the keyboards panel's `_assign_keyboard(keyboard, device_id, midi_service.suggested_channel(device_id, keyboard.object_id))`, then `ensure_assigned_devices()`.
- Produces (Keyboards card): an unassigned keyboard shows status `QLabel#keyboard-unassigned` "No MIDI device: this keyboard is silent until you assign one." (`warning` role); the device combo shows "(no device)" as its current item. The Swells tab shows "(no device)" for unassigned swells.

- [ ] **Step 1: Write the failing tests** in `tests/test_import_flow.py` (the `main_window` fixture; a fake `ImportSession` and dialog stubs via monkeypatch, so no process starts)

```python
def test_import_buttons_are_enabled(main_window)
def test_create_flow_creates_the_profile_and_prompts_for_devices(main_window, monkeypatch):
    # scripted: source -> preview -> done; profile created with mode sampler; _render_all called; sync_registry called; AssignDevicesDialog shown
def test_library_flow_creates_no_profile(main_window, monkeypatch)
def test_cancel_in_any_step_shuts_the_worker_down(main_window, monkeypatch)   # parametrised over the four steps
def test_failure_shows_an_error_and_keeps_the_previous_profile(main_window, monkeypatch)
def test_assign_devices_dialog_assigns_with_the_device_channel(main_window, monkeypatch)
def test_unassigned_keyboard_card_shows_the_warning(main_window)
def test_close_event_shuts_the_session_down(main_window)
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_import_flow.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run the full suite**

Run: `python -m pytest -q`
Expected: only the three known failures.

- [ ] **Step 5: Commit**

```bash
git add organizer tests
git commit -m "feat(ui): Create from samples and Import library flows; device assignment prompt"
```

---

### Task 10: Library dialog (delete with a profile warning); documentation

**Model:** implementer Sonnet 5.5 (medium); reviewer Sonnet 5.5 (medium). A list dialog over plan 3's `Library` plus a profile scan; docs.

**Files:**
- Create: `organizer/ui/dialogs/library_dialog.py`, `organizer/services/library_usage.py`
- Modify: `organizer/ui/main_window.py` (Settings menu "Sample library..."), `CLAUDE.md`, `README.md`, `voicelib/README.md`
- Test: `tests/test_library_dialog.py`

**Interfaces:**
- Produces (`library_usage.py`, Qt-free): `profiles_using(profile_directory: Path, library_voice_ids: set[str]) -> dict[str, list[str]]` (profile name -> voice names) by reading every profile file through `ProfileStore` and matching `state["voices"][*]["sample"]["voice_id"]`; unreadable files are skipped.
- Produces (`LibraryDialog(BaseDialog)`, title "Sample library"): the library folder path; `QTreeWidget#library-imports` (import name, organ, perspective, created, voice count, size on disk); buttons "Delete import...", "Open folder" (`QDesktopServices.openUrl`), "Close". "Delete import..." builds the confirmation text from `profiles_using`: `f"Delete {name}? These profiles use its voices and will be silent: ..."` (or "No profile uses it."), asks with `confirm(...)`, then `Library.delete_import(folder)`. A hook `_extra_import_actions(info) -> list[tuple[str, Callable[[], None]]]` returns `[]`; plan 6 adds "Extend compass..." and "Remove generated pipes" through it.

- [ ] **Step 1: Write the failing tests**

```python
def test_profiles_using_finds_names(tmp_path)           # two profiles, one with a matching sample ref
def test_dialog_lists_imports(qtbot, tmp_path)          # mini library built with plan 3 builders
def test_delete_warns_with_profile_names_and_deletes(qtbot, tmp_path, monkeypatch)   # confirm stub records the text
def test_delete_cancelled_keeps_the_import(qtbot, tmp_path, monkeypatch)
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_library_dialog.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement**, then update the docs. `CLAUDE.md`: the import worker (`voicelib.worker`, `worker_protocol`, `worker_session`, `worker_repair`; spawn like `sound.entry.run`; the app never imports numpy), `ImportSession` (grace kill and repair), `import_sources`, `import_rules`, `instrument_builder`, `create_profile_from_plan`, `UNASSIGNED_DEVICE` and its rules, `Tremolo.rate_hz`, profile version 5, `voicelib.features`, the dialogs and `ImportFlow`. `README.md`: how to create an instrument from a Hauptwerk set, the device prompt, the library dialog, and that copying samples is the user's own responsibility under the set's licence (spec 13). `voicelib/README.md`: the worker protocol.

- [ ] **Step 4: Run the full suite**

Run: `python -m pytest -q`
Expected: only the three known failures.

- [ ] **Step 5: Commit**

```bash
git add organizer tests CLAUDE.md README.md voicelib/README.md
git commit -m "feat(ui): sample library dialog with profile-aware delete; docs for the import flow"
```

---

### Task 11 (optional): Real import with the user

**Model:** the controller session itself, with the user (subagents cannot ask).

**Files:** none, unless a defect is found (then a normal fix task).

- [ ] **Step 1:** Ask the user which installed set to use (Szczecinek or Lipiny are the smallest real ones; Polyphony 512 is tiny). Ask them to run ORGANizer, press "Create from samples", pick `D:\Program Files\Hauptwerk\Samplesets\HauptwerkSampleSetsAndComponents`, and choose the set.
- [ ] **Step 2:** Checklist, each answered OK or problem: the folder is detected first; noise stops are unchecked; type and footage guesses are right (list the wrong ones); perspective switch works (St. Maximin or Caen); the RAM and disk figures look plausible; Stop during copying leaves no folder in the library; a full import finishes; the report lists skipped files; the profile has the right keyboards (Pedal first), swells and Sampler mode; the device prompt appears and assigning makes the keyboards sound; deleting the import in Settings > Sample library names the profile.
- [ ] **Step 3:** Write the answers in the task report; wrong guesses go to plan 3's name heuristics as a follow-up with the exact stop names.

---

## Execution models

See `2026-12-15-engine-process.md`. Controller and per-task: Sonnet 5.5 / Haiku 5.5 as above. Final whole-branch review: Opus 5.5, high effort, writes no code. Look specifically for: any import path from `organizer` to numpy or `voicelib.pitch`; a request that can get two final replies or none; the worker left running after a dialog closes; `""` reaching rtmidi; the version 5 bump in `ProfileStore`, the migration and the golden file; rollback in `create_profile_from_plan`.

---

## Interfaces for later plans

- **Plan 6 (compass extension):** set `voicelib.features.COMPASS_EXTENSION = True`; pass `compass_hook` to `WorkerSession` in `voicelib.worker.run` (signature `CompassHook`); report progress with phase `"extend"`; fill `ReportSummary.extension_notes`; add actions through `LibraryDialog._extra_import_actions`. The per-voice checkbox values arrive as `RunImport.extend_compass` (selected stop ids).
- **Plan 9 (archives):** set `voicelib.features.ARCHIVES = True`; handle `ImportSourceSpec(kind="archives", archives=...)` in `WorkerSession`'s `OpenSource` (and keep the extraction folder for the session's later `BuildPreview`/`RunImport`, deleting it on the next `OpenSource`, on `Shutdown` and on EOF); handle the picker item in `ImportSourceDialog`; use progress phases `"list"` and `"extract"`.
- **Plan 8 (distribution):** the import worker is a second spawned process type; under PyInstaller it needs the same `multiprocessing.freeze_support()` handling as the sound engine.
- **Model:** `UNASSIGNED_DEVICE`, `is_assigned`, `Tremolo.rate_hz`, `OrganService.set_tremolo_rate`, `create_profile_from_plan`; profile version 5.
