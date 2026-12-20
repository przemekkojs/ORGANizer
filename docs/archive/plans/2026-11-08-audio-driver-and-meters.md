# Audio driver, resource meters and higher polyphony Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a WASAPI-exclusive audio driver option (with automatic fallback to shared mode), RAM/CPU/POLY meters centred in the menu bar, and a polyphony cap of 16384.

**Architecture:** A persisted `driver` setting flows from the Engine tab through `SoundService` to the engine process, where `SoundDeviceBackend` opens the stream with WASAPI exclusive settings. `SoundService` falls back to shared mode when an exclusive start fails and tells the window to show a warning. The mixer's slot bookkeeping is made independent of slot count so 16384 polyphony is safe on the audio thread. The meters are a Qt-free sampler plus layout maths and a thin widget living in the menu bar.

**Tech Stack:** Python 3.11+, PySide6, numpy, numba, sounddevice (PortAudio WASAPI), psutil, pytest.

**Spec:** `docs/superpowers/specs/2026-11-08-audio-driver-and-meters-design.md` (builds on `2026-11-07-sound-engine-design.md`).

## Global Constraints

- Driver entries: `"Windows default (shared)"` (setting value `"shared"`, the default) and `"WASAPI exclusive"` (setting value `"wasapi-exclusive"`).
- Polyphony cap 16384 (was 1024); default stays 256; minimum stays 8.
- A failed exclusive open switches the saved driver to `"shared"`, restarts the engine and shows a warning dialog through `ui/dialogs/messages.py` (`show_warning`); no `QMessageBox`; once per failure, never a loop.
- Shared mode lists devices of every host API (as today); exclusive mode lists only `", Windows WASAPI"` devices.
- Meters: RAM, CPU, POLY; same width and height; centred in the menu bar; green, then amber (about 60 %), then red (about 85 %); colours from theme roles (`success`, `warning`, `error`), never hard-coded; hide below a minimum width; pass mouse events through.
- RAM fallback total 32 GB; CPU fallback 8 cores; POLY = `active_pipes / max_polyphony`.
- Engine stats are sent about 4 per second (was 1).
- `sound/` stays Qt-free and never imports `organizer`/`midi`; `psutil` is imported only on the app side. Sound tests stay in `tests/sound/` with their own fakes. No test needs audio hardware.
- Commit messages end with `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.

## Review Focus

- A key pressed with ~200 drawn voices while capacity is 32768 slots must not stall the audio callback (Task 2).
- Lowering max polyphony from 16384 to 8 while many pipes sound must finish quickly on the audio thread (Task 2).
- A `sound-engine.json` with an unknown `driver` string, or `"wasapi-exclusive"` on a machine with no WASAPI host API, must load and start without crashing (Tasks 1, 4, 5).
- If shared mode also fails after the fallback, the app ends in the normal error state with settings editable, with exactly two start attempts (Task 5).
- `psutil` raising, or `cpu_count()` returning `None`/0, must give the placeholders, not an exception or a division by zero; a window narrower than the menus must hide the meters instead of overlapping them (Tasks 7, 8).

---

### Task 1: Settings - `driver` field and the 16384 cap

**Files:**
- Modify: `sound/settings.py`
- Test: `tests/sound/test_settings.py`

**Interfaces:**
- Produces: `DRIVER_SHARED = "shared"`, `DRIVER_WASAPI_EXCLUSIVE = "wasapi-exclusive"`, `DRIVERS: tuple[str, ...]`, `MAX_POLYPHONY = 16384`, `MIN_POLYPHONY = 8` in `sound.settings`; `SoundSettings.driver: str = DRIVER_SHARED`.

- [ ] **Step 1: Write failing tests** in `tests/sound/test_settings.py`: `test_driver_defaults_to_shared`; `test_driver_round_trips_exclusive` (save then load gives `DRIVER_WASAPI_EXCLUSIVE`); `test_unknown_or_non_string_driver_loads_as_shared` (values `"asio"`, `5`, `None`); `test_polyphony_clamped_to_16384` (`100000` -> `16384`, `3` -> `8`, `16384` stays); existing tests asserting 1024 are updated.
- [ ] **Step 2: Run** `python -m pytest tests/sound/test_settings.py -q`; expected: the new tests FAIL.
- [ ] **Step 3: Implement** the constants and the `driver` field in `sound/settings.py`; `load()` accepts `driver` only if it is in `DRIVERS`; polyphony clamp uses `MIN_POLYPHONY`/`MAX_POLYPHONY`.
- [ ] **Step 4: Run** the same command; expected: PASS.
- [ ] **Step 5: Commit** `feat: driver setting and 16384 polyphony cap`.

### Task 2: Mixer bookkeeping independent of slot count

**Files:**
- Modify: `sound/mixer.py`, possibly `sound/kernel.py` (the single `render` may return the number of active slots so Python need not rescan `state`)
- Test: `tests/sound/test_mixer.py`

**Interfaces:**
- Consumes: existing `Mixer` API (`note_on`, `note_off`, `release_all`, `process`, `set_max_polyphony`, `active_count`) and behaviour (steal releasing first, then oldest sounding; stolen slots ramp out; same pipe again resumes). All existing mixer tests must still pass unchanged.
- Produces: the same public API; cost of `note_on`, `note_off`, `_steal` and the free-slot search no longer scales with `capacity` (`2 * max_polyphony`), and `set_max_polyphony` lowering is not quadratic.

Today `note_on` runs `np.count_nonzero` twice (`_active`), `np.flatnonzero(state == FREE)` and, when full, `np.flatnonzero` plus `argmin` per steal, each over all slots. At 16384 that is ~32768 slots per note. Approach is the builder's choice (for example a free-slot stack refilled from the render pass, an incrementally kept active count, an age-ordered structure for stealing); the kernel frees slots behind Python's back, so whichever bookkeeping is used must stay correct when `render` frees releasing/stolen slots.

- [ ] **Step 1: Write failing tests** in `tests/sound/test_mixer.py`: `test_chord_at_large_capacity_is_not_much_slower` builds two mixers (`max_polyphony=256` and `16384`, `seed=0`), warms up, then times `note_on` of 200 distinct keys on each (best of 3) and asserts `t_large < 5 * t_small`; `test_lowering_polyphony_with_many_pipes_is_fast` plays 16000 keys at `max_polyphony=16384`, calls `set_max_polyphony(8)` and asserts it returns in under 0.5 s and `active_count <= 8`; `test_bookkeeping_survives_kernel_freeing_slots` plays notes, releases them, calls `process` enough frames for the release to finish, then plays 300 new keys and asserts `active_count == 300` and no key is lost.
- [ ] **Step 2: Run** `python -m pytest tests/sound/test_mixer.py -q`; expected: the first two FAIL (too slow), the third passes or fails depending on the starting code.
- [ ] **Step 3: Rework the bookkeeping** in `sound/mixer.py` as described; keep every public name and the steal order.
- [ ] **Step 4: Run** `python -m pytest tests/sound -q`; expected: all PASS, including the older mixer, core and kernel tests.
- [ ] **Step 5: Commit** `perf: mixer note handling independent of slot count`.

### Task 3: Device lists per driver

**Files:**
- Modify: `sound/devices.py`
- Test: `tests/sound/test_devices.py`

**Interfaces:**
- Consumes: `DRIVER_SHARED`, `DRIVER_WASAPI_EXCLUSIVE` from Task 1; existing `list_output_devices`, `resolve_output_device`, `migrate_device_name`.
- Produces: `WASAPI_HOSTAPI = "Windows WASAPI"`; `filter_devices(names: Sequence[str], driver: str) -> list[str]` (shared: all names; exclusive: names ending in `", Windows WASAPI"`); `device_for_driver(current: str | None, names: Sequence[str], driver: str) -> str | None` (the current device if it passes the filter after `migrate_device_name`, else the first filtered name, else `None`); `resolve_output_device(device, sd, driver=DRIVER_SHARED)` restricting bare-name matches to WASAPI devices under exclusive; `wasapi_default_output(sd) -> int | None` (the WASAPI host API's default output device index, or `None` when there is no WASAPI host API).

- [ ] **Step 1: Write failing tests** using a fake `sd` object (see the existing fake in `tests/sound/test_devices.py`): `test_filter_devices_shared_keeps_all`; `test_filter_devices_exclusive_keeps_only_wasapi`; `test_device_for_driver_keeps_current_when_valid`; `test_device_for_driver_picks_first_wasapi_when_current_is_mme`; `test_device_for_driver_none_when_no_wasapi_devices`; `test_resolve_bare_name_prefers_wasapi_under_exclusive`; `test_wasapi_default_output_none_without_wasapi`.
- [ ] **Step 2: Run** `python -m pytest tests/sound/test_devices.py -q`; expected: new tests FAIL.
- [ ] **Step 3: Implement** the functions above in `sound/devices.py`; `list_output_devices()` keeps its zero-argument form (the window's injected lister stays zero-arg; filtering is done with `filter_devices`).
- [ ] **Step 4: Run** the same command; expected: PASS.
- [ ] **Step 5: Commit** `feat: device filtering and resolution per audio driver`.

### Task 4: Exclusive stream in the backend, faster stats

**Files:**
- Modify: `sound/process.py`, `tests/sound/fakes.py`
- Test: `tests/sound/test_process.py`

**Interfaces:**
- Consumes: `SoundSettings.driver`, `DRIVER_WASAPI_EXCLUSIVE` (Task 1); `resolve_output_device(..., driver)`, `wasapi_default_output` (Task 3).
- Produces: `AudioBackend.open(device, sample_rate, buffer_size, callback, exclusive=False)`; `SoundDeviceBackend.open` opens the stream with `sd.WasapiSettings(exclusive=True)` as `extra_settings` when `exclusive` and raises `RuntimeError("WASAPI is not available on this system")` when there is no WASAPI host API; `STATS_INTERVAL = 0.25`; `FakeAudioBackend.open` accepts `exclusive` and records it in `self.last_exclusive` (the `opens` tuples keep their `(device, rate, buffer)` shape).

- [ ] **Step 1: Write failing tests** in `tests/sound/test_process.py`: `test_exclusive_driver_is_passed_to_the_backend` (settings with `driver=DRIVER_WASAPI_EXCLUSIVE` -> `backend.last_exclusive is True`; default settings -> `False`); `test_exclusive_open_failure_is_reported_as_failed` (`FakeAudioBackend(fail_on_open=RuntimeError("busy"))` with exclusive settings -> the outbox gets `Failed("busy")`); `test_stats_arrive_several_times_per_second` (about 1 s of run gives at least 3 `Stats`); a backend test with a fake `sd` module asserting `extra_settings` is a `WasapiSettings(exclusive=True)` object when exclusive and `None` otherwise, and that a missing WASAPI host API raises `RuntimeError`.
- [ ] **Step 2: Run** `python -m pytest tests/sound/test_process.py -q`; expected: new tests FAIL.
- [ ] **Step 3: Implement** in `sound/process.py`: `_SoundProcess._open` passes `exclusive=(s.driver == DRIVER_WASAPI_EXCLUSIVE)`; `SoundDeviceBackend.open` uses `resolve_output_device(device, sd, driver)`-equivalent logic (device `None` under exclusive -> `wasapi_default_output(sd)`); update `AudioBackend` protocol and `STATS_INTERVAL`. Real WASAPI behaviour cannot be unit-tested; note it as a manual check in the commit body.
- [ ] **Step 4: Run** `python -m pytest tests/sound -q`; expected: PASS.
- [ ] **Step 5: Commit** `feat: WASAPI exclusive output and 4 Hz engine stats`.

### Task 5: `SoundService` - driver changes and fallback to shared

**Files:**
- Modify: `organizer/services/sound_service.py`
- Test: `tests/test_sound_service.py`

**Interfaces:**
- Consumes: `SoundSettings.driver` (Task 1); existing `process_factory` injection and fake process handles in `tests/test_sound_service.py`.
- Produces: `SoundService.driver_fallback = Signal(str)` (the failure text); `apply_settings` treats `driver` as restart-class (restart while running; retry after an error); on a `Failed` message or a `start()` exception while `settings.driver == DRIVER_WASAPI_EXCLUSIVE`, the service tears down, saves `replace(settings, driver=DRIVER_SHARED)`, emits `driver_fallback(reason)`, passes through `STOPPED` and calls `start()` again (so the Engine tab's startup dialog resets). Process exit and lost-connection errors do not trigger the fallback.

- [ ] **Step 1: Write failing tests**: `test_driver_change_restarts_the_engine` (running service, `apply_settings` with a new driver -> a second process is created); `test_exclusive_failure_falls_back_to_shared` (factory handle that answers `Failed("device busy")` while the settings say exclusive -> `settings.driver == "shared"`, the store file says shared, `driver_fallback` emitted once with a text containing `"device busy"`, a second process was started with shared settings); `test_fallback_start_exception` (factory raises for exclusive, works for shared -> same result); `test_shared_failure_after_fallback_is_a_normal_error` (factory fails always -> exactly 2 factory calls, status `error`, `error_occurred` emitted, `driver_fallback` emitted once); `test_shared_failure_does_not_fall_back` (shared settings, `Failed` -> no `driver_fallback`, status `error`); `test_unexpected_exit_in_exclusive_does_not_fall_back`.
- [ ] **Step 2: Run** `python -m pytest tests/test_sound_service.py -q`; expected: new tests FAIL.
- [ ] **Step 3: Implement** in `SoundService`: add `driver` to both tuples in `apply_settings`; a private `_fallback_to_shared(reason: str) -> bool` used from `_handle_message` (`Failed`) and `start()`'s exception path; guard so it only runs when the current setting is exclusive. The device name is left unchanged (every device is listed under shared).
- [ ] **Step 4: Run** `python -m pytest tests/test_sound_service.py tests/test_sound_end_to_end.py -q`; expected: PASS.
- [ ] **Step 5: Commit** `feat: sound service driver option and fallback to shared`.

### Task 6: Engine tab - Driver dropdown, 16384 spin box, fallback warning

**Files:**
- Modify: `organizer/ui/panels/engine_panel.py`, `organizer/ui/main_window.py`
- Test: `tests/test_engine_panel.py`

**Interfaces:**
- Consumes: `SoundSettings.driver`, `DRIVERS`, `MIN_POLYPHONY`/`MAX_POLYPHONY` (Task 1); `filter_devices`, `device_for_driver` (Task 3); `SoundService.driver_fallback` (Task 5); `show_warning(parent, title, text)` from `organizer.ui.dialogs.messages`.
- Produces: widget `self.engine_driver` (`QComboBox`, object name `engine-driver`, items `"Windows default (shared)"` / `"WASAPI exclusive"` with data `DRIVER_SHARED` / `DRIVER_WASAPI_EXCLUSIVE`) in the form above "Audio device"; polyphony spin box range `MIN_POLYPHONY..MAX_POLYPHONY`; `MainWindow._driver_fallback(reason: str)` calls `show_warning`.

- [ ] **Step 1: Write failing tests** (the module's existing `env` fixture and `FakeLister`): `test_driver_combo_lists_both_drivers`; `test_driver_combo_reflects_saved_driver`; `test_changing_driver_is_debounced_and_applied` (one `apply_settings` after the quiet period, with the driver); `test_exclusive_lists_only_wasapi_devices` (lister returns `["Speakers, MME", "Speakers, Windows WASAPI"]`; after choosing exclusive the combo items are `Default` plus the WASAPI one); `test_changing_driver_moves_device_to_first_matching` (saved device is the MME one -> after exclusive the pending device is the WASAPI one); `test_polyphony_spinbox_accepts_16384`; `test_driver_fallback_shows_warning_and_updates_combo` (monkeypatch `organizer.ui.main_window.show_warning` to record; emit `service.driver_fallback("busy")`; the warning text contains `"busy"` and `engine_driver.currentData() == "shared"`).
- [ ] **Step 2: Run** `python -m pytest tests/test_engine_panel.py -q`; expected: new tests FAIL.
- [ ] **Step 3: Implement** the combo in `_build_engine_section`, `_render_engine` sync (signals blocked), relisting the Device combo through `filter_devices` whenever the driver changes, `_engine_defer(driver=..., device=device_for_driver(...))` on change, the spin box range, and in `MainWindow._connect_services` connect `sound_service.driver_fallback` to `_driver_fallback`, which calls `show_warning(self, "Sound engine", ...)` (text says exclusive mode failed, why, and that shared mode is now in use) and re-renders the Engine panel (`self._refresh(Panel.ENGINE)` or the existing equivalent).
- [ ] **Step 4: Run** `python -m pytest tests/test_engine_panel.py tests/test_main_window_smoke.py tests/test_refresh_scopes.py -q`; expected: PASS.
- [ ] **Step 5: Commit** `feat: driver dropdown, 16384 polyphony and fallback warning in the Engine tab`.

### Task 7: Meter logic - sampler, colour state, layout (Qt-free)

**Files:**
- Create: `organizer/ui/meters.py`
- Modify: `requirements.txt` (add `psutil>=5.9`)
- Test: `tests/test_resource_meters.py`

**Interfaces:**
- Produces:
  - `FALLBACK_RAM_BYTES = 32 * 1024**3`, `FALLBACK_CORES = 8`, `WARN_AT = 0.60`, `HIGH_AT = 0.85`.
  - `level_state(fraction: float) -> str` returning `"ok"`, `"warn"` or `"high"` (fraction clamped to 0..1).
  - `@dataclass(frozen=True) class Reading: fraction: float; text: str` (text is the tooltip, for example `"RAM 14.2 / 32.0 GB"`).
  - `class ResourceSampler` with injectable `psutil_module=None` (default: the real module, imported lazily; unavailable -> placeholders): `ram() -> Reading`, `cpu() -> Reading` (machine-wide percent / 100, tooltip `"CPU 20% of 8 cores"`), `cores() -> int`. Any exception or a non-positive core count yields the placeholders (`FALLBACK_RAM_BYTES` with 0 used, `FALLBACK_CORES`).
  - `poly_reading(active_pipes: int, max_polyphony: int) -> Reading` (fraction clamped, `max_polyphony <= 0` -> 0, tooltip `"Polyphony 717 / 16384"`).
  - `@dataclass(frozen=True) class MeterLayout: x: int; bar_width: int` and `meter_layout(menubar_width: int, left_limit: int, right_limit: int, preferred_bar_width: int = 90, min_bar_width: int = 40, spacing: int = 10, bars: int = 3) -> MeterLayout | None`: the group is centred on the menu bar centre; if that would cross `left_limit` or `right_limit` it is shifted inside them; the bar width shrinks from the preferred to the minimum to fit; `None` when even the minimum does not fit.

- [ ] **Step 1: Write failing tests**: `test_level_state_thresholds` (0.59 ok, 0.60 warn, 0.85 high, -1 ok, 9 high); `test_ram_reading_from_psutil` (fake module with `virtual_memory()` returning `total=32*1024**3, used=16*1024**3` -> fraction 0.5, text contains `"16.0 / 32.0 GB"`); `test_ram_falls_back_when_psutil_raises` (fraction 0.0, text contains `"32.0 GB"`); `test_cpu_reading_and_core_count` (fake `cpu_percent` 20.0, `cpu_count` 8 -> fraction 0.2, text contains `"8 cores"`); `test_cpu_falls_back_when_cores_none_or_zero`; `test_poly_reading` (717/16384 -> text `"Polyphony 717 / 16384"`; zero limit -> fraction 0; more active than limit -> fraction 1); `test_layout_centres_when_room`; `test_layout_shifts_inside_limits`; `test_layout_shrinks_bars`; `test_layout_none_when_no_room`.
- [ ] **Step 2: Run** `python -m pytest tests/test_resource_meters.py -q`; expected: FAIL (module missing).
- [ ] **Step 3: Implement** `organizer/ui/meters.py` (no Qt import in this part); `cpu_percent` is called with `interval=None` (non-blocking; the first call may return 0.0).
- [ ] **Step 4: Run** the same command; expected: PASS.
- [ ] **Step 5: Commit** `feat: meter sampler, thresholds and layout maths`.

### Task 8: Meter widget in the menu bar

**Files:**
- Modify: `organizer/ui/meters.py` (add the widget below the Qt-free part), `organizer/ui/window_chrome.py`, `organizer/ui/main_window.py`, `organizer/services/sound_service.py` (expose the last `Stats` as `SoundService.active_pipes: int`, `0` while not running)
- Test: `tests/test_resource_meters.py`, `tests/test_window_chrome_and_preferences.py`

**Interfaces:**
- Consumes: everything from Task 7; `SoundService.stats_changed`, `SoundService.settings.max_polyphony`, `SoundService.status`; theme roles `success`, `warning`, `error` via `current_theme_manager().color(role)` (the bar track uses an existing neutral role from `organizer/themes/*/colors.json`).
- Produces: `class ResourceMeters(QWidget)` with `__init__(self, sound_service, sampler: ResourceSampler | None = None, parent=None)`, `place(menubar_width: int, left_limit: int, right_limit: int) -> None` (positions via `meter_layout`, hides when it returns `None`), `sample_now() -> None`, and read-only `readings: dict[str, Reading]` (`"RAM"`, `"CPU"`, `"POLY"`). Same fixed bar width and height for all three bars; the label (`RAM`, `CPU`, `POLY`) is drawn on the bar; tooltips come from `Reading.text`; `WA_TransparentForMouseEvents` is set so dragging and double-click on the menu bar still reach `WindowChrome`. RAM/CPU sample on a 1 s `QTimer` that is stopped while the window is minimised; POLY updates from `stats_changed` and shows empty when the status is not `running`. The widget repaints on `theme_changed`.
- `WindowChrome.__init__` creates the widget as a child of the menu bar and calls `place(...)` from its menu-bar event filter on `Resize` and `LayoutRequest`, with `left_limit` = right edge of the last menu action plus a margin and `right_limit` = left edge of the button container.

- [ ] **Step 1: Write failing tests** (offscreen Qt): in `tests/test_resource_meters.py` `test_meters_show_three_equal_bars` (a `ResourceMeters` with a fake service and fake sampler placed with room: three readings, one bar width); `test_poly_bar_follows_stats` (emit `stats_changed(717, 0)` with `max_polyphony=16384` -> `readings["POLY"].fraction ~ 0.0437`); `test_poly_empty_when_engine_not_running`; `test_meters_hidden_when_too_narrow` (`place(300, 280, 290)` -> `isVisible()` is False); `test_meters_ignore_mouse`. In `tests/test_window_chrome_and_preferences.py`: `test_main_window_has_meters_in_menu_bar_and_they_do_not_overlap_menus` (a `MainWindow` at 1180 px: the meters' geometry lies right of the last menu action and left of the window buttons); `test_meters_hidden_at_minimum_width_without_overlap` (at the 780 px minimum, either hidden or still not overlapping).
- [ ] **Step 2: Run** `python -m pytest tests/test_resource_meters.py tests/test_window_chrome_and_preferences.py -q`; expected: new tests FAIL.
- [ ] **Step 3: Implement** the widget and wiring as specified; colour per bar from `level_state` mapped to `success`/`warning`/`error`.
- [ ] **Step 4: Run** `python -m pytest tests/test_resource_meters.py tests/test_window_chrome_and_preferences.py tests/test_main_window_smoke.py tests/test_dialogs.py -q`; expected: PASS.
- [ ] **Step 5: Commit** `feat: RAM/CPU/POLY meters in the menu bar`.

### Task 9: Documentation and final check

**Files:**
- Modify: `CLAUDE.md` (Sound bullet: driver setting and fallback, 16384 cap, meters, `ui/meters.py`), `README.md` (Engine tab: Driver dropdown, meters), `sound/README.md` (driver/exclusive, `STATS_INTERVAL`, polyphony cap, mixer bookkeeping note), `docs/ui-theming.md` only if the meters add theme roles

- [ ] **Step 1: Update the docs** as listed, keeping them short and accurate to the code.
- [ ] **Step 2: Run the whole suite** `python -m pytest -q`; expected: everything passes except the two timing tests in `tests/test_engine_benchmark.py` that already fail on `main`.
- [ ] **Step 3: Commit** `docs: audio driver, meters and polyphony`.
- [ ] **Step 4: Manual check list for the owner** (cannot be automated; put it in the commit body): with a real device, pick WASAPI exclusive and play; with another app holding the device, confirm the fallback dialog and shared playback; lower the buffer to 128 and compare latency; watch the POLY bar with a large chord; resize the window to its minimum width.
