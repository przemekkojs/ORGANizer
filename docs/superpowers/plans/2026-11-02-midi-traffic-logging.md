# MIDI Traffic Logging Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Print every MIDI message the app receives or sends to the terminal via the standard `logging` module, with source, target, decoded event and raw bytes.

**Architecture:** A small `midi/traffic.py` module formats events and writes them to the logger `midi.traffic`. It is called from the lowest layer that sees each message (`MidiDevice` input callback and `send_message`, the driver's virtual input callback and virtual output, the router's forward step, and the scan listener in `MidiService`), so no feature code changes. `organizer/main.py` configures logging at startup (none exists today).

**Tech Stack:** Python 3.11+, stdlib `logging`, pytest (`caplog`). Baseline: 147 tests pass on `feature/midi-control-assignment`.

**Spec:** the approved description in chat: one INFO line per message, `RX`/`TX`/`ROUTE`, source and target with device name and id and port, decoded event with channel and note name, raw hex; logger `midi.traffic`; Timing Clock and Active Sensing only at DEBUG; a refused send says so; no new command-line options or file output.

## Global Constraints

- Logger name is exactly `midi.traffic`; INFO for events, DEBUG for `0xF8` (Timing Clock) and `0xFE` (Active Sensing).
- Line format: `<DIR> <source> -> <target> | <event> | <hex>`, `DIR` in `RX`, `TX`, `ROUTE`; hex is uppercase two-digit bytes separated by spaces; note names use middle C = `C4` (note 60).
- Logging must never raise or change MIDI behavior: malformed or empty packets are described as `Malformed MIDI message`, and formatting is skipped when the level is not enabled (`logger.isEnabledFor`).
- A refused send logs one WARNING line `TX <source> -> <target> | FAILED: <reason> | <hex>` and the original exception still propagates.
- The `midi` package stays Qt-free and independent of `organizer`.
- No new settings, environment variables or file outputs.

## Review Focus

- Short or malformed packets (`[0x91]`, `[]`, bytes above 255, truncated SysEx) never raise from logging. (Task 1)
- Timing Clock / Active Sensing never appear at INFO; they appear at DEBUG. (Task 1)
- No formatting work when INFO is disabled. (Task 1)
- A failing send logs once with the reason and still raises. (Task 2)
- A message is logged once per hop: scan listeners on registered devices are not logged twice. (Task 2)
- `configure_logging` is idempotent and does not add duplicate handlers or override an existing configuration (pytest, repeated calls). (Task 4)

## File Structure

- Create `midi/traffic.py` — formatting and the three logging functions.
- Modify `midi/device.py` (`_handle_callback`, `send_message`), `midi/driver.py` (`_handle_external_callback`, `_send_virtual_message`), `midi/router.py` (`process_message`), `organizer/services/midi_service.py` (scan `on_message`), `organizer/main.py` (`configure_logging`).
- Create `tests/test_traffic_logging.py`.
- Modify `README.md`, `CLAUDE.md`.

---

### Task 1: Event formatting and logging functions

**Files:**
- Create: `midi/traffic.py`
- Test: `tests/test_traffic_logging.py`

**Interfaces:**
- Produces: `describe_message(message: Sequence[int]) -> str` — e.g. `"Note On ch2 note 60 (C4) vel 100"`, `"Note Off ch1 note 61 (C#4) vel 0"`, `"Control Change ch3 cc 7 value 100"`, `"Program Change ch1 program 5"`, `"Pitch Bend ch1 value 8192"` (14-bit, 8192 = centre), `"Polyphonic Aftertouch ch1 note 60 (C4) pressure 40"`, `"Channel Pressure ch1 pressure 40"`, `"SysEx (7 bytes)"`, `"Timing Clock"`, `"Active Sensing"`, `"Start"`, `"Continue"`, `"Stop"`, `"System Reset"`, `"Song Position value 16"`, `"MTC Quarter Frame"`, `"Tune Request"`, `"Song Select 3"`; anything empty, truncated or out of range → `"Malformed MIDI message"`. Never raises.
- Produces: `format_hex(message: Sequence[int]) -> str` (`"91 3C 64"`; non-byte values rendered `"??"`); `log_rx(source: str, target: str, message: Sequence[int]) -> None`, `log_tx(source: str, target: str, message: Sequence[int]) -> None`, `log_route(source: str, target: str, message: Sequence[int]) -> None`, `log_tx_failed(source: str, target: str, message: Sequence[int], reason: str) -> None`. Each builds `"<DIR> <source> -> <target> | <event> | <hex>"`, logs at DEBUG when the first byte is `0xF8`/`0xFE`, else INFO (`log_tx_failed` at WARNING with `FAILED: <reason>` in place of the event), and does nothing when `logger.isEnabledFor(level)` is false. `describe_endpoint(name: str | None, device_id: str | None, port: str | None = None) -> str` → `'Leonardo [leonardo], port "Arduino Leonardo 3"'` (omit missing parts).

