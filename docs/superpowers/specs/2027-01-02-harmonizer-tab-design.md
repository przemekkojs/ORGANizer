# Harmonizer tab

2027-01-02. Approved by the owner. "(owner)" = asked or decided by the owner,
"(call)" = chosen while writing. The chords come from the algorithm of
`2027-01-01-harmonizer-algorithm-design.md`.

## Intent

An organist plays a hymn melody at Mass and ORGANizer adds the accompaniment
live. Whoever wants to play everything again simply stops playing the Solo
manual (owner).

## The tab

```
Harmonizer
  [ ] Enabled
  Solo:      [ II      v]     melody manual (owner)
  Chords:    [ I       v]     chord manual (owner)
  Bass:      [ Pedal   v]     bass voice (owner)
  Key:       [ C v] [ major v]
  [ End of phrase ]   [Assign MIDI...]
```

Nothing else in this version (owner). The key and "End of phrase" are there
because the algorithm needs them (call).

## Behaviour

- Only keys pressed on the Solo keyboard itself are read; couplers into Solo
  are not, so the accompaniment cannot feed itself.
- The chord goes to Chords and the bass to Bass, as if those keys were pressed:
  their registration, couplers and the transposer apply. It works with
  Hauptwerk and with the built-in engine.
- The newest Solo key is the melody; releasing the last one releases the
  accompaniment. Panic, switching off, a rescan and an unplugged device release
  it too.
- Console: an on/off button and "End of phrase" (owner: a Console button), in a
  row of their own shown once the three keyboards are chosen (call: the row of
  recording buttons has no room left).
- "End of phrase" can be assigned to a MIDI piston. On/off cannot (call).
- The three keyboards and the key are saved in the profile; the harmonizer is
  always off after a start or a profile load.
- It cannot be switched on unless Solo, Chords and Bass are three keyboards on
  three different channels. If that stops being true it switches itself off.
- Only the full edition has it (call, the owner asked for "not all").

## Approaches

| | Approach | Trade-off |
|---|---|---|
| **A** | **Add the accompaniment in the MIDI layer, as held keys** (chosen) | Host, built-in engine, couplers and recorder all hear it; the chord is computed on the input thread |
| B | Only the built-in sound engine plays it | Simple, but Hauptwerk stays silent |

## Not in this version

A choice of voice count, assignable keyboards beyond these three, rhythm,
modulation, church modes, and a button to switch it on from a piston.
