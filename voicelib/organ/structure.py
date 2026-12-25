"""Build the organ structure from a definition.

Records with missing ids or dangling references are skipped.
"""
import math
from collections import Counter, defaultdict
from collections.abc import Callable
from fractions import Fraction

from voicelib.names import (clean_stop_name, footage_from_harmonic, guess_voice_type,
                            is_anches_division, is_noise, parse_footage, rank_perspective)
from voicelib.odf.reader import OdfDocument, Record
from voicelib.organ.noises import noise_stops
from voicelib.organ.model import (AttackChoice, DivisionInfo, KeyboardInfo, LayerChoice,
                                  OrganStructure, PipeRef, Position, RankInfo, ReleaseChoice,
                                  SampleRef, StopInfo, TremulantInfo)
from voicelib.organ.switches import walk_pallets
from voicelib.wav import WavInfo

PalletWalker = Callable[[OdfDocument], dict[int, dict[int, list[int]]]]

_MIDI_NOTES = range(128)
_DEFAULT_INPUT_NOTES = range(36, 97)

_MAX_SHORT_RELEASES = 3  # besides the longest one


def _finite(record: Record, attr: str, default: float | None = None) -> float | None:
    value = record.float(attr)
    return value if value is not None and math.isfinite(value) else default


def _by_id(doc: OdfDocument, type: str, attr: str) -> dict[int, Record]:
    result = {}
    for record in doc.records(type):
        key = record.int(attr)
        if key is not None:
            result.setdefault(key, record)
    return result


def _grouped(doc: OdfDocument, type: str, attr: str) -> dict[int, list[Record]]:
    result = defaultdict(list)
    for record in doc.records(type):
        key = record.int(attr)
        if key is not None:
            result[key].append(record)
    return result


def _span(first: int, count: int) -> range:
    """`count` notes from `first`, limited to MIDI notes."""
    return range(max(first, 0), min(first + max(count, 0), _MIDI_NOTES.stop))


def _position(record: Record, which: str, default_type: int) -> Position:
    return Position(record.int(f"{which}_type", default_type),
                    _finite(record, f"{which}_value"))


