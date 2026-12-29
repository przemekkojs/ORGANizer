"""Hold counting for coupled notes.

Every physically held key (a *press*) owns a set of output notes: its own note
plus whatever the active couplers add. Each output note keeps a count of the
presses holding it, so a Note On is due only when the count goes 0 -> 1 and a
Note Off only when it returns to 0. Re-targeting a press (a coupler engaged or
released while the key is down) reports the same start/stop transitions.
"""

from collections import defaultdict, deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

PressKey = tuple[str, int, int]  # (device id, physical channel, note)
Output = tuple[int, int]  # (output logical channel, note)


@dataclass
class Press:
    velocity: int
    outputs: list[Output] = field(default_factory=list)


class NoteHoldTracker:
    def __init__(self) -> None:
        self._presses: dict[PressKey, deque[Press]] = defaultdict(deque)
        self._counts: dict[Output, int] = defaultdict(int)

    def held_keys(self) -> tuple[PressKey, ...]:
        return tuple(self._presses)

    def presses(self) -> list[tuple[PressKey, Press]]:
        return [(key, press) for key, held in self._presses.items() for press in held]

    def first_press(self, key: PressKey) -> Press | None:
        """The press ``release`` would drop next."""
        presses = self._presses.get(key)
        return presses[0] if presses else None

    def press(
        self, key: PressKey, velocity: int, outputs: Iterable[Output]
    ) -> list[Output]:
        """Record a press; return the outputs that just started sounding."""
        unique = list(dict.fromkeys(outputs))
        self._presses[key].append(Press(velocity, unique))
        return self._acquire(unique)

    def release(self, key: PressKey) -> tuple[Press, list[Output]] | None:
        """Drop the oldest press of ``key``; return it and the outputs that stopped."""
        presses = self._presses.get(key)
        if not presses:
            return None
        press = presses.popleft()
        if not presses:
            self._presses.pop(key, None)
        return press, self._drop(press.outputs)

    def retarget(
        self, outputs_for: Callable[[PressKey], list[Output]]
    ) -> tuple[list[tuple[PressKey, Press, list[Output]]], list[tuple[PressKey, Press, list[Output]]]]:
        """Recompute every held press; return (stopped, started) per press."""
        planned = []
        for key, presses in self._presses.items():
            wanted = list(dict.fromkeys(outputs_for(key)))
            for press in presses:
                planned.append((key, press, wanted))
        stopped = []
        for key, press, wanted in planned:
            removed = [out for out in press.outputs if out not in wanted]
            if removed:
                stopped.append((key, press, self._drop(removed)))
        started = []
        for key, press, wanted in planned:
            added = [out for out in wanted if out not in press.outputs]
            press.outputs = list(wanted)
            if added:
                started.append((key, press, self._acquire(added)))
        return stopped, started

    def drop_device(
        self, device_id: str, channels: Iterable[int] = ()
    ) -> list[Output]:
        """Forget every press of ``device_id``, and the outputs of other presses
        on ``channels``; return the outputs that stopped."""
        stopped: list[Output] = []
        for key in [key for key in self._presses if key[0] == device_id]:
            for press in self._presses.pop(key):
                stopped.extend(self._drop(press.outputs))
        channels = set(channels)
        for presses in self._presses.values():
            for press in presses:
                gone = [out for out in press.outputs if out[0] in channels]
                if gone:
                    stopped.extend(self._drop(gone))
                    press.outputs = [o for o in press.outputs if o not in gone]
        return stopped

    def clear(self) -> None:
        self._presses.clear()
        self._counts.clear()

    def count(self, output: Output) -> int:
        return self._counts.get(output, 0)

    def _acquire(self, outputs: Iterable[Output]) -> list[Output]:
        started = []
        for output in outputs:
            self._counts[output] += 1
            if self._counts[output] == 1:
                started.append(output)
        return started

    def _drop(self, outputs: Iterable[Output]) -> list[Output]:
        stopped = []
        for output in outputs:
            remaining = self._counts.get(output, 0) - 1
            if remaining <= 0:
                self._counts.pop(output, None)
                stopped.append(output)
            else:
                self._counts[output] = remaining
        return stopped
