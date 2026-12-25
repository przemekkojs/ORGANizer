"""Running an import: copy, measure, write, then commit the folder in one rename."""
import errno
import math
import os
import re
import shutil
import time
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path

from voicelib.library import Library, VoiceRef, _parts
from voicelib.names import VOICE_TYPES
from voicelib.organ.model import PipeRef
from voicelib.organ.structure import kept_loops, longest_loop, resolve_position
from voicelib.pitch import (PitchSample, SourceTuning, estimate_tuning, layer_recorded_pitch,
                            measure_pitch, nominal_hz, sounding_note)
from voicelib.preview import ImportPreview, Problem, VoicePreview, _Issues
from voicelib.progress import CancelToken, Progress, ProgressFn
from voicelib.voicefile import (AttackData, HoldRelease, ImportManifest, KeyLayers, LayerData, ReleaseData,
                                SourceInfo, TremmedData, VoiceFile, VoiceFormatError, dumps,
                                load_manifest)
from voicelib.wav import UnsupportedAudio, WavInfo, read_wav_info

_MANIFEST = "import.json"
_JSON_BYTES = 1 << 20
_SPARE_BYTES = 64 << 20
_LEFTOVER_AGE = 3600  # seconds
# a scanner or indexer may hold a fresh file open for a moment
_RENAME_TRIES = 10
_RENAME_DELAY = 0.5  # seconds
# Same rule as the app's normalize_footage (pinned by a test).
_FOOTAGE = re.compile(r"^\d+(\s+\d+/\d+)?'?$|^\d+/\d+'?$")
# Problems of the preview that mean a file was left out.
_SKIPPED = frozenset(("missing-package", "missing-file", "unsupported-audio",
                      "unreadable-audio"))

FileKey = tuple[int, str]  # package id, path as in the definition


@dataclass(frozen=True)
class VoiceOverride:
    name: str | None = None
    voice_type: str | None = None
    footage: str | None = None  # "" removes the footage
    anches: bool | None = None


@dataclass(frozen=True)
class ImportChoices:
    selected_stop_ids: frozenset[int]
    overrides: dict[int, VoiceOverride] = field(default_factory=dict)
    mode: str = "new"  # "new" | "replace"
    replace_folder: str | None = None
    folder_name: str | None = None  # default "<organ>-<perspective>"; unused on replace
    multiple_releases: bool = True  # False: only the release of the longest hold
    tremmed: bool = True  # False: no tremulant recordings


def _single_release(keys):
    """The same keys with the short releases of their pipes left out."""
    return {key: tuple(replace(pipe, layers=tuple(replace(layer, short_releases=())
                                                  for layer in pipe.layers))
                       for pipe in pipes)
            for key, pipes in keys.items()}


@dataclass
class ImportReport:
    folder: str
    voices: list[VoiceRef]
    copied_files: int
    copied_bytes: int
    skipped: list[Problem]
    measured_layers: int
    tuning: SourceTuning
    replaced: str | None  # import id


class InsufficientSpace(Exception):
    def __init__(self, needed: int, free: int):
        super().__init__(f"not enough disk space: {needed} bytes needed, {free} free")
        self.needed = needed
        self.free = free


def _footage(text: str) -> str | None:
    text = text.strip()
    if not text:
        return None
    if _FOOTAGE.match(text):
        parts = text.rstrip("'").split()
        try:
            sum(map(Fraction, parts))
            return " ".join(parts)
        except ZeroDivisionError:
            pass
    raise ValueError(f"footage must be a number like 8, 2 2/3 or 1/2: {text!r}")


def _checked(override: VoiceOverride) -> VoiceOverride:
    if override.name is not None and not override.name.strip():
        raise ValueError("a voice needs a name")
    if override.voice_type is not None and override.voice_type not in VOICE_TYPES:
        raise ValueError(f"unknown voice type: {override.voice_type!r}")
    if override.footage is not None:
        _footage(override.footage)
    return override


def _replaced_import(library: Library, choices: ImportChoices) -> ImportManifest | None:
    if choices.mode == "new":
        return None
    if choices.mode != "replace":
        raise ValueError(f"unknown import mode: {choices.mode!r}")
    folder = choices.replace_folder
    # only an exact name of a real folder directly in the root
    if folder not in library._folders():
        raise ValueError(f"not an import folder: {folder!r}")
    try:
        return load_manifest((library.root / folder / _MANIFEST).read_text("utf-8"))
    except OSError as error:
        raise ValueError(f"not an import folder: {folder!r}") from error