class _Pipes:
    """Pipes with their chosen samples, built on first use."""

    def __init__(self, doc: OdfDocument, rank_ids: set[int], gain_db: float):
        self._records = {
            pipe_id: record
            for pipe_id, record in _by_id(doc, "Pipe_SoundEngine01", "pipe_id").items()
            if record.int("rank_id") in rank_ids}
        self.by_rank_note = defaultdict(list)
        for pipe_id, record in self._records.items():
            self.by_rank_note[record.int("rank_id"), record.int("note", 60)].append(pipe_id)
        self._layers = _grouped(doc, "Pipe_SoundEngine01_Layer", "pipe_id")
        self._attacks = _grouped(doc, "Pipe_SoundEngine01_AttackSample", "layer_id")
        self._releases = _grouped(doc, "Pipe_SoundEngine01_ReleaseSample", "layer_id")
        self._samples = _by_id(doc, "Sample", "sample_id")
        self._controls = _by_id(doc, "ContinuousControl", "control_id")
        self._gain_db = gain_db
        self._cache: dict[int, PipeRef] = {}

    def __contains__(self, pipe_id: int) -> bool:
        return pipe_id in self._records

    def get(self, pipe_id: int) -> PipeRef:
        if pipe_id not in self._cache:
            record = self._records[pipe_id]
            layers = sorted((layer for layer in self._layers.get(pipe_id, ())
                             if layer.int("layer_id") is not None),
                            key=lambda layer: layer.int("layer_id"))
            self._cache[pipe_id] = PipeRef(
                pipe_id, record.int("rank_id"), record.int("note", 60),
                _finite(record, "harmonic"), record.int("tuning_scheme", 1),
                _finite(record, "tuning_deviation"), tuple(map(self._layer, layers)))
        return self._cache[pipe_id]

    def _layer(self, record: Record) -> LayerChoice:
        layer_id = record.int("layer_id")
        return LayerChoice(layer_id, self._gain_db + _finite(record, "gain_db", 0.0),
                           self._attack(layer_id, record.int("attack_control_id")),
                           *self._release(layer_id))

    def _usable(self, records: list[Record]) -> list[tuple[int, Record, SampleRef]]:
        """(uid, record, sample) of the records that have both."""
        result = []
        for record in records:
            uid = record.int("uid")
            sample = self._sample(record.int("sample_id"))
            if uid is not None and sample is not None:
                result.append((uid, record, sample))
        return result

    def _sample(self, sample_id: int | None) -> SampleRef | None:
        record = self._samples.get(sample_id)
        if record is None:
            return None
        package_id, path = record.int("package_id"), record.get("path")
        if package_id is None or not path:
            return None
        return SampleRef(sample_id, package_id, path, record.int("pitch_method", 1),
                         _finite(record, "pitch_harmonic"), record.int("pitch_note"),
                         _finite(record, "pitch_value"))

    def _attack(self, layer_id: int, control_id: int | None) -> AttackChoice | None:
        attacks = self._usable(self._attacks.get(layer_id, []))
        if not attacks:
            return None
        control = self._controls.get(control_id)
        value = 127 if control is None else control.int("default_value", 0)

        def order(item):
            return item[1].int("max_control_value", 127), item[0]

        candidates = [a for a in attacks
                      if not a[1].has("highest_velocity") and not a[1].has("min_ms_since_close")
                      and order(a)[0] >= value]
        uid, record, sample = min(candidates or attacks, key=order)
        return AttackChoice(uid, sample, _position(record, "start", 1),
                            _position(record, "end", 6), _finite(record, "loop_crossfade_ms"))

    def _release(self, layer_id: int) -> tuple[ReleaseChoice | None,
                                              tuple[ReleaseChoice, ...]]:
        """(the release of the longest hold, those of shorter holds ascending)."""
        releases = self._usable(self._releases.get(layer_id, []))
        if not releases:
            return None, ()

        def hold(item):  # no limit beats any limit
            return _finite(item[1], "max_key_release_ms", math.inf)

        longest = min(releases, key=lambda item: (-hold(item), item[0]))
        by_hold = {}
        for item in sorted(releases, key=lambda item: item[0]):
            if 0 < hold(item) < hold(longest):
                by_hold.setdefault(hold(item), item)
        short = [by_hold[limit] for limit in sorted(by_hold)]
        if len(short) > _MAX_SHORT_RELEASES:  # keep both ends and spread the rest
            step = (len(short) - 1) / (_MAX_SHORT_RELEASES - 1)
            short = [short[round(i * step)] for i in range(_MAX_SHORT_RELEASES)]
        return (_release_choice(longest, hold(longest)),
                tuple(_release_choice(item, hold(item)) for item in short))


def _release_choice(item: tuple[int, Record, SampleRef], hold: float) -> ReleaseChoice:
    uid, record, sample = item
    return ReleaseChoice(uid, sample, _position(record, "start", 1),
                         _position(record, "end", 6),
                         _finite(record, "release_crossfade_ms"),
                         record.flag("auto_scale", True), record.flag("phase_align"),
                         hold if math.isfinite(hold) else None)


def _keyboards(doc: OdfDocument, divisions: set[int]) -> tuple[KeyboardInfo, ...]:
    keys = _grouped(doc, "KeyboardKey", "keyboard_id")
    actions = _grouped(doc, "KeyAction", "source_keyboard_id")
    result = []
    for keyboard_id, record in sorted(_by_id(doc, "Keyboard", "keyboard_id").items()):
        if record.flag("generate_keys", True):
            notes = _span(record.int("first_note", 36), record.int("key_count", 61))
        else:
            notes = sorted({k.int("note", 60) for k in keys.get(keyboard_id, ())}
                           & set(_MIDI_NOTES))
        played = [record.int("division_id"), record.int("second_division_id")]
        played += [a.int("dest_division_id") for a in actions.get(keyboard_id, ())
                   if not a.has("condition_switch_id")]
        result.append(KeyboardInfo(
            keyboard_id, record.get("name", ""), tuple(notes),
            tuple(dict.fromkeys(d for d in played if d in divisions))))
    return tuple(result)


def _input_notes(division_id: int, record: Record, inputs: list[Record],
                 keyboards: tuple[KeyboardInfo, ...]) -> tuple[int, ...]:
    notes = {i.int("note", 60) for i in inputs} & set(_MIDI_NOTES)
    if not notes:
        first, count = record.int("first_input_note"), record.int("input_count")
        if first is not None and count is not None:
            notes = set(_span(first, count))
    if not notes:
        notes = {n for k in keyboards if division_id in k.division_ids for n in k.notes}
    return tuple(sorted(notes or _DEFAULT_INPUT_NOTES))


