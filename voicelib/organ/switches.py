"""Find the stops and keys of pipes by walking the switch network backwards.

Used by definitions without StopRank: each pipe has a pallet switch.
"""
from collections import defaultdict

from voicelib.odf.reader import OdfDocument

_NOTHING = (frozenset(), frozenset())


def _switches(doc: OdfDocument, type: str, attr: str):
    """(switch id, record value) of the records that have both."""
    for record in doc.records(type):
        switch_id, value = record.int("switch_id"), record.int(attr)
        if switch_id is not None and value is not None:
            yield switch_id, value


class SwitchWalker:
    """Which stops and key notes lie upstream of a switch."""

    def __init__(self, doc: OdfDocument):
        self._into: dict[int, list[tuple[int, int | None]]] = defaultdict(list)
        for link in doc.records("SwitchLinkage"):
            source, dest = link.int("source_switch_id"), link.int("dest_switch_id")
            if source is not None and dest is not None:
                self._into[dest].append((source, link.int("condition_switch_id")))
        self._stop_switch: dict[int, int] = {}
        for switch_id, stop_id in _switches(doc, "Stop", "stop_id"):
            self._stop_switch.setdefault(switch_id, stop_id)
        self._key_switch: dict[int, int] = {}
        for type in ("DivisionInput", "KeyboardKey"):  # first one wins
            for switch_id, note in _switches(doc, type, "note"):
                if 0 <= note < 128:
                    self._key_switch.setdefault(switch_id, note)
        self._memo: dict[int, tuple[frozenset[int], frozenset[int]]] = {}

    def walk(self, switch_id: int) -> tuple[frozenset[int], frozenset[int]]:
        """(stop ids, key notes); expansion ends at stop and key switches."""
        if switch_id not in self._memo:
            self._solve(switch_id)
        return self._memo[switch_id]

    def _upstream(self, switch_id: int) -> list[int]:
        if switch_id in self._stop_switch or switch_id in self._key_switch:
            return []
        return [s for link in self._into.get(switch_id, ()) for s in link if s is not None]

    def _solve(self, root: int) -> None:
        # Iterative Tarjan: the members of a cycle share one result.
        order, low, open_ = {}, {}, []
        work = []

        def enter(switch_id):
            order[switch_id] = low[switch_id] = len(order)
            open_.append(switch_id)
            upstream = self._upstream(switch_id)
            work.append((switch_id, upstream, iter(upstream)))

        enter(root)
        while work:
            switch_id, _, remaining = work[-1]
            for source in remaining:
                if source in self._memo:
                    continue
                if source not in order:
                    enter(source)
                    break
                low[switch_id] = min(low[switch_id], order[source])
            else:
                work.pop()
                if work:
                    parent = work[-1][0]
                    low[parent] = min(low[parent], low[switch_id])
                if low[switch_id] == order[switch_id]:
                    start = open_.index(switch_id)
                    self._close(open_[start:])
                    del open_[start:]

    def _close(self, members: list[int]) -> None:
        """Store the result of a cycle (or single switch) whose upstream is known."""
        found = set()
        for switch_id in members:
            stop = self._stop_switch.get(switch_id)
            note = self._key_switch.get(switch_id)
            if stop is not None or note is not None:
                found.add((frozenset() if stop is None else frozenset((stop,)),
                           frozenset() if note is None else frozenset((note,))))
            found.update(self._memo[s] for s in self._upstream(switch_id) if s in self._memo)
        found.discard(_NOTHING)
        if len(found) == 1:
            result = found.pop()  # shared, most chains pass results through
        else:
            result = (frozenset().union(*(stops for stops, _ in found)),
                      frozenset().union(*(notes for _, notes in found)))
        for switch_id in members:
            self._memo[switch_id] = result


def walk_pallets(doc: OdfDocument) -> dict[int, dict[int, list[int]]]:
    """stop id -> key note -> pipe ids, for the pipes whose pallet reaches a stop."""
    walker = SwitchWalker(doc)
    result = defaultdict(lambda: defaultdict(list))
    for pipe in doc.records("Pipe_SoundEngine01"):
        pipe_id, pallet = pipe.int("pipe_id"), pipe.int("pallet_switch_id")
        if pipe_id is None or pallet is None:
            continue
        stops, notes = walker.walk(pallet)
        if stops:
            key = min(notes) if notes else pipe.int("note", 60)
            for stop_id in stops:
                result[stop_id][key].append(pipe_id)
    return {stop_id: dict(keys) for stop_id, keys in result.items()}