def _manifest_of(folder: Path) -> ImportManifest | None:
    try:
        return load_manifest((folder / _MANIFEST).read_text("utf-8"))
    except (OSError, ValueError):
        return None


def repair_library(library: Library) -> None:
    """What a crashed import left: restore a half-replaced one, delete old scraps.

    Not to be called while an import into this library is running.
    """
    try:
        names = os.listdir(library.root)
    except OSError:
        return
    for name in names:
        if not name.startswith((".tmp-", ".trash-")) or not library._is_own_folder(name):
            continue
        path = library.root / name
        original = name.partition("~")[2] if name.startswith(".trash-") else ""
        try:
            if original:
                home = library.root / original
                if not home.exists():
                    os.rename(path, home)  # the only copy
                    continue
                # disposable only if what holds the name is the import that replaced it
                old, new = _manifest_of(path), _manifest_of(home)
                if old is None:
                    continue
                if new is None or new.previous != old.import_id:
                    os.rename(path, library.root / library.unique_folder_name(original))
                    continue
            if time.time() - path.stat().st_mtime > _LEFTOVER_AGE:
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            pass  # try again next time


def _check_space(library: Library, payload: int) -> None:
    needed = int((payload + _JSON_BYTES) * 1.05) + _SPARE_BYTES
    existing = library.root.absolute()
    while not existing.exists() and existing != existing.parent:
        existing = existing.parent
    free = shutil.disk_usage(existing).free
    if free < needed:
        raise InsufficientSpace(needed, free)


def _readable(path: Path) -> bool:
    try:
        with open(path, "rb") as file:
            while file.read(1 << 20):
                pass
        return True
    except OSError:
        return False


@dataclass
class _Copies:
    """The files now in the temp folder."""
    paths: dict[FileKey, str] = field(default_factory=dict)  # relative to the folder
    info: dict[FileKey, WavInfo] = field(default_factory=dict)  # of the copy
    sizes: dict[str, int] = field(default_factory=dict)  # relative path -> bytes
    lost: dict[FileKey, tuple[str, str]] = field(default_factory=dict)  # (code, why)


def _copy_one(source: Path | None, target: Path) -> tuple[WavInfo | None, tuple | None]:
    """(info, None), or (None, problem) when the source is at fault."""
    if source is None or not source.is_file():
        return None, ("missing-file", "file not found")
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copyfile(source, target)
    except OSError as error:
        # a failing destination must stop the import, not drop samples
        if error.errno == errno.ENOSPC or _readable(source):
            raise
        target.unlink(missing_ok=True)
        return None, ("unreadable-audio", f"cannot be read ({error})")
    try:
        return read_wav_info(target), None
    except UnsupportedAudio as error:
        target.unlink()
        return None, ("unsupported-audio", f"unsupported audio ({error.reason})")


def _copy(preview: ImportPreview, keys: list[FileKey], tmp: Path,
          progress: ProgressFn, cancel: CancelToken) -> _Copies:
    copies = _Copies()
    done_keys: dict[str, FileKey] = {}  # two spellings of a path are one file
    total = sum(preview.wav_info[k].file_size for k in keys)
    copied = 0
    for done, key in enumerate(keys, 1):
        cancel.check()
        package_id, name = key
        source = preview.source.sample_path(package_id, name)
        relative = None
        if source is not None:
            relative = "/".join(("audio", f"{package_id:06d}", *_parts(name)))
        first = done_keys.get(os.path.normcase(relative)) if relative else None
        if first is not None:
            copies.paths[key], copies.info[key] = copies.paths[first], copies.info[first]
        else:
            info, problem = _copy_one(source, tmp / (relative or "unsafe"))
            if problem:
                copies.lost[key] = problem
            else:
                done_keys[os.path.normcase(relative)] = key
                copies.paths[key], copies.info[key] = relative, info
                copies.sizes[relative] = info.file_size
                copied += info.file_size
        os.utime(tmp)  # a long import must not look like a leftover
        progress(Progress("copy", done, len(keys), copied, total, name))
    cancel.check()
    return copies


@dataclass
class _Pitch:
    hz: float | None
    source: str
    nominal: float | None


def _key(choice) -> FileKey:
    return choice.sample.package_id, choice.sample.path


def _expected_hz(pipe: PipeRef, nominal: float, tuning: SourceTuning) -> float:
    """Where to look for a pipe's pitch: its nominal one in the set's tuning."""
    if tuning.source == "unknown":
        return nominal
    offset = tuning.offsets_cents[sounding_note(pipe.note, pipe.harmonic) % 12]
    return nominal * tuning.a4_hz / 440 * 2 ** (offset / 1200)


