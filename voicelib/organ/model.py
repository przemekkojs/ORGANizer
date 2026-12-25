"""What a definition says about an organ, independent of the file format."""
from dataclasses import dataclass

# Preference of the default perspective; otherwise the first alphabetically.
_DEFAULT_PERSPECTIVES = ("front", "close", "direct", "near")


@dataclass(frozen=True)
class KeyboardInfo:
    keyboard_id: int
    name: str
    notes: tuple[int, ...]
    division_ids: tuple[int, ...]


@dataclass(frozen=True)
class DivisionInfo:
    division_id: int
    name: str
    input_notes: tuple[int, ...]
    anches: bool


@dataclass(frozen=True)
class SampleRef:
    sample_id: int
    package_id: int
    path: str
    pitch_method: int
    pitch_harmonic: float | None
    pitch_note: int | None
    pitch_value: float | None


@dataclass(frozen=True)
class Position:
    type: int
    value: float | None


@dataclass(frozen=True)
class AttackChoice:
    uid: int
    sample: SampleRef
    start: Position
    end: Position
    loop_crossfade_ms: float | None


@dataclass(frozen=True)
class ReleaseChoice:
    uid: int
    sample: SampleRef
    start: Position
    end: Position
    crossfade_ms: float | None
    auto_scale: bool
    phase_align: bool
    max_hold_ms: float | None = None  # longest hold it is meant for


@dataclass(frozen=True)
class LayerChoice:
    layer_id: int
    gain_db: float
    attack: AttackChoice | None
    release: ReleaseChoice | None
    short_releases: tuple[ReleaseChoice, ...] = ()  # ascending max_hold_ms


@dataclass(frozen=True)
class PipeRef:
    pipe_id: int
    rank_id: int
    note: int
    harmonic: float | None
    tuning_scheme: int
    tuning_deviation: float | None
    layers: tuple[LayerChoice, ...]


@dataclass(frozen=True)
class RankInfo:
    rank_id: int
    name: str
    perspective: str | None
    tremmed: bool
    noise: bool


@dataclass(frozen=True)
class StopInfo:
    stop_id: int
    raw_name: str
    name: str
    division_id: int | None
    keyboard_id: int | None
    keys: dict[int, tuple[PipeRef, ...]]  # all ranks, before rank filtering
    noise: bool
    noise_role: str | None = None  # "blower" | "stop" | "key": a noise voice
    perspective: str | None = None  # of a noise voice


@dataclass(frozen=True)
class TremulantInfo:
    tremulant_id: int
    name: str
    frequency_hz: float | None
    keyboard_ids: tuple[int, ...]


@dataclass(frozen=True)
class OrganStructure:
    general: dict[str, str]
    version: str
    keyboards: tuple[KeyboardInfo, ...]
    divisions: dict[int, DivisionInfo]
    ranks: dict[int, RankInfo]
    stops: tuple[StopInfo, ...]
    enclosures: dict[int, str]
    stop_enclosure: dict[int, int]
    tremulants: tuple[TremulantInfo, ...]
    required_packages: dict[int, str]
    unknown_fields: dict[str, set[str]]
    gain_db: float
    noise_stops: tuple[StopInfo, ...] = ()  # voices made of noise ranks, per perspective

    def perspectives(self) -> tuple[str, ...]:
        return tuple(sorted({r.perspective for r in self.ranks.values()
                             if r.perspective and not r.noise and not r.tremmed}))

    def default_perspective(self) -> str | None:
        found = self.perspectives()
        return next((p for p in _DEFAULT_PERSPECTIVES if p in found),
                    found[0] if found else None)

    def filtered_keys(self, stop: StopInfo, perspective: str | None, *,
                      keep_noise: bool = False) -> dict[int, tuple[PipeRef, ...]]:
        """The stop's keys without noise, tremmed and other-perspective ranks."""
        def wanted(pipe: PipeRef) -> bool:
            rank = self.ranks[pipe.rank_id]
            return ((keep_noise or not rank.noise) and not rank.tremmed
                    and rank.perspective in (None, perspective))

        kept = {key: tuple(filter(wanted, pipes)) for key, pipes in stop.keys.items()}
        return {key: pipes for key, pipes in kept.items() if pipes}

    def tremmed_partners(self, stop: StopInfo, keys: dict[int, tuple[PipeRef, ...]],
                         perspective: str | None) -> dict[int, PipeRef]:
        """Pipe id -> the stop's tremmed recording of it: same key and harmonic."""
        result: dict[int, PipeRef] = {}
        for key, pipes in keys.items():
            spare = [p for p in stop.keys.get(key, ())
                     if self.ranks[p.rank_id].tremmed
                     and self.ranks[p.rank_id].perspective in (None, perspective)]
            for pipe in pipes:
                found = next((p for p in spare if p.harmonic == pipe.harmonic), None)
                if found is not None:
                    spare.remove(found)
                    result.setdefault(pipe.pipe_id, found)
        return result
