# Anches/Fonds, Tremolo, coupler order, Crescendo auto-fill — design

## Intent
Add voice-group switches (Anches, Fonds), a per-keyboard Tremolo control, a sane coupler ordering/default, and less clicking in the Crescendo matrix.

## Goals
1. **Anches voices.** `Voice.anches: bool` (default False, persisted, set in the voice dialog via a new "Anches" checkbox). Existing profiles load with `anches=False`.
2. **Group switches A (Anches) and F (Fonds)**, general (Console top panel, next to R/M) and per keyboard (same row as R/M). Fonds = every voice with `anches == False`.
   - Semantics: switch ON = group sounds, OFF = group silent. Both ON after every app start / profile load; **not persisted**, not part of Generals, Crescendo or combinations, no MIDI/host output, no assignment.
   - R/M keep their meaning (ON = Reed/Mixture voices silent) and take priority: a voice sounds only if its group switch (general AND keyboard) is ON and no active R/M cancels it. Example set A–H from the request must hold in tests (6 scenarios).
   - Implemented in `OrganState.refresh_cancellations` (sets `Voice.cancelled`) so all send paths already respect it; `CancelerManager.transition` sends sounding changes to the host unconfirmed. Runtime fields: `OrganKeyboard.anches_on/fonds_on`, `OrganState.general_anches_on/general_fonds_on` (default True). Control IDs follow `midi_control_id("canceler", kind, scope)`-style but are not assignable and never routed.
3. **Registers panel** has two sections: "Fonds" and "Anches" (voices grouped by `anches`).
4. **Tremolo**: one per keyboard, regardless of voices. Shown at the bottom of the keyboard's Registers, in an "Accessoires" section (future home of other controls). No sound function yet.
   - Behaves like a voice for **Crescendo stages, Generals and combinations**: new `tremolo_actions` / `tremolo_states` dicts keyed by keyboard id, alongside the voice/coupler dicts (backward-compatible loading: missing = empty).
   - Fully assignable in Registers (channel/note via `MidiControlAssignment`, device list, `host_confirms`), **no fixed protocol key**. Sends to the host and receives from it exactly like a voice/coupler assignment whose key differs from the protocol key: unconfirmed state feedback (velocity 127) out, incoming Note On/Off updates the toggle. Control id `midi_control_id("tremolo", keyboard_id)`.
5. **Switch styling:** R, M, A, F are 30x30 px square tiles with a single letter, no indicator dots; four fit side by side next to two voice-tile columns. Colors only via theme roles.
6. **Couplers.** Order in Registers (not changing coupler IDs): grouped by destination keyboard in Console keyboard order; within a destination group: all unison (source order = Console order), then super, then sub; one separated block per destination keyboard. E.g. I, II, P: `I/I II/I P/I I/I-Sup II/I-Sup P/I-Sup I/I-Sub II/I-Sub P/I-Sub`, then the II block, then the P block.
   - **Defaults:** same-keyboard unison couplers (I/I, II/II, P/P) default ON, all other couplers OFF (new couplers and new/migrated state where none was stored). After app start, current state is sent to connected devices that have a MIDI OUT (existing output path).
7. **Crescendo matrix:** checking a cell checks the same voice/coupler (and tremolo) in all later stages; unchecking affects only that cell. A newly added stage copies the previous stage's states (empty stage list: all off). Matches the 7-stage example in the request.
8. **Console keyboard order** must persist per profile across restarts and be used for the coupler order. **Bug found:** `KeyboardsManager.move_console_keyboard` ends with `host.save()`, which only writes the legacy `organizer.json`; the profile file is written only by `_save_generals()` / explicit profile save (`_persist_active_profile`). With an active profile, the order is lost on restart. Fix: persist the active profile after a move (like `_save_generals`), and add a test with an active profile (the existing `tests/test_console_order_persistence.py` has no profile, so it passes via the legacy file). Cause identified by reading the code, not yet reproduced by running the app.

## Non-goals
Tremolo audio effect; persisting group switches; any host/MIDI output for A/F; fixed protocol notes for any of this; changing voice-ID registry or coupler note layout.

## Constraints / conventions
Follow CLAUDE.md: facade + components, `ui/render_scope.py` panels (update `tests/test_refresh_scopes.py`), theme roles only, dialogs via `ui/dialogs/messages.py`, profile files versioned (additive fields only), Qt-free `midi/` and `sound/` untouched.

## Builder decisions (my calls, not the user's)
- Internal naming `*_on` for A/F (opposite polarity to `*_off`).
- Tremolo is a separate object per keyboard, not a `Voice`.
- Tremolo "Accessoires" section layout details, coupler block headers, and exact visual styling of the 30x30 tiles left to the builder.
- Default for combinations recalled: tremolo state stored/applied like voices.

## Resolved after builder check (my calls unless marked)
- **Tremolo MIDI:** model-only toggle with no `ControlKey` and no engine confirmation (same as cancelers). A click applies instantly; if an assignment exists, the host/devices get unconfirmed state feedback (Note On/Off, velocity 127) and incoming Note On/Off on the assigned channel/note toggles it. Unassigned = nothing is sent. Bypasses `build_routes`/`request_change`; changes live in `AssignmentFeedback` and `MidiService._emit_assignment_message`.
- **Tremolo in Crescendo/Generals/combinations:** treated exactly like a voice: part of the Crescendo effective-state merge and `_crescendo_state_snapshot`, suppress/silent handling under a General, exclusive Generals, overridden on combination recall. New `tremolo_*` keys are additive in profile/combination files (no version bump; missing = off).
- **Coupler defaults:** a coupler with no stored state gets the default (unison same-keyboard ON, others OFF); stored states, including explicit OFF, are kept as they are. Startup send goes to devices with a MIDI OUT and to the host unconfirmed (no confirm/timeout flow).
- **Voice on several keyboards:** same rule as R/M today: the voice is cancelled if any keyboard carrying it has its group (A/F) off, or the general switch is off.
- **Crescendo auto-fill:** checking a cell overwrites all later cells in that row; unchecking touches only that cell; applies to voice, coupler and tremolo rows. A new stage copies the previous stage (all off when it is the first).
- **Console/Registers placement:** A/F sit exactly where R/M are, in both the Console (general panel and per-keyboard row) and the Registers tab. R/M also become 30x30 letter tiles; the canceler-row width reserve in `console_layout.py` and its tests are adapted accordingly.

## Left to the builder
Exact code placement per the component layout, migration of coupler defaults for existing profiles (existing stored states are kept; defaults apply only where no state is stored), tests.
