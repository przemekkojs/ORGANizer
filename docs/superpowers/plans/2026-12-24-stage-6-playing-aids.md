# Stage 6: Playing Aids Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Divisionals, bass/melody couplers, transposer, MIDI and audio recording, optional LCD.

**Architecture:** Each is separate. Combination and coupler features extend the existing managers; transpose and recording sit on the driver's keyboard output; audio capture sits in the engine process.

**Tech Stack:** Python, PySide6, pytest; standard library `wave`.

**Spec:** `docs/superpowers/specs/2026-12-24-stage-6-playing-aids-design.md`

**Depends on:** project 0 MIDI types (pistons), stage 1 (couplers by channel). **Estimate:** 4–6 h.

## Global Constraints

- Transposer -11..+11, runtime only. 8 divisionals per keyboard. New stored data is additive.
- Take the next free `ProfileStore.VERSION` at merge time. Audio callback never writes files.

## Review Focus

1. Transposing while keys are held: no stuck notes. (Task 3)
2. Bass coupler when the lowest key is released: moves to the next lowest, once. (Task 2)
3. Recording stopped with keys down: the file ends with their Note Offs. (Task 4)
4. Disk full or unwritable folder while recording audio: recording stops with a message, sound continues. (Task 5)
5. Loading a combination file without divisionals behaves as before. (Task 1)

---

### Task 1: Divisionals

**Files:** Modify `organizer/models/organ_objects.py` (`CombinationPreset.divisionals: dict[tuple[str, int], Divisional]`), `serialization.py`, `services/profile_io.py`, `organ_components/combinations.py`, `ui/panels/console_panel.py`; test `tests/test_divisionals.py`.

**Produces:** `OrganService.save_divisional(number, keyboard_id, index)`, `recall_divisional(number, keyboard_id, index)`; control ids `midi_control_id("divisional", keyboard_id, index)`; buttons under each keyboard's header.

- [ ] **Step 1:** Failing tests: recall changes only that keyboard; Set + press stores; round trip; assignable and pulsed like combination buttons; empty divisional does nothing.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** PASS. Commit.

### Task 2: Bass and melody couplers

**Files:** Modify `organ_objects.py` (`Coupler.mode: str = "all"` / `"bass"` / `"melody"`, note offsets 18, 19), `organ_components/keyboards.py`, `midi/couplers.py`, `ui/coupler_order.py`; test `tests/test_bass_melody_couplers.py`.

- [ ] **Step 1:** Failing tests: C-E-G held → bass couples C only; releasing C couples E; melody couples G; protocol notes unique for all slots.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement through the held-note retarget. **Step 4:** PASS. Commit.

### Task 3: Transposer

**Files:** Modify `midi/driver.py`, `midi/couplers.py`, `services/midi_service.py`, `ui/panels/console_panel.py`; test `tests/test_driver.py`.

**Produces:** `MidiDriver.set_transpose(semitones: int)`; `QSpinBox#console-transpose`; cleared by Panic and profile load.

- [ ] **Step 1:** Failing tests: +2 shifts output and tap; held notes are retargeted; out of range dropped.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** PASS. Commit.

### Task 4: MIDI recorder

**Files:** Create `midi/recorder.py` (`Recorder.feed(message)`, `save(path)`, `load(path) -> list[tuple[float, list[int]]]`, `Player(send, clock)`), `ui/panels/record_controls.py`; test `tests/test_recorder.py`.

- [ ] **Step 1:** Failing tests: save and load preserve order and times to 1 ms; hanging notes closed; player sends on time with a fake clock; stop during playback sends Note Offs. Register changes are recorded as their protocol messages.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement a minimal type-0 SMF writer and reader. **Step 4:** PASS. Commit.

### Task 5: Audio recording

**Files:** Create `sound/recording.py`; modify `sound/{protocol.py,process.py}`, `services/sound_service.py`, `record_controls.py`; test `tests/sound/test_recording.py`.

**Produces:** messages `RecordStart(path)`, `RecordStop()`, `RecordStatus(active, error)`; the callback copies blocks into a bounded queue, a writer thread writes 24-bit WAV.

- [ ] **Step 1:** Failing tests: frames written equal frames rendered; unwritable path → `RecordStatus(False, error)`; a full queue drops blocks and reports once; engine stop closes a valid file.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** PASS. Commit.

### Task 6 (optional, needs hardware): LCD panels

- [ ] **Step 1:** Capture the message a Hauptwerk installation sends to the panel (`tools/dev/capture_mirror.py`) and write the bytes into the spec. Stop here if no capture is available.
- [ ] **Step 2:** Failing test of `lcd_message(panel_id, line1, line2) -> list[int]` against the captured bytes. **Step 3:** Implement in `midi/lcd.py`, send on combination number and Crescendo stage changes, one setting for port and panel id. **Step 4:** `python -m pytest -q` → PASS. Commit.
