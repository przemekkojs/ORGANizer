"""Noise ranks (blower, stop action, key action) turned into voices.

Definitions reach their noises through switches, not stops, so the importer
offers one voice per noise: the blower, the stop noise, and one key noise per
keyboard. A voice's "release" is the sound of the key or knob going back.
"""
from dataclasses import replace

from voicelib.names import noise_keyboard, noise_kind, noise_pair_name
from voicelib.organ.model import (KeyboardInfo, LayerChoice, PipeRef, RankInfo,
                                  ReleaseChoice, StopInfo)

_BLANK = "blank"


def _off_sample(layer: LayerChoice) -> ReleaseChoice | None:
    """What a release rank sounds: its attack, or its release when the attack
    is a silent loop."""
    attack = layer.attack
    if attack is None:
        return layer.release
    if _BLANK in attack.sample.path.casefold() and layer.release is not None:
        return layer.release
    return ReleaseChoice(attack.uid, attack.sample, attack.start, attack.end, None, False, False)


def _with_release(pipe: PipeRef, off: PipeRef | None) -> PipeRef:
    """The press pipe carrying the release rank's sound as its release."""
    layers = []
    for index, layer in enumerate(pipe.layers):
        partner = off.layers[index] if off and index < len(off.layers) else None
        layers.append(replace(layer, release=None if partner is None else _off_sample(partner),
                              short_releases=()))
    return replace(pipe, layers=tuple(layers))


def _is_blower_pipe(pipe: PipeRef) -> bool:
    return any(layer.attack is not None
               and noise_kind(layer.attack.sample.path.rsplit("/", 1)[-1])[0] == "blower"
               for layer in pipe.layers)


def noise_stops(ranks: dict[int, RankInfo], pipes, keyboards: tuple[KeyboardInfo, ...],
                stops: tuple[StopInfo, ...]) -> tuple[StopInfo, ...]:
    """Their stop ids are negative (minus the press rank), so they stay the same
    between imports of a set."""
    notes_of: dict[int, list[int]] = {}
    for rank_id, note in pipes.by_rank_note:
        notes_of.setdefault(rank_id, []).append(note)

    def of_rank(rank_id: int) -> dict[int, PipeRef]:
        return {note: pipes.get(pipes.by_rank_note[rank_id, note][0])
                for note in sorted(notes_of.get(rank_id, ()))}

    played = {s.keyboard_id for s in stops if s.keyboard_id is not None and not s.noise}
    boards = tuple((k.keyboard_id, k.name) for k in keyboards)
    first = next((i for i, _ in boards if i in played), None)
    names = dict(boards)
    # a rank that already has its own noise stop is offered as that stop
    taken = {pipe.rank_id for s in stops if s.noise
             for refs in s.keys.values() for pipe in refs}

    pairs: dict[tuple, list] = {}  # (perspective, pair name) -> [press, release]
    for rank in ranks.values():
        kind, released = noise_kind(rank.name) if rank.noise else (None, False)
        if kind is None or rank.rank_id not in notes_of or rank.rank_id in taken:
            continue
        found = pairs.setdefault((rank.perspective, noise_pair_name(rank.name)), [None, None])
        found[released] = (kind, rank)

    result = []
    for (perspective, _), (press, release) in pairs.items():
        if press is None:
            continue
        kind, rank = press
        found = of_rank(rank.rank_id)
        if kind == "mixed":
            found = {note: pipe for note, pipe in found.items() if _is_blower_pipe(pipe)}
            kind = "blower"
        if kind == "blower":
            found = dict(list(found.items())[:1])
        off = of_rank(release[1].rank_id) if release else {}
        keys = {note: (_with_release(pipe, off.get(note)),) for note, pipe in found.items()}
        if not keys:
            continue
        keyboard = first
        if kind != "blower":
            keyboard = noise_keyboard(rank.name, boards) or first
        label = {"blower": "Blower", "stop": "Stop noise", "key": "Key noise"}[kind]
        if kind == "key" and keyboard in names:
            label = f"{label} {names[keyboard]}"
        result.append(StopInfo(-rank.rank_id, rank.name, label, None, keyboard, keys, True,
                               kind, perspective))
    return tuple(sorted(result, key=lambda s: -s.stop_id))