def _divisions(doc: OdfDocument) -> tuple[tuple[KeyboardInfo, ...], dict[int, DivisionInfo]]:
    records = _by_id(doc, "Division", "division_id")
    keyboards = _keyboards(doc, set(records))
    inputs = _grouped(doc, "DivisionInput", "division_id")
    divisions = {}
    for division_id, record in records.items():
        name = record.get("name", "")
        divisions[division_id] = DivisionInfo(
            division_id, name,
            _input_notes(division_id, record, inputs.get(division_id, []), keyboards),
            is_anches_division(name))
    return keyboards, divisions


def _ranks(doc: OdfDocument) -> dict[int, RankInfo]:
    result = {}
    for rank_id, record in _by_id(doc, "Rank", "rank_id").items():
        name = record.get("name", "")
        perspective, tremmed = rank_perspective(name)
        result[rank_id] = RankInfo(rank_id, name, perspective, tremmed, is_noise(name))
    return result


def _stops(doc: OdfDocument, keyboards: tuple[KeyboardInfo, ...],
           divisions: dict[int, DivisionInfo], ranks: dict[int, RankInfo], pipes: _Pipes,
           walked: dict[int, dict[int, list[int]]]) -> tuple[StopInfo, ...]:
    stop_ranks = _grouped(doc, "StopRank", "stop_id")
    result = []
    for stop_id, record in _by_id(doc, "Stop", "stop_id").items():
        division = divisions.get(record.int("division_id"))
        found = defaultdict(dict)  # key -> pipe ids in order, without repeats
        for row in stop_ranks.get(stop_id, ()) if division else ():
            rank_id = row.int("rank_id")
            first = row.int("first_input_note", 36)
            count = row.int("input_count")
            increment = row.int("note_increment", 0)
            for key in division.input_notes:
                if key >= first and (count is None or key < first + count):
                    for pipe_id in pipes.by_rank_note.get((rank_id, key + increment), ()):
                        found[key][pipe_id] = None
        for key, pipe_ids in walked.get(stop_id, {}).items():
            for pipe_id in pipe_ids:
                if pipe_id in pipes:
                    found[key][pipe_id] = None

        keys = {key: tuple(map(pipes.get, found[key])) for key in sorted(found)}
        used = {pipe.rank_id for refs in keys.values() for pipe in refs}
        raw_name = record.get("name", "")
        division_id = division.division_id if division else None
        keyboard_id = next((k.keyboard_id for k in keyboards
                            if division_id in k.division_ids), None)
        noise = is_noise(raw_name) or (bool(used) and all(ranks[r].noise for r in used))
        result.append(StopInfo(stop_id, raw_name, clean_stop_name(raw_name), division_id,
                               keyboard_id, keys, noise))
    return tuple(result)


def _pipe_ids(stop: StopInfo) -> set[int]:
    return {pipe.pipe_id for refs in stop.keys.values() for pipe in refs}


def _stop_enclosures(doc: OdfDocument, enclosures: dict[int, str],
                     stops: tuple[StopInfo, ...]) -> dict[int, int]:
    of_pipe = {r.int("pipe_id"): r.int("enclosure_id") for r in doc.records("EnclosurePipe")
               if r.int("enclosure_id") in enclosures}
    result = {}
    for stop in stops:
        counts = Counter(of_pipe[p] for p in _pipe_ids(stop) if p in of_pipe)
        if counts:
            result[stop.stop_id] = min(counts, key=lambda e: (-counts[e], e))
    return result


def _tremulants(doc: OdfDocument, stops: tuple[StopInfo, ...]) -> tuple[TremulantInfo, ...]:
    waveforms = _by_id(doc, "TremulantWaveform", "waveform_id")
    shaken = defaultdict(set)  # tremulant id -> pipe ids
    for record in doc.records("TremulantWaveformPipe"):
        waveform = waveforms.get(record.int("waveform_id"))
        if waveform is not None:
            shaken[waveform.int("tremulant_id")].add(record.int("pipe_id"))
    of_stop = [(stop.keyboard_id, _pipe_ids(stop)) for stop in stops
               if stop.keyboard_id is not None]
    result = []
    for tremulant_id, record in _by_id(doc, "Tremulant", "tremulant_id").items():
        pipe_ids = shaken.get(tremulant_id, set())
        keyboard_ids = {keyboard for keyboard, ids in of_stop if ids & pipe_ids}
        result.append(TremulantInfo(tremulant_id, record.get("name", ""),
                                    _finite(record, "frequency_hz"),
                                    tuple(sorted(keyboard_ids))))
    return tuple(result)