- [ ] **Step 1: Write failing tests** in `tests/test_traffic_logging.py`:
  - `test_describe_message_decodes_common_events`: the examples above, including `describe_message([0x91, 60, 100]) == "Note On ch2 note 60 (C4) vel 100"` and `[0x80, 61, 0] == "Note Off ch1 note 61 (C#4) vel 0"`.
  - `test_describe_message_never_raises_on_bad_input`: `[]`, `[0x91]`, `[0x91, 60]`, `[300, 1, 2]`, `[0xF0, 1, 2]` (unterminated SysEx → still described, no exception), `["a"]` → each returns a `str`.
  - `test_format_hex`: `[0x91, 0x3C, 0x64] → "91 3C 64"`.
  - `test_rx_tx_route_lines_at_info` (caplog at INFO, logger `midi.traffic`): exact message `RX Pad A [pad] -> ORGANizer | Note On ch2 note 60 (C4) vel 100 | 91 3C 64`; TX and ROUTE analogues; record level INFO.
  - `test_timing_clock_and_active_sensing_only_at_debug`: at INFO no record for `[0xF8]`/`[0xFE]`; at DEBUG one record each.
  - `test_failed_tx_is_a_warning`: message `TX ORGANizer -> Pad [pad] | FAILED: port closed | 91 3C 64`, level WARNING.
  - `test_logging_skipped_when_level_disabled`: monkeypatch `midi.traffic.describe_message` to raise; with the logger at WARNING, `log_rx(...)` does not call it (no exception).
- [ ] **Step 2:** `timeout 100 python -m pytest tests/test_traffic_logging.py -q` → FAIL (module missing).
- [ ] **Step 3: Implement** `midi/traffic.py` per Interfaces with `logger = logging.getLogger("midi.traffic")`.
- [ ] **Step 4:** `timeout 100 python -m pytest tests/test_traffic_logging.py -q` → PASS.
- [ ] **Step 5: Commit** — `git add midi tests && git commit -m "Add MIDI traffic formatting and logging helpers"`

### Task 2: Log device input/output and scan input

**Files:**
- Modify: `midi/device.py` (`MidiDevice._handle_callback`, `MidiDevice.send_message`), `organizer/services/midi_service.py` (`_wait_for_message.on_message`)
- Test: `tests/test_traffic_logging.py`

**Interfaces:**
- Consumes: Task 1 functions.
- Produces: in `_handle_callback`, after the packet is accepted and queued, `log_rx(describe_endpoint(self.name, self.device_id, self.input_name), "ORGANizer", packet)`; in `send_message`, after a successful `output_endpoint.send`, `log_tx("ORGANizer", describe_endpoint(self.name, self.device_id, self.output_name), packet)`, and on `DeviceConnectionError`/other exception `log_tx_failed(..., reason=str(exc))` before re-raising unchanged; in the scan `on_message` (only for ports `MidiService` opens itself, not the listeners on registered devices) `log_rx(describe_endpoint(endpoint.name, endpoint.device_id, endpoint.input_name), "ORGANizer (scan)", packet)`.

- [ ] **Step 1: Write failing tests** (use `FakeRtMidi`, a `MidiDevice` built like in `tests/test_device.py`, `caplog.set_level(logging.INFO, "midi.traffic")`):
  - `test_device_input_is_logged_as_rx`: fire `[0x91, 60, 100]` on the device input → exactly one record containing `RX `, the device name and id, `-> ORGANizer`, `Note On ch2 note 60 (C4) vel 100`, `91 3C 64`.
  - `test_device_output_is_logged_as_tx`: `device.send_message([0x91, 60, 100])` → one record `TX ORGANizer -> <name> [<id>], port "<output name>" | Note On ...`.
  - `test_failed_send_logs_once_and_raises`: make the fake output's `send_message` raise → `pytest.raises(...)`, one WARNING record with `FAILED:`.
  - `test_scan_input_is_logged_once`: use the `_controller_setup`-style scan test (`MidiService.scan_for_control_assignment`) with an unregistered device → one `RX ... -> ORGANizer (scan)` record; with a registered device (listener path) exactly one `RX ... -> ORGANizer` record, none `(scan)`.
