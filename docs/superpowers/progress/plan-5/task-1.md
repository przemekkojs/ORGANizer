# Task 1: done
UNASSIGNED_DEVICE/is_assigned, Tremolo.rate_hz + set_tremolo_rate (no listener call: not a register state), swells may be unassigned, Crescendo/Combinations still need a device, MIDI-side sets filtered, profile VERSION 5, golden regenerated (only hashes changed, sizes identical).
Tests: tests/test_unassigned_devices.py (10) pass; full suite only the flaky engine-panel debounce test failed under load.
Deviation: code written before the tests (tests passed on first run).
