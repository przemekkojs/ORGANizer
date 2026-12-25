"""Messages between the app and the import worker process (picklable, numpy-free)."""
from dataclasses import dataclass

from voicelib.importer import ImportChoices
from voicelib.library import ImportInfo
from voicelib.organ.model import KeyboardInfo, TremulantInfo
from voicelib.pitch import SourceTuning
from voicelib.preview import ImportPreview, Problem
from voicelib.progress import Progress
from voicelib.source import DefinitionEntry


@dataclass(frozen=True)
class ImportSourceSpec:
    kind: str  # "installed" | "archives" (plan 9)
    root: str | None = None  # installed: the HauptwerkSampleSetsAndComponents folder
    archives: tuple[str, ...] = ()  # plan 9


# app -> worker
@dataclass(frozen=True)
class OpenSource:
    request_id: int
    spec: ImportSourceSpec


@dataclass(frozen=True)
class BuildPreview:
    request_id: int
    definition: str
    perspective: str | None
    library_root: str


@dataclass(frozen=True)
class Recompute:
    request_id: int
    selected: frozenset[int]
    extend: frozenset[int] = frozenset()
    multiple_releases: bool = True
    tremmed: bool = True


@dataclass(frozen=True)
class RunImport:
    request_id: int
    choices: ImportChoices
    library_root: str
    extend_compass: frozenset[int]


@dataclass(frozen=True)
class CompassJob:
    request_id: int
    library_root: str
    items: tuple[tuple[str, bool], ...]  # (rel_path, True = extend/regenerate, False = remove)


@dataclass(frozen=True)
class Cancel:
    request_id: int


@dataclass(frozen=True)
class Shutdown:
    pass


# worker -> app
@dataclass(frozen=True)
class SourceOpened:
    request_id: int
    entries: tuple[DefinitionEntry, ...]


@dataclass(frozen=True)
class ProgressReport:
    request_id: int
    progress: Progress


@dataclass(frozen=True)
class PreviewReady:
    request_id: int
    summary: "PreviewSummary"


@dataclass(frozen=True)
class TotalsReady:
    request_id: int
    disk_bytes: int
    ram_16: int
    ram_24: int
    extension_ram_16: int = 0
    extension_ram_24: int = 0


@dataclass(frozen=True)
class CompassDone:
    request_id: int
    notes: tuple[str, ...]
    changed: tuple[str, ...]  # voice ids


@dataclass(frozen=True)
class ImportDone:
    request_id: int
    report: "ReportSummary"


@dataclass(frozen=True)
class Cancelled:
    request_id: int


@dataclass(frozen=True)
class Failed:
    request_id: int
    kind: str  # "space" | "source" | "error"
    message: str


@dataclass(frozen=True)
class VoiceRow:
    """A VoicePreview without its file sets."""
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
    keys: tuple[int, ...]
    partial_compass: bool
    layer_count: int
    bytes_16: int
    bytes_24: int
    problems: tuple[Problem, ...]
    compass: tuple[int, int] = (0, 0)  # as the importer stores it: first and last key
    single_bytes_16: int = 0  # without the releases of short holds
    single_bytes_24: int = 0
    noise_role: str | None = None


@dataclass(frozen=True)
class PreviewSummary:
    definition: str
    organ: str
    organ_id: str
    builder: str
    supplier: str
    version: str
    perspectives: tuple[str, ...]
    perspective: str | None
    keyboards: tuple[KeyboardInfo, ...]
    enclosures: tuple[tuple[int, str], ...]
    keyboard_enclosure: tuple[tuple[int, int], ...]
    tremulants: tuple[TremulantInfo, ...]
    voices: tuple[VoiceRow, ...]
    tuning: SourceTuning
    disk_bytes: int
    ram_16: int
    ram_24: int
    problems: tuple[Problem, ...]
    existing_imports: tuple[tuple[str, str], ...]  # (folder, manifest.created)


@dataclass(frozen=True)
class ImportedVoice:
    stop_id: int
    library_voice_id: str
    rel_path: str
    name: str
    voice_type: str
    footage: str | None
    anches: bool


@dataclass(frozen=True)
class ReportSummary:
    folder: str
    voices: tuple[ImportedVoice, ...]
    copied_files: int
    copied_bytes: int
    skipped: tuple[Problem, ...]
    measured_layers: int
    tuning: SourceTuning
    replaced: str | None
    extension_notes: tuple[str, ...] = ()  # plan 6 fills it


def summarize(preview: ImportPreview, existing: list[ImportInfo]) -> PreviewSummary:
    rows = tuple(
        VoiceRow(v.stop_id, v.name, v.raw_name, v.voice_type, v.footage, v.anches,
                 v.selected, v.noise, v.keyboard_id, v.division, tuple(v.keys),
                 v.partial_compass, v.layer_count, v.bytes_16, v.bytes_24,
                 tuple(v.problems), (v.keys[0], v.keys[-1]) if v.keys else (0, 0),
                 v.single_bytes_16, v.single_bytes_24, v.noise_role)
        for v in preview.voices)
    return PreviewSummary(
        str(preview.definition), preview.organ, preview.organ_id, preview.builder,
        preview.supplier, preview.version, tuple(preview.perspectives),
        preview.perspective, tuple(preview.keyboards),
        tuple(sorted(preview.enclosures.items())),
        tuple(sorted(preview.keyboard_enclosure.items())), tuple(preview.tremulants),
        rows, preview.tuning, preview.disk_bytes_selected, preview.ram_16_selected,
        preview.ram_24_selected, tuple(preview.problems),
        tuple((i.folder, i.manifest.created) for i in existing))