def _pitches(pipes: list[PipeRef], tuning: SourceTuning, copies: _Copies, tmp: Path,
             progress: ProgressFn, cancel: CancelToken) -> dict[int, _Pitch]:
    """Layer id -> pitch of its attack; unstated ones are measured."""
    found, unknown = {}, []
    for pipe in pipes:
        for layer in pipe.layers:
            if layer.attack is None or _key(layer.attack) not in copies.info:
                continue
            nominal = nominal_hz(pipe.note, pipe.harmonic)
            hz, source = layer_recorded_pitch(layer.attack.sample,
                                              copies.info[_key(layer.attack)],
                                              pipe_harmonic=pipe.harmonic)
            found[layer.layer_id] = _Pitch(hz, source, nominal)
            if hz is None and nominal is not None:
                unknown.append((layer.layer_id, _key(layer.attack),
                                _expected_hz(pipe, nominal, tuning)))
    for done, (layer_id, key, expected) in enumerate(unknown, 1):
        cancel.check()
        os.utime(tmp)
        pitch = found[layer_id]
        hz = measure_pitch(tmp / copies.paths[key], copies.info[key], expected)
        pitch.hz, pitch.source = ((pitch.nominal, "nominal") if hz is None
                                  else (hz, "measured"))
        progress(Progress("pitch", done, len(unknown), current=key[1]))
    cancel.check()
    return found


def _estimate(preview: ImportPreview, pipes: list[PipeRef],
              pitches: dict[int, _Pitch]) -> SourceTuning:
    """For a set whose tuning the preview could not tell; "nominal" is no evidence."""
    samples = []
    for pipe in pipes:
        for layer in pipe.layers:
            pitch = pitches.get(layer.layer_id)
            if pitch and pitch.hz and pitch.nominal and pitch.source != "nominal":
                samples.append(PitchSample(
                    sounding_note(pipe.note, pipe.harmonic), pipe.harmonic, pitch.hz,
                    pitch.nominal, preview.structure.ranks[pipe.rank_id].name))
    tuning = estimate_tuning(samples, "measured")
    return preview.tuning if tuning.source == "unknown" else tuning


def _deviation_cents(pipe: PipeRef) -> float | None:
    value = pipe.tuning_deviation
    if value is None:
        return None
    if pipe.tuning_scheme == 3:  # percent of a semitone
        return value
    nominal = nominal_hz(pipe.note, pipe.harmonic)
    if pipe.tuning_scheme in (2, 4) and value > 0 and nominal:
        return 1200 * math.log2(value / nominal)
    return None


def _attack(layer, copies: _Copies) -> AttackData:
    choice, key = layer.attack, _key(layer.attack)
    info = copies.info[key]
    start = resolve_position(choice.start, info, is_end=False)
    end = resolve_position(choice.end, info, is_end=True)
    loops = kept_loops(info, start, end, choice.end.type)
    return AttackData(
        copies.paths[key], start, end, longest_loop(loops), choice.loop_crossfade_ms,
        loops if len(loops) > 1 else ())


def _release(choice, copies: _Copies, issues: _Issues) -> ReleaseData | None:
    if choice is None:
        return None
    key = _key(choice)
    if key in copies.lost:
        issues.add(*copies.lost[key], key[1])
    if key not in copies.info:
        return None
    info = copies.info[key]
    return ReleaseData(
        copies.paths[key], resolve_position(choice.start, info, is_end=False),
        resolve_position(choice.end, info, is_end=True), choice.crossfade_ms,
        choice.auto_scale, choice.phase_align)


def _releases(layer, copies: _Copies,
              issues: _Issues) -> tuple[ReleaseData | None, tuple[HoldRelease, ...]]:
    release = _release(layer.release, copies, issues)
    short = [(max(1, round(c.max_hold_ms)), data) for c in layer.short_releases
             if (data := _release(c, copies, issues)) is not None]
    if release is None and short:  # the longest one left takes its place
        release = short.pop()[1]
    return release, tuple(HoldRelease(hold, data) for hold, data in short)


def _tremmed(layer, copies: _Copies, issues: _Issues) -> TremmedData | None:
    if layer is None or layer.attack is None:
        return None
    key = _key(layer.attack)
    if key in copies.lost:
        issues.add(*copies.lost[key], key[1])
    if key not in copies.info:
        return None
    return TremmedData(_attack(layer, copies), _release(layer.release, copies, issues))


