"""Auto volume: the chord that is played and the master it leads to (Qt-free).

The measured peak is the engine's output before the limiter and after the
master, so the master scales it linearly."""
from __future__ import annotations

TARGET_PEAK = 10 ** (-1.5 / 20)
MEASURE_MS = 5000
PEDAL_NOTES = (36, 48)
MANUAL_NOTES = (48, 52, 55, 60, 64, 67, 72, 76, 79, 84)
_SILENT_PEAK = 0.001


def new_master(master: float, peak: float) -> float | None:
    """The master that puts ``peak`` at the target, or ``None`` without a signal."""
    if peak <= _SILENT_PEAK or master <= 0:
        return None
    return min(1.0, master * TARGET_PEAK / peak)


def chord(keyboards) -> list[tuple[int, int]]:
    """The (channel, note) keys to hold: the pedal's octave and, on every
    manual, a wide C major (tutti with all couplers)."""
    return list(dict.fromkeys(
        (int(keyboard.channel), note)
        for keyboard in keyboards
        for note in (PEDAL_NOTES if keyboard.keyboard_type == "Pedal" else MANUAL_NOTES)))
