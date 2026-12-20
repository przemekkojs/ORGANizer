# Panic buttons and Fonds/Anches startup state (short design)

Date: 2026-12-06. Size: small change (two related features, no new architecture).

## Intent
- **Panic**: if anything hangs (stuck notes, stuck registers), one click silences everything immediately, without waiting for any host or device to confirm.
- **Fonds/Anches**: after app start, physical controllers show these switches as inactive. The app should push its current state to every host/device so lit = ON, unlit = OFF (default ON).

## Goals
- Two always-visible buttons, "Panic Registers" and "Panic Keyboards", next to the RAM/CPU/POLY meters in the menu bar (`ui/meters.py` area; hidden/collapsed gracefully when the bar is too narrow).
- Panic never awaits confirmation and works while the host/devices are unresponsive.
- Startup sends group states (keyboards + General) once, together with the couplers.

## Non-goals / anti-goals
- Panic must not go through `request_change` (no 1 s timeouts, no rollbacks, no echo waiting).
- Panic does not reset Fonds/Anches or Reed/Mixture switches (they are filters, not sounds).
- No new persistence.

## Approaches considered
1. **Dedicated emergency path (chosen)**: bypass request/confirm flow, flush output queue, blind unconfirmed burst, silent model reset.
2. Normal request flow per control: rejected (waits on the host, timeouts and rollbacks undo the panic).
3. Silent model reset + `flush_suppressed`: rejected (only sends what the model believes is on; misses model/host divergence).

## Design
### Panic Registers
- Engine (`MidiCommunicationDriver`): new `panic_registers()`-style call that drops pending requests and the queued output, then sends unconfirmed Note Off to the host and to every device with a MIDI OUT for: all 256 voice keys (channels 14/15), all coupler keys (channel 12), and assigned tremolo notes (not group/canceler switches: they are state-neutral). Expected-echo registration so the echoes are absorbed.
- Also CC 123 (All Notes Off) and CC 120 (All Sound Off) on the reserved register channels (author's proposal).
- Model: silently set every voice, coupler (including default-ON unisons: **all OFF**, chosen by user) and tremolo to OFF; deactivate the active General and Crescendo contributions so nothing re-enables them; refresh UI (all affected panels) and engine routes. No messages are sent from the model reset (the burst already covered the wire).
- Fonds/Anches and Reed/Mixture switch states unchanged.

### Panic Keyboards
- Burst of unconfirmed Note Off for notes 0-127 on every keyboard channel (1-11 and 16) to the host and to devices with an OUT, plus CC 123 and CC 120 on each of those channels (author's proposal). Same queue flush so the burst goes first.
- Sound engine: `SoundService.release_all()` (`ReleaseAll`).
- Held-note bookkeeping in the app (channel couplers' held-note re-targets) is cleared.

### Fonds/Anches startup
- Extend `MidiService._send_startup_couplers` (runs once after the first completed rescan): for `anches` and `fonds`, for each keyboard and the General scope, send the current group state to the host and to devices assigned to `midi_control_id("canceler", kind, scope)`, unconfirmed, using the existing feedback/echo-absorption mechanism (`send_state` / `send_host` style, with expected-echo registration). Default state is ON, so lit controllers result.
- Scope of "all hosts": Hauptwerk plus assigned devices that have a MIDI OUT; devices without an OUT are never sent to.
- Note: today `AssignmentFeedback.send_state_feedback` ignores `canceler` controls, which is why nothing is sent; the builder may extend it for group switches (also fixes LED sync after later changes) or send directly at startup. Builder's call, but startup sending is required.

## Constraints
- Respect facade/component pattern (`OrganService`/`MidiService` stay thin; logic in component modules); Qt-free `midi/` and `sound/` stay Qt-free.
- Panic must run off the blocking paths: the UI thread triggers it, the engine's output thread sends the burst; the burst is a bounded size (~1.8k messages for keyboards).
- Tests with fakes (`tests/fakes.py`); `tests/test_refresh_scopes.py` table gets a panic entry; docs: update README and CLAUDE.md sections touched.

## Left to the builder
- Button visuals/icons/tooltips/placement details within the meters strip, a confirmation-free single click (no dialog).
- Exact message ordering within the burst, how queue flushing is implemented in the driver.