def _layer(preview: ImportPreview, pipe: PipeRef, layer, copies: _Copies, pitch: _Pitch,
           issues: _Issues, tremmed=None) -> LayerData:
    info = copies.info[_key(layer.attack)]
    release, by_hold = _releases(layer, copies, issues)
    return LayerData(
        preview.structure.ranks[pipe.rank_id].name, pipe.pipe_id, pipe.harmonic,
        sounding_note(pipe.note, pipe.harmonic), pitch.nominal, pitch.hz, pitch.source,
        _deviation_cents(pipe), layer.gain_db, _attack(layer, copies),
        release, info.sample_rate, info.channels, info.bits,
        info.format_tag == 3, releases_by_hold=by_hold,
        tremmed=_tremmed(tremmed, copies, issues))


def _voice(preview: ImportPreview, voice: VoicePreview, keys, override: VoiceOverride,
           voice_id: str, copies: _Copies, pitches: dict[int, _Pitch],
           tuning: SourceTuning,
           tremmed: dict[int, PipeRef]) -> tuple[VoiceFile | None, list[Problem]]:
    """(the voice, or None when nothing of it is left; what was lost)."""
    issues = _Issues()
    result = []
    for key, pipes in keys.items():
        layers = []
        for pipe in pipes:
            partner = tremmed.get(pipe.pipe_id)
            for index, layer in enumerate(pipe.layers):
                if layer.attack is None:
                    continue
                file = _key(layer.attack)
                if file in copies.lost:
                    issues.add(*copies.lost[file], file[1])
                if file in copies.info:
                    other = (partner.layers[index]
                             if partner and index < len(partner.layers) else None)
                    layers.append(_layer(preview, pipe, layer, copies,
                                         pitches[layer.layer_id], issues, other))
        if layers:
            result.append(KeyLayers(key, tuple(layers)))
    lost = issues.problems("warning", voice.stop_id)
    if not result:
        lost.append(Problem("error", "no-attack", f"{voice.name}: nothing left to import",
                            voice.stop_id))
        return None, lost

    general = preview.structure.general
    keyboard = next((k.name for k in preview.keyboards
                     if k.keyboard_id == voice.keyboard_id), None)
    source = SourceInfo(
        preview.organ, preview.organ_id, preview.builder,
        general.get("OrganInfo_Location", ""), preview.supplier,
        general.get("Control_OrganDefinitionSupplierID", ""), preview.definition.name,
        voice.stop_id, voice.raw_name, voice.division, keyboard, preview.perspective)
    warnings = tuple(p.message for p in voice.problems + lost if p.severity != "info")
    return VoiceFile(
        voice_id,
        voice.name if override.name is None else override.name.strip(),
        voice.footage if override.footage is None else _footage(override.footage),
        override.voice_type or voice.voice_type,
        voice.anches if override.anches is None else override.anches,
        source, (result[0].key, result[-1].key), tuple(result), tuning,
        voice.partial_compass, warnings, noise_role=voice.noise_role), lost


def _old_voice_ids(library: Library, folder: str) -> dict[tuple, str]:
    ids = {}
    for path in sorted((library.root / folder).glob("*.voice")):
        try:
            voice = library.load_voice(f"{folder}/{path.name}")
        except VoiceFormatError:
            continue
        source = voice.source
        ids.setdefault((source.organ_id, source.stop_id, source.perspective), voice.voice_id)
    return ids


def _write_text(path: Path, text: str) -> None:
    with open(path, "w", encoding="utf-8") as stream:
        stream.write(text)
        stream.flush()
        os.fsync(stream.fileno())


def _rename(source: Path, target: Path, cancel: CancelToken | None = None) -> None:
    """os.replace, tried again while something holds a file of the folder."""
    for attempt in range(1, _RENAME_TRIES + 1):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == _RENAME_TRIES:
                raise
        if cancel:
            cancel.check()
        time.sleep(_RENAME_DELAY)


def _replace(library: Library, tmp: Path, folder: str, cancel: CancelToken) -> None:
    old = library.root / folder
    # the name says where it belongs, should the process die between the renames
    trash = library.root / f".trash-{uuid.uuid4().hex}~{folder}"
    try:
        _rename(old, trash, cancel)
        _rename(tmp, old, cancel)
    except BaseException:
        if trash.exists() and not old.exists():
            _rename(trash, old)  # must finish even when cancelled
        raise
    try:
        garbage = library.root / f".trash-{uuid.uuid4().hex}"
        os.rename(trash, garbage)  # no longer something to restore
        shutil.rmtree(garbage, ignore_errors=True)
    except OSError:
        pass  # the import is committed; a later run removes it


