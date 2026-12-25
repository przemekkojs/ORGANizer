"""What importing a definition would bring in, from the file headers only."""
import math
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path

from voicelib.names import format_footage, guess_voice_type
from voicelib.odf.reader import read_definition
from voicelib.organ.model import KeyboardInfo, OrganStructure, PipeRef, StopInfo, TremulantInfo
from voicelib.organ.structure import (build_structure, kept_loops, longest_loop,
                                      resolve_position, stop_footage)
from voicelib.pitch import (PitchSample, SourceTuning, estimate_tuning, layer_recorded_pitch,
                            nominal_hz, sounding_note, tuning_from_temperament)
from voicelib.progress import CancelToken, Progress, ProgressFn
from voicelib.source import SampleSetSource
from voicelib.temperament import find_set_temperament
from voicelib.wav import UnsupportedAudio, WavInfo, read_wav_info

_MAX_KEYBOARDS = 6
_MAX_VOICES = 256
_PARTIAL_MARGIN = 6  # semitones
_DEFINITION_SHARE = 0.8
_MISMATCH_CENTS = 25
_HBW_MAGIC = b"\xff\xff\xff\xff"

FileKey = tuple[int, str]  # package id, path
RangeKey = tuple[int, str, int, int]  # package id, path, start, end (frames)


@dataclass(frozen=True)
class Problem:
    severity: str  # "info" | "warning" | "error"
    code: str
    message: str
    voice_stop_id: int | None = None
    path: str | None = None


@dataclass
class VoicePreview:
    stop_id: int
    name: str
    raw_name: str
    voice_type: str
    footage: str | None
    anches: bool
    selected: bool
    noise: bool
    keyboard_id: int | None
    division: str
    enclosure_id: int | None
    keys: tuple[int, ...]
    partial_compass: bool
    layer_count: int
    files: frozenset[FileKey]
    bytes_16: int
    bytes_24: int
    problems: list[Problem]
    ranges: frozenset[RangeKey] = field(default=frozenset(), repr=False)
    # the same without the releases of short holds ("Import multiple releases" off)
    single_files: frozenset[FileKey] = frozenset()
    single_ranges: frozenset[RangeKey] = field(default=frozenset(), repr=False)
    single_bytes_16: int = 0
    single_bytes_24: int = 0
    # the recorded tremulant, on top ("Import recorded tremulant")
    tremmed_files: frozenset[FileKey] = frozenset()
    tremmed_ranges: frozenset[RangeKey] = field(default=frozenset(), repr=False)
    noise_role: str | None = None


@dataclass
class ImportPreview:
    source: SampleSetSource
    definition: Path
    organ: str
    organ_id: str
    builder: str
    supplier: str
    version: str
    perspectives: tuple[str, ...]
    perspective: str | None
    keyboards: tuple[KeyboardInfo, ...]
    enclosures: dict[int, str]
    keyboard_enclosure: dict[int, int]
    tremulants: tuple[TremulantInfo, ...]
    voices: list[VoicePreview]
    tuning: SourceTuning
    disk_bytes_selected: int
    ram_16_selected: int
    ram_24_selected: int
    problems: list[Problem]
    structure: OrganStructure
    wav_info: dict[FileKey, WavInfo | None] = field(default_factory=dict, repr=False)
    range_frames: dict[RangeKey, int] = field(default_factory=dict, repr=False)

    def recompute_totals(self, multiple_releases: bool = True, tremmed: bool = True) -> None:
        """RAM and disk of the selected voices; shared ranges and files count once."""
        chosen = [v for v in self.voices if v.selected]
        ranges = frozenset().union(
            *(v.ranges if multiple_releases else v.single_ranges for v in chosen),
            *(v.tremmed_ranges for v in chosen if tremmed))
        files = frozenset().union(
            *(v.files if multiple_releases else v.single_files for v in chosen),
            *(v.tremmed_files for v in chosen if tremmed))
        self.ram_16_selected, self.ram_24_selected = _ram(ranges, self.range_frames,
                                                          self.wav_info)
        self.disk_bytes_selected = sum(self.wav_info[f].file_size for f in files)
        self.problems = [p for p in self.problems if p.code != "too-many-voices"] + [
            p for p in _limits(self.voices) if p.code == "too-many-voices"]


def _ram(ranges, frames: dict[RangeKey, int], infos) -> tuple[int, int]:
    samples = sum(frames[r] * infos[r[0], r[1]].channels for r in ranges)
    return samples * 2, samples * 3


