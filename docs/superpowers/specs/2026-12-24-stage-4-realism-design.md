# Stage 4: sample realism — design

Status: approved by the owner on 2026-12-25, after checking the installed sample sets.

## Why

The importer drops tremmed ranks and noise ranks and keeps one loop. The tremolo is a generic LFO,
long notes repeat audibly, and there is no blower, stop or key noise.

## Design

**Recorded tremulant.** A tremmed rank matching a normal rank (same stop, key, harmonic and
perspective) is imported as `tremmed: {attack, release}` on the layer. With the keyboard's Tremolo
on, such a voice plays the recordings and ignores the LFO (also its pitch and tone parts); other
voices and keys without a recording keep the LFO. Toggling restarts the held notes of the voices that
have recordings. The rate and depth sliders do not affect recordings. Import option "Import recorded
tremulant" (default on).

**Loops.** An attack gains `loops: [[start, end], ...]` (the 8 longest, written when there is more
than one; `loop` stays the longest). After each jump back the engine picks at random which loop end
it plays to next; each loop has its own baked crossfade.

**Noises.** No installed set has a noise *stop*: noises are ranks. The importer makes them **noise
voices** (`noise_role` in `.voice`):

- `blower`: a blower, motor or wind rank, or the blower file of a mixed "Noises" rank. Loops while
  the engine plays and the voice is drawn.
- `stop`: the "stop action" / "drawstop" ranks. One shot when registers change while the voice is
  drawn; the release rank's sound when registers were only switched off. Changes within 150 ms make
  one noise.
- `key`: the "key action" / "key on/off" / "tracker" ranks, one voice per keyboard, one pipe per
  key. One shot at each key press and release of that keyboard while the voice is drawn.

The keyboard is guessed from the rank name (P/Ped, roman or manual numbers, HW/SW/PO...), else the
first keyboard. Other noises (ambient, shutters, tremulant mechanism, pistons) are not imported. The
user can change the role in the Registers voice menu ("Noise role"). The preview has "Import noises"
(default on). A voice with a role never sounds as a pipe.

**Left out** (no installed set has the data): repeat attacks, the "Import multiple attacks" checkbox
(decided 2026-12-24, withdrawn 2026-12-25) and velocity attacks.

`.voice` stays version 1 (additive keys). Sets must be imported again.

## Cost

Measured on the installed sets (16 bit): tremulant only Erfurt, up to +1.6 GiB on 10.6; several
loops Caen +0.36 GiB, St. Maximin about +0.2; noises 100–230 MiB per set, Erfurt up to 890 MiB (all
perspectives).

## Known limits

Erfurt's mixed "Noises" rank has no file named after a blower, so no blower there. StAnnesMoseley's
noises are `.hbw` files and stay unreadable. Coupled notes also make key noise.