def run_import(preview: ImportPreview, choices: ImportChoices, library: Library, *,
               progress: ProgressFn | None = None,
               cancel: CancelToken | None = None) -> ImportReport:
    """Raises ValueError, InsufficientSpace, ImportCancelled or OSError; the library
    is then unchanged."""
    progress = progress or (lambda _: None)
    cancel = cancel or CancelToken()
    cancel.check()
    overrides = {stop: _checked(o) for stop, o in choices.overrides.items()}
    repair_library(library)
    old = _replaced_import(library, choices)
    chosen = [v for v in preview.voices
              if v.stop_id in choices.selected_stop_ids and v.layer_count]
    if not chosen:
        raise ValueError("no voice to import")
    files = sorted(frozenset().union(
        *(v.files if choices.multiple_releases else v.single_files for v in chosen),
        *(v.tremmed_files for v in chosen if choices.tremmed)))
    _check_space(library, sum(preview.wav_info[f].file_size for f in files))

    stops = {s.stop_id: s for s in preview.structure.stops}
    keys = {v.stop_id: preview.structure.filtered_keys(
        stops[v.stop_id], preview.perspective, keep_noise=v.noise) for v in chosen}
    if not choices.multiple_releases:
        keys = {stop: _single_release(found) for stop, found in keys.items()}
    tremmed = {}
    if choices.tremmed:
        tremmed = {v.stop_id: preview.structure.tremmed_partners(
            stops[v.stop_id], keys[v.stop_id], preview.perspective)
            for v in chosen if not v.noise}
    library.root.mkdir(parents=True, exist_ok=True)
    tmp = library.root / f".tmp-{uuid.uuid4().hex}"
    tmp.mkdir()
    try:
        copies = _copy(preview, files, tmp, progress, cancel)
        # pipes are shared between keys and voices
        pipes = {p.pipe_id: p for found in keys.values()
                 for refs in found.values() for p in refs}
        pitches = _pitches(list(pipes.values()), preview.tuning, copies, tmp, progress,
                           cancel)
        tuning = preview.tuning
        if tuning.source == "unknown":
            noise = {p.pipe_id for v in chosen if v.noise
                     for refs in keys[v.stop_id].values() for p in refs}
            tuning = _estimate(preview, [p for i, p in pipes.items() if i not in noise],
                               pitches)

        old_ids = _old_voice_ids(library, choices.replace_folder) if old else {}
        skipped = [p for v in chosen for p in v.problems if p.code in _SKIPPED]
        names = Library(tmp)
        written: list[tuple[str, VoiceFile]] = []
        used: set[str] = set()
        for done, voice in enumerate(chosen, 1):
            cancel.check()
            identity = (preview.organ_id, voice.stop_id, preview.perspective)
            built, lost = _voice(
                preview, voice, keys[voice.stop_id],
                overrides.get(voice.stop_id, VoiceOverride()),
                old_ids.pop(identity, None) or uuid.uuid4().hex, copies, pitches, tuning,
                tremmed.get(voice.stop_id, {}))
            skipped += lost
            if built is not None:
                base = slug = names.unique_folder_name(built.name)
                number = 1
                while slug in used:
                    number += 1
                    slug = f"{base}-{number}"
                used.add(slug)
                library.save_voice(f"{tmp.name}/{slug}.voice", built)
                written.append((f"{slug}.voice", built))
            progress(Progress("write", done, len(chosen), current=voice.name))
        if not written:
            raise ValueError("no voice to import: every sample file was lost")

        title = preview.organ
        if preview.perspective:
            title = f"{title} ({preview.perspective})"
        base = choices.folder_name or "-".join(
            filter(None, (preview.organ, preview.perspective)))
        manifest = ImportManifest(
            uuid.uuid4().hex,
            old.name if old else choices.folder_name or title,
            datetime.now(timezone.utc).isoformat(timespec="seconds"), preview.organ,
            preview.organ_id, preview.definition.name, preview.perspective, tuning,
            tuple(file for file, _ in written), copies.sizes,
            old.import_id if old else None)
        _write_text(tmp / _MANIFEST, dumps(manifest))

        cancel.check()
        if old:
            folder = choices.replace_folder
            _replace(library, tmp, folder, cancel)
        else:
            folder = library.unique_folder_name(base)
            _rename(tmp, library.root / folder, cancel)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise

    refs = [VoiceRef(v.voice_id, f"{folder}/{file}", v.name, v.footage, v.voice_type,
                     v.anches, manifest.name) for file, v in written]
    measured = sum(p.source == "measured" for p in pitches.values())
    return ImportReport(folder, refs, len(copies.sizes), sum(copies.sizes.values()), skipped,
                        measured, tuning, old.import_id if old else None)