class _Headers:
    """Each file's header, read once; `errors` says why one is unusable."""

    def __init__(self, source: SampleSetSource):
        self._source = source
        self.info: dict[FileKey, WavInfo | None] = {}
        self.errors: dict[FileKey, tuple[str, str]] = {}  # (code, what is wrong)

    def read(self, key: FileKey) -> None:
        self.info[key] = None
        error = self._read(key)
        if error:
            self.errors[key] = error

    def _read(self, key: FileKey) -> tuple[str, str] | None:
        package_id, name = key
        if self._source.package_dir(package_id) is None:
            return "missing-package", f"package {package_id:06d} is not installed"
        path = self._source.sample_path(package_id, name)
        try:
            if path is None or not path.is_file():
                return "missing-file", "file not found"
            self.info[key] = read_wav_info(path)
        except UnsupportedAudio as error:
            if _is_hbw(path):
                return ("unsupported-audio",
                        "Hauptwerk's own audio format (.hbw) is not supported")
            return "unsupported-audio", f"unsupported audio ({error.reason})"
        except OSError as error:
            return "unreadable-audio", f"cannot be read ({error})"
        return None


def _is_hbw(path: Path) -> bool:
    if path.suffix.lower() == ".hbw":
        return True
    try:
        with open(path, "rb") as file:
            return file.read(4) == _HBW_MAGIC
    except OSError:
        return False


class _Issues:
    """One problem per voice and code, however many files or pipes have it."""

    def __init__(self):
        self._found: dict[str, list] = {}  # code -> [message, path, count]

    def add(self, code: str, message: str, path: str | None = None) -> None:
        self._found.setdefault(code, [message, path, 0])[2] += 1

    def problems(self, severity: str, stop_id: int) -> list[Problem]:
        result = []
        for code, (message, path, count) in self._found.items():
            text = message if path is None else f"{path}: {message}"
            if count > 1:
                text += f" ({count} times)"
            result.append(Problem(severity, code, text, stop_id, path))
        return result


def _layers(keys: dict[int, tuple[PipeRef, ...]]):
    return ((pipe, layer) for pipes in keys.values() for pipe in pipes
            for layer in pipe.layers)


def _sample_range(headers: _Headers, choice, frames: dict[RangeKey, int],
                  *, looped: bool) -> RangeKey:
    """The frames held in memory: an attack ends at its longest loop."""
    key = choice.sample.package_id, choice.sample.path
    info = headers.info[key]
    start = resolve_position(choice.start, info, is_end=False)
    end = resolve_position(choice.end, info, is_end=True)
    if looped:  # what the importer keeps
        loops = kept_loops(info, start, end, choice.end.type)
        if loops:
            end = (max(last for _, last in loops) if len(loops) > 1
                   else longest_loop(loops)[1])
    result = (*key, start, end)
    frames[result] = max(end - start, 0)
    return result


def _partial(keys, keyboard: KeyboardInfo | None) -> bool:
    if keyboard is None or not keyboard.notes:
        return False
    notes = keyboard.notes
    return (len(set(keys) & set(notes)) < len(notes)
            and (min(keys) - min(notes) > _PARTIAL_MARGIN
                 or max(notes) - max(keys) > _PARTIAL_MARGIN))


