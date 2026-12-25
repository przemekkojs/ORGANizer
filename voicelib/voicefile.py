"""The .voice and import.json formats, version 1."""
import json
import math
from dataclasses import MISSING, dataclass, field, fields, is_dataclass
from types import NoneType, UnionType
from typing import Self, get_args, get_origin, get_type_hints

from voicelib import FORMAT_VERSION
from voicelib.pitch import SourceTuning

_VOICE_FORMAT = "organizer-voice"
_IMPORT_FORMAT = "organizer-import"


class VoiceFormatError(ValueError):
    pass


def _extra() -> dict:
    """Keys a newer app wrote; kept so saving does not drop them."""
    return field(default_factory=dict, hash=False)


def _encode(value):
    if isinstance(value, _Record):
        known = {f.name: _encode(getattr(value, f.name))
                 for f in fields(value) if f.name != "extra"}
        return {**value.extra, **known}
    if isinstance(value, SourceTuning):
        return value.to_json()
    if isinstance(value, tuple):
        return [_encode(item) for item in value]
    return value


def _decode(kind, value, where: str):
    """`value` checked and converted to the annotated type `kind`."""
    origin, args = get_origin(kind), get_args(kind)
    if origin is UnionType:  # only "X | None" is used
        if value is None:
            return None
        return _decode(next(a for a in args if a is not NoneType), value, where)
    if is_dataclass(kind):
        return _decode_record(kind, value, where)
    if origin is tuple:
        if isinstance(value, list):
            if args[-1] is Ellipsis:
                args = args[:1] * len(value)
            if len(value) == len(args):
                return tuple(_decode(a, item, where) for a, item in zip(args, value))
    elif origin is dict:
        if isinstance(value, dict):
            return {key: _decode(args[1], item, where) for key, item in value.items()}
    elif kind is float:
        if type(value) in (int, float):
            try:
                number = float(value)
            except OverflowError:
                number = math.inf
            if math.isfinite(number):
                return number
    elif type(value) is kind:  # str, int, bool
        return value
    raise VoiceFormatError(f"bad value in '{where}'")


def _decode_record(cls, data, where: str):
    if not isinstance(data, dict):
        raise VoiceFormatError(f"'{where or cls.__name__}' is not an object")
    hints = get_type_hints(cls)
    values = {}
    for item in fields(cls):
        if item.name == "extra":
            continue
        path = f"{where}.{item.name}" if where else item.name
        if item.name in data:
            values[item.name] = _decode(hints[item.name], data[item.name], path)
        elif item.default is MISSING:
            raise VoiceFormatError(f"missing field '{path}'")
    if issubclass(cls, _Record):
        values["extra"] = {k: v for k, v in data.items() if k not in hints}
    if cls is SourceTuning and len(values["offsets_cents"]) != 12:
        raise VoiceFormatError(f"'{where}' needs 12 offsets")
    return cls(**values)


class _Record:
    def to_json(self) -> dict:
        return _encode(self)

    @classmethod
    def from_json(cls, d: dict) -> Self:
        return _decode_record(cls, d, "")


@dataclass(frozen=True)
class AttackData(_Record):
    file: str  # relative to the import folder, "/"-separated
    start: int
    end: int  # resolved; with a loop the kept frames are start .. loop[1]
    loop: tuple[int, int] | None  # (start, end exclusive)
    loop_crossfade_ms: float | None
    loops: tuple[tuple[int, int], ...] = ()  # all of them when more than one
    extra: dict = _extra()


@dataclass(frozen=True)
class ReleaseData(_Record):
    file: str
    start: int
    end: int
    crossfade_ms: float | None
    auto_scale: bool
    phase_align: bool
    extra: dict = _extra()


@dataclass(frozen=True)
class HoldRelease(_Record):
    max_hold_ms: int  # used when the key was held at most this long
    release: ReleaseData
    extra: dict = _extra()


@dataclass(frozen=True)
class TremmedData(_Record):
    """The pipe recorded with the tremulant running."""
    attack: AttackData
    release: ReleaseData | None
    extra: dict = _extra()


@dataclass(frozen=True)
class LayerData(_Record):
    rank: str
    pipe_id: int
    harmonic: float | None
    sounding_note: int | None
    nominal_hz: float | None
    pitch_hz: float | None
    pitch_source: str
    tuning_deviation_cents: float | None
    gain_db: float
    attack: AttackData
    release: ReleaseData | None
    sample_rate: int
    channels: int
    bits: int
    float_samples: bool
    generated: bool = False
    releases_by_hold: tuple[HoldRelease, ...] = ()  # ascending; else `release`
    tremmed: TremmedData | None = None
    extra: dict = _extra()


@dataclass(frozen=True)
class KeyLayers(_Record):
    key: int
    layers: tuple[LayerData, ...]
    extra: dict = _extra()


@dataclass(frozen=True)
class SourceInfo(_Record):
    organ: str
    organ_id: str
    builder: str
    location: str
    supplier: str
    supplier_id: str
    definition: str
    stop_id: int
    stop_name: str
    division: str
    keyboard: str | None
    perspective: str | None
    extra: dict = _extra()


@dataclass(frozen=True)
class VoiceFile(_Record):
    voice_id: str
    name: str
    footage: str | None
    voice_type: str
    anches: bool
    source: SourceInfo
    compass: tuple[int, int]
    keys: tuple[KeyLayers, ...]
    source_tuning: SourceTuning
    partial_compass: bool
    warnings: tuple[str, ...]
    noise_role: str | None = None  # "blower" | "stop" | "key"
    extra: dict = _extra()


@dataclass(frozen=True)
class ImportManifest(_Record):
    import_id: str
    name: str
    created: str
    organ: str
    organ_id: str
    definition: str
    perspective: str | None
    source_tuning: SourceTuning
    voices: tuple[str, ...]  # .voice file names
    files: dict[str, int]  # audio relative path -> bytes
    previous: str | None
    extra: dict = _extra()


def dumps(obj: VoiceFile | ImportManifest) -> str:
    name = _VOICE_FORMAT if isinstance(obj, VoiceFile) else _IMPORT_FORMAT
    data = {**obj.to_json(), "format": name, "version": FORMAT_VERSION}
    return json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True, allow_nan=False)


def _load(cls, name: str, text: str):
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as error:
        raise VoiceFormatError(f"not valid JSON: {error}") from error
    if not isinstance(data, dict) or data.get("format") != name:
        raise VoiceFormatError(f"not an {name} file")
    version = data.get("version")
    if type(version) is not int or version < 1:
        raise VoiceFormatError("missing or bad 'version'")
    if version > FORMAT_VERSION:
        raise VoiceFormatError(f"version {version} is newer than this app reads")
    return cls.from_json({k: v for k, v in data.items() if k not in ("format", "version")})


def load_voice(text: str) -> VoiceFile:
    return _load(VoiceFile, _VOICE_FORMAT, text)


def load_manifest(text: str) -> ImportManifest:
    return _load(ImportManifest, _IMPORT_FORMAT, text)