def _general_gain_db(general: dict[str, str]) -> float:
    try:
        value = float(general.get("AudioOut_AmplitudeLevelAdjustDecibels", 0))
    except ValueError:
        return 0.0
    return value if math.isfinite(value) else 0.0


def build_structure(doc: OdfDocument, *,
                    switch_walker: PalletWalker | None = walk_pallets) -> OrganStructure:
    """`switch_walker` adds pipes reached through switches (stop -> key -> pipe ids);
    None skips the walk."""
    gain_db = _general_gain_db(doc.general)
    keyboards, divisions = _divisions(doc)
    ranks = _ranks(doc)
    pipes = _Pipes(doc, set(ranks), gain_db)
    walked = switch_walker(doc) if switch_walker else {}
    stops = _stops(doc, keyboards, divisions, ranks, pipes, walked)
    noises = noise_stops(ranks, pipes, keyboards, stops)
    enclosures = {i: r.get("name", "")
                  for i, r in _by_id(doc, "Enclosure", "enclosure_id").items()}
    packages = {i: r.get("name", "") for i, r
                in _by_id(doc, "RequiredInstallationPackage", "package_id").items()}
    return OrganStructure(
        dict(doc.general), doc.version, keyboards, divisions, ranks, stops, enclosures,
        _stop_enclosures(doc, enclosures, stops), _tremulants(doc, stops), packages,
        doc.unknown_fields(), gain_db, noises)


def stop_footage(stop: StopInfo,
                 keys: dict[int, tuple[PipeRef, ...]] | None = None) -> Fraction | None:
    """From the name; else (not for mixtures) from the harmonics at the lowest key."""
    footage = parse_footage(stop.name)
    if footage is not None:
        return footage
    keys = stop.keys if keys is None else keys
    if not keys or guess_voice_type(stop.name) == "mixture":
        return None
    harmonics = [p.harmonic for p in keys[min(keys)] if p.harmonic and p.harmonic > 0]
    try:
        return footage_from_harmonic(min(harmonics)) if harmonics else None
    except ValueError:
        return None


MAX_LOOPS = 8


def kept_loops(info: WavInfo, start: int, end: int,
               end_type: int) -> tuple[tuple[int, int], ...]:
    """The loops to keep, at most `MAX_LOOPS` of the longest, by position."""
    loops = [(loop.start, min(loop.end, info.frames)) for loop in info.loops
             if loop.start < min(loop.end, info.frames)]
    # a loop must lie in the attack; type 6 (end of file) sets no upper limit
    loops = [(first, last) for first, last in loops
             if first >= start and (end_type == 6 or last <= end)]
    loops.sort(key=lambda loop: (loop[0] - loop[1], -loop[1]))
    return tuple(sorted(loops[:MAX_LOOPS]))


def longest_loop(loops) -> tuple[int, int] | None:
    return max(loops, key=lambda loop: (loop[1] - loop[0], loop[1]), default=None)


def resolve_position(pos: Position, info: WavInfo, *, is_end: bool) -> int:
    """The frame of a sample position (exclusive for ends), within the data."""
    value, loops = pos.value, info.loops
    frame = None
    if pos.type == 1 and value is not None:  # cue marker
        frame = info.cues.get(int(value))
    elif pos.type == 2 and value is not None:
        frame = int(value)
    elif pos.type == 3 and value is not None:  # milliseconds
        # clamp first: round() overflows on infinity
        frame = round(max(0, min(value * info.sample_rate / 1000, info.frames)))
    elif pos.type == 4:
        frame = 0
    elif pos.type == 5 and loops:
        frame = loops[0].start
    elif pos.type == 6:
        frame = info.frames
    elif pos.type == 7 and loops:
        frame = loops[-1].end
    elif pos.type == 8 and loops:
        frame = loops[0].end
    if frame is None:
        frame = info.frames if is_end else 0
    return max(0, min(frame, info.frames))