def _voice(structure: OrganStructure, stop: StopInfo, keys, tremmed: dict[int, PipeRef],
           headers: _Headers, frames: dict[RangeKey, int]) -> VoicePreview:
    issues = _Issues()
    files, ranges = set(), set()
    short_files, short_ranges = set(), set()
    layer_count = 0
    tremmed_files, tremmed_ranges = set(), set()

    def usable(sample) -> bool:
        error = headers.errors.get((sample.package_id, sample.path))
        if error:
            issues.add(*error, sample.path)
        return not error

    for _, layer in _layers(keys):
        if layer.attack is None:
            issues.add("no-attack", "a pipe layer has no attack sample")
            continue
        if not usable(layer.attack.sample):
            continue
        layer_count += 1
        attack = layer.attack.sample
        files.add((attack.package_id, attack.path))
        ranges.add(_sample_range(headers, layer.attack, frames, looped=True))
        # noise is recorded without loops and releases
        if not stop.noise and not headers.info[attack.package_id, attack.path].loops:
            issues.add("no-loop", "the attack has no loop", attack.path)
        if layer.release is None and not stop.noise:
            issues.add("no-release", "a pipe layer has no release sample")
        for choice in (layer.release, *layer.short_releases):
            if choice is not None and usable(choice.sample):
                release = choice.sample
                into = ((files, ranges) if choice is layer.release
                        else (short_files, short_ranges))
                into[0].add((release.package_id, release.path))
                into[1].add(_sample_range(headers, choice, frames, looped=False))

    for partner in tremmed.values():
        for layer in partner.layers:
            for choice, looped in ((layer.attack, True), (layer.release, False)):
                if choice is not None and usable(choice.sample):
                    tremmed_files.add((choice.sample.package_id, choice.sample.path))
                    tremmed_ranges.add(_sample_range(headers, choice, frames, looped=looped))

    if not layer_count:
        issues.add("no-attack", "no pipe of this stop can be played")
    problems = issues.problems("warning" if layer_count else "error", stop.stop_id)

    keyboard = next((k for k in structure.keyboards
                     if k.keyboard_id == stop.keyboard_id), None)
    if keyboard is None:
        problems.append(Problem("info", "no-keyboard",
                                "No keyboard plays this stop's division.", stop.stop_id))
    division = structure.divisions.get(stop.division_id)
    voice_type = guess_voice_type(stop.name)
    if any(d.anches for d in structure.divisions.values()):
        anches = division is not None and division.anches
    else:
        anches = voice_type == "reed"
    footage = None if stop.noise_role else stop_footage(stop, keys)
    single_files, single_ranges = frozenset(files), frozenset(ranges)
    files, ranges = single_files | short_files, single_ranges | short_ranges
    bytes_16, bytes_24 = _ram(ranges | tremmed_ranges, frames, headers.info)
    single_16, single_24 = _ram(single_ranges | tremmed_ranges, frames, headers.info)
    return VoicePreview(
        stop.stop_id, stop.name, stop.raw_name, voice_type,
        None if footage is None else format_footage(footage), anches,
        selected=(bool(stop.noise_role) or not stop.noise) and layer_count > 0,
        noise=stop.noise,
        keyboard_id=stop.keyboard_id, division=division.name if division else "",
        enclosure_id=structure.stop_enclosure.get(stop.stop_id), keys=tuple(sorted(keys)),
        partial_compass=_partial(keys, keyboard), layer_count=layer_count,
        files=frozenset(files), bytes_16=bytes_16, bytes_24=bytes_24, problems=problems,
        ranges=ranges, single_files=single_files, single_ranges=single_ranges,
        single_bytes_16=single_16, single_bytes_24=single_24,
        tremmed_files=frozenset(tremmed_files), tremmed_ranges=frozenset(tremmed_ranges),
        noise_role=stop.noise_role)


def _pitch_estimate(structure: OrganStructure, pipes_keys, headers: _Headers) -> SourceTuning:
    """From the definition's pitches if nearly all pipes state one, else from smpl."""
    seen, pitched, found = set(), 0, []  # found: (source, sample)
    for keys in pipes_keys:
        for pipe, layer in _layers(keys):
            if layer.layer_id in seen or layer.attack is None:
                continue
            seen.add(layer.layer_id)
            sample = layer.attack.sample
            info = headers.info.get((sample.package_id, sample.path))
            nominal = nominal_hz(pipe.note, pipe.harmonic)
            if info is None or nominal is None:
                continue
            pitched += 1
            hz, source = layer_recorded_pitch(sample, info, pipe_harmonic=pipe.harmonic)
            if hz is not None:
                found.append((source, PitchSample(
                    sounding_note(pipe.note, pipe.harmonic), pipe.harmonic, hz, nominal,
                    structure.ranks[pipe.rank_id].name)))
    stated = [s for source, s in found if source == "definition"]
    if pitched and len(stated) >= _DEFINITION_SHARE * pitched:
        return estimate_tuning(stated, "definition")
    return estimate_tuning((s for source, s in found if source != "definition"), "measured")


def _tuning(source: SampleSetSource, structure: OrganStructure, pipes_keys,
            headers: _Headers) -> tuple[SourceTuning, list[Problem]]:
    estimate = _pitch_estimate(structure, pipes_keys, headers)
    temperament = find_set_temperament(structure.general, source.temperament_dirs)
    if temperament is not None:
        problems = []
        if (estimate.source != "unknown" and abs(
                1200 * math.log2(estimate.a4_hz / temperament.a4_hz)) > _MISMATCH_CENTS):
            problems.append(Problem(
                "warning", "tuning-file-mismatch",
                f"The temperament file says A = {temperament.a4_hz:.2f} Hz, the recordings "
                f"about {estimate.a4_hz:.2f} Hz. The file is used."))
        return tuning_from_temperament(temperament), problems
    if estimate.source == "unknown":
        return estimate, [Problem(
            "warning", "tuning-unknown",
            "The recording pitch is not stated. Unless it can be measured during the "
            "import, the pipes are not retuned and play at their recorded pitch.")]
    return estimate, []