- [ ] **Step 2:** run them → FAIL.
- [ ] **Step 3: Implement** per Interfaces; logging calls sit outside locks and must not alter control flow.
- [ ] **Step 4:** `timeout 120 python -m pytest -q` → all pass.
- [ ] **Step 5: Commit** — `git commit -am "Log MIDI messages received from and sent to devices"`

### Task 3: Log virtual port and routing

**Files:**
- Modify: `midi/driver.py` (`_handle_external_callback`, `_send_virtual_message`), `midi/router.py` (`process_message`)
- Test: `tests/test_traffic_logging.py`

**Interfaces:**
- Consumes: Task 1 functions.
- Produces: `_handle_external_callback` logs `log_rx(f'host, virtual port "{self.virtual_port_name}"', "ORGANizer", packet)` for each accepted packet; `_send_virtual_message` logs `log_tx("ORGANizer", f'host, virtual port "{self.virtual_port_name}"', message)` after a successful `send_message` (if no virtual output is open, nothing is logged); `MidiRouter.process_message` logs `log_route(source_id, destination_id, forwarded_packet)` for each message handed to `self._sender`.

- [ ] **Step 1: Write failing tests** (existing `tests/test_driver.py`/`tests/test_router.py` fakes):
  - `test_virtual_input_is_logged_as_host_rx`: call `driver._handle_external_callback(([0x9D, 5, 127], 0.0))` → record `RX host, virtual port "ORGANizer" -> ORGANizer | Note On ch14 note 5 (F-1) vel 127 | 9D 05 7F`.
  - `test_virtual_output_is_logged_as_host_tx`: `driver._send_virtual_message([0x9B, 1, 100])` with the fake virtual output → `TX ORGANizer -> host, virtual port "ORGANizer" | Note On ch12 ...`; with no virtual output → no record.
  - `test_router_forward_is_logged_as_route`: route `a -> b` with an octave shift of 12, `process_message("a", [0x90, 60, 100])` → `ROUTE a -> b | Note On ch1 note 72 (C5) vel 100 | 90 48 64`; a disabled route logs nothing.
- [ ] **Step 2:** run them → FAIL.
- [ ] **Step 3: Implement** per Interfaces.
- [ ] **Step 4:** `timeout 120 python -m pytest -q` → all pass.
- [ ] **Step 5: Commit** — `git commit -am "Log virtual port traffic and routed messages"`

### Task 4: Configure logging at startup and document

**Files:**
- Modify: `organizer/main.py`, `README.md`, `CLAUDE.md`
- Test: `tests/test_traffic_logging.py`

**Interfaces:**
- Produces: `organizer.main.configure_logging() -> None` — if the root logger has no handlers, `logging.basicConfig(level=logging.INFO, format="%(asctime)s.%(msecs)03d %(levelname)s %(name)s %(message)s", datefmt="%H:%M:%S")`; otherwise changes nothing. `main()` calls it before creating `QApplication`.

- [ ] **Step 1: Write failing tests:** `test_configure_logging_installs_one_handler_once` (save and clear root handlers, call twice, assert exactly one handler and level INFO; restore); `test_configure_logging_keeps_existing_configuration` (root already has a handler and level WARNING → unchanged).
- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3: Implement** `configure_logging` and the call in `main()`; README section "MIDI traffic log" (line format, `midi.traffic` logger, DEBUG for clock/active sensing, muting with `logging.getLogger("midi.traffic").setLevel(...)`), one CLAUDE.md line pointing at `midi/traffic.py`.
- [ ] **Step 4:** `timeout 120 python -m pytest -q` → all pass.
- [ ] **Step 5: Commit** — `git commit -am "Configure console logging at startup and document MIDI traffic log"`. Do not push unless the user asks.

---

## Self-review

- **Coverage:** device RX/TX → Task 2; virtual host RX/TX and routing → Task 3; scan input → Task 2; source/target/event/hex format and the timing-clock rule → Task 1; startup configuration and docs → Task 4; failed send → Tasks 1–2.
- **Type consistency:** the five functions, `describe_message`, `format_hex` and `describe_endpoint` are defined once (Task 1) and used by name in Tasks 2–3.
- **Proportion:** four small tasks; formatting is the only real logic.