def _keyboard_enclosures(voices: list[VoicePreview]) -> dict[int, int]:
    """Per keyboard, the enclosure most of its voices are in."""
    counts: dict[int, Counter] = {}
    for voice in voices:
        if not voice.noise and None not in (voice.keyboard_id, voice.enclosure_id):
            counts.setdefault(voice.keyboard_id, Counter())[voice.enclosure_id] += 1
    return {keyboard: min(found, key=lambda e: (-found[e], e))
            for keyboard, found in counts.items()}


def _limits(voices: list[VoicePreview]) -> list[Problem]:
    result = []
    keyboards = {v.keyboard_id for v in voices if not v.noise} - {None}
    selected = sum(v.selected for v in voices)
    if len(keyboards) > _MAX_KEYBOARDS:
        result.append(Problem(
            "warning", "too-many-keyboards",
            f"{len(keyboards)} keyboards have stops; a profile holds {_MAX_KEYBOARDS}."))
    if selected > _MAX_VOICES:
        result.append(Problem(
            "warning", "too-many-voices",
            f"{selected} voices are selected; a profile holds {_MAX_VOICES}."))
    return result


def build_preview(source: SampleSetSource, definition: Path, *,
                  perspective: str | None = None, progress: ProgressFn | None = None,
                  cancel: CancelToken | None = None) -> ImportPreview:
    """Raises DefinitionError, ValueError (unknown perspective) or ImportCancelled."""
    cancel = cancel or CancelToken()
    cancel.check()
    document = read_definition(definition)
    structure = build_structure(document)
    perspectives = structure.perspectives()
    if perspective is None:
        perspective = structure.default_perspective()
    elif perspective not in perspectives:
        raise ValueError(f"unknown perspective: {perspective!r}")

    noises = tuple(s for s in structure.noise_stops if s.perspective in (None, perspective))
    structure = replace(structure, stops=structure.stops + noises)

    problems = []
    candidates = []  # (stop, keys)
    if not document.compacted:
        problems.append(Problem(
            "error", "uncompacted",
            "This definition is not compacted; only compacted definitions can be imported."))
    else:
        for stop in structure.stops:
            keys = structure.filtered_keys(stop, perspective, keep_noise=stop.noise)
            if keys:
                candidates.append((stop, keys))

    tremmed = {stop.stop_id: structure.tremmed_partners(stop, keys, perspective)
               for stop, keys in candidates if not stop.noise}
    needed = dict.fromkeys(
        (choice.sample.package_id, choice.sample.path)
        for stop, keys in candidates
        for _, layer in (*_layers(keys), *((None, layer)
                         for partner in tremmed.get(stop.stop_id, {}).values()
                         for layer in partner.layers))
        for choice in (layer.attack, layer.release, *layer.short_releases)
        if choice is not None)
    headers = _Headers(source)
    for done, key in enumerate(needed, 1):
        cancel.check()
        headers.read(key)
        if progress:
            progress(Progress("headers", done, len(needed), current=key[1]))
    cancel.check()

    for package_id in sorted({p for (p, _), (code, _) in headers.errors.items()
                              if code == "missing-package"}):
        name = structure.required_packages.get(package_id, "")
        problems.append(Problem(
            "error", "missing-package",
            f"Package {package_id:06d} {name}".rstrip() + " is not installed."))

    frames: dict[RangeKey, int] = {}
    voices = [_voice(structure, stop, keys, tremmed.get(stop.stop_id, {}), headers, frames)
              for stop, keys in candidates]
    tuning = SourceTuning(440.0, (0.0,) * 12, "unknown", None, 0)
    if document.compacted:
        tuning, found = _tuning(source, structure,
                                [keys for stop, keys in candidates if not stop.noise], headers)
        problems += found + _limits(voices)
        if structure.unknown_fields:
            listed = ", ".join(f"{kind}:{tag}" for kind, tags
                               in sorted(structure.unknown_fields.items())
                               for tag in sorted(tags))
            problems.append(Problem(
                "info", "unknown-fields",
                f"The definition has fields this importer does not know: {listed}"))

    general = structure.general
    preview = ImportPreview(
        source, Path(definition), general.get("Identification_Name", ""),
        general.get("Identification_UniqueOrganID", ""),
        general.get("OrganInfo_Builder", ""),
        general.get("Control_OrganDefinitionSupplierName", ""), structure.version,
        perspectives, perspective, structure.keyboards, structure.enclosures,
        _keyboard_enclosures(voices), structure.tremulants, voices, tuning, 0, 0, 0,
        problems, structure, headers.info, frames)
    preview.recompute_totals()
    return preview
