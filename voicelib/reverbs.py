"""Reverb impulses in the library: ``<library>/reverbs/<id>/impulse.wav`` plus
``reverb.json``. numpy-free (the engine process reads the samples).

Impulses are imported from WAV files the user chooses. Hauptwerk's own
impulses (``.hbw``) are a closed format and are not read; when a Hauptwerk
``.ImpulseResponseReverbDefinition_Hauptwerk_xml`` stands beside a WAV with the
same name, its description fills in the room's name and numbers.
"""
import json
import os
import re
import shutil
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from voicelib.library import Library
from voicelib.wav import UnsupportedAudio, read_wav_info

DIRECTORY = "reverbs"
IMPULSE_FILE = "impulse.wav"
META_FILE = "reverb.json"
VERSION = 1
DEFINITION_SUFFIX = ".ImpulseResponseReverbDefinition_Hauptwerk_xml"
MIN_FRAMES = 64
MAX_SECONDS = 60  # longer files are refused; the engine plays at most 10 s
_MAX_NAME = 80
_ID = re.compile(r"[a-z0-9][a-z0-9-]*")


class ReverbImportError(Exception):
    """The file cannot be used as a reverb impulse (the text says why)."""


@dataclass(frozen=True)
class ReverbMeta:
    name: str
    rt60_ms: float | None = None
    predelay_ms: float | None = None
    level_db: float | None = None
    wet_percent: float | None = None
    supplier: str | None = None


@dataclass(frozen=True)
class LibraryReverb:
    id: str  # the folder name; the bank id is ``library:<id>``
    name: str
    path: Path  # the impulse WAV
    sample_rate: int
    channels: int
    frames: int
    meta: ReverbMeta


def _number(root: ET.Element, tag: str) -> float | None:
    text = root.findtext(f".//{tag}")
    try:
        value = float(text) if text is not None else None
    except ValueError:
        return None
    return value if value is not None and value == value and abs(value) != float("inf") else None


def read_definition(path: Path) -> ReverbMeta | None:
    """The description in a Hauptwerk reverb definition; ``None`` if unusable.
    The file is untrusted: DTDs and entities are refused."""
    try:
        text = Path(path).read_text("utf-8-sig", errors="replace")
        if "<!DOCTYPE" in text or "<!ENTITY" in text:
            return None
        root = ET.fromstring(text)
    except (OSError, ET.ParseError, ValueError):
        return None
    name = (root.findtext(".//Name") or "").strip()
    if not name:
        return None
    return ReverbMeta(
        name=name[:_MAX_NAME],
        rt60_ms=_number(root, "ApproxRT60ReverbTimeMs"),
        predelay_ms=_number(root, "IncludedPredelayMs"),
        level_db=_number(root, "ApproxConvolverAmplitudeAdjustReqdToMaintainLevelsDb"),
        wet_percent=_number(root, "DefaultForUserWetMixSettingPct"),
        supplier=(root.findtext(".//SupplierName") or "").strip() or None)


def definition_beside(wav: Path) -> Path | None:
    candidate = wav.with_name(wav.stem + DEFINITION_SUFFIX)
    return candidate if candidate.is_file() else None


class ReverbLibrary:
    def __init__(self, library_root: Path) -> None:
        self.directory = Path(library_root) / DIRECTORY

    def reverbs(self) -> list[LibraryReverb]:
        try:
            names = sorted(os.listdir(self.directory))
        except OSError:
            return []
        found = []
        for name in names:
            reverb = self._load(name)
            if reverb is not None:
                found.append(reverb)
        return found

    def find(self, reverb_id: str) -> LibraryReverb | None:
        return self._load(reverb_id)

    def impulse_path(self, reverb_id: str) -> Path | None:
        """The WAV of a reverb id, or ``None`` for an id that is not a plain folder name."""
        if not _ID.fullmatch(reverb_id):
            return None
        path = self.directory / reverb_id / IMPULSE_FILE
        return path if path.is_file() else None

    def _load(self, reverb_id: str) -> LibraryReverb | None:
        wav = self.impulse_path(reverb_id)
        if wav is None:
            return None
        try:
            data = json.loads((wav.parent / META_FILE).read_text("utf-8"))
            if not isinstance(data, dict) or data.get("version") != VERSION:
                return None
            info = read_wav_info(wav)
        except (OSError, ValueError, UnsupportedAudio):
            return None
        meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
        name = str(data.get("name") or reverb_id)[:_MAX_NAME]
        fields = ("rt60_ms", "predelay_ms", "level_db", "wet_percent")
        return LibraryReverb(
            reverb_id, name, wav, info.sample_rate, info.channels, info.frames,
            ReverbMeta(name, supplier=meta.get("supplier"),
                       **{k: meta.get(k) for k in fields
                          if isinstance(meta.get(k), (int, float))}))

    def import_wav(self, source: Path, name: str | None = None) -> LibraryReverb:
        """Copy a WAV in as a new reverb; ``ReverbImportError`` if it is not usable."""
        source = Path(source)
        try:
            info = read_wav_info(source)
        except (OSError, UnsupportedAudio) as error:
            raise ReverbImportError(f"{source.name}: {error}") from error
        if info.channels not in (1, 2):
            raise ReverbImportError(f"{source.name}: {info.channels} channels (need mono or stereo)")
        if info.frames < MIN_FRAMES:
            raise ReverbImportError(f"{source.name}: too short for an impulse")
        if info.frames > MAX_SECONDS * info.sample_rate:
            raise ReverbImportError(f"{source.name}: longer than {MAX_SECONDS} s")
        if info.sample_rate < 8000:
            raise ReverbImportError(f"{source.name}: sample rate {info.sample_rate} Hz is too low")
        meta = None
        definition = definition_beside(source)
        if definition is not None:
            meta = read_definition(definition)
        title = (name or (meta.name if meta else "") or source.stem).strip()[:_MAX_NAME] or "Reverb"
        self.directory.mkdir(parents=True, exist_ok=True)
        reverb_id = Library(self.directory).unique_folder_name(title)
        temp = self.directory / f".tmp-{uuid.uuid4().hex}"
        try:
            temp.mkdir()
            shutil.copyfile(source, temp / IMPULSE_FILE)
            extra = {} if meta is None else {
                k: v for k, v in (
                    ("rt60_ms", meta.rt60_ms), ("predelay_ms", meta.predelay_ms),
                    ("level_db", meta.level_db), ("wet_percent", meta.wet_percent),
                    ("supplier", meta.supplier)) if v is not None}
            (temp / META_FILE).write_text(json.dumps(
                {"version": VERSION, "name": title, "source_file": source.name,
                 "meta": extra}, indent=2), "utf-8")
            os.rename(temp, self.directory / reverb_id)  # visible in one step
        except BaseException:
            shutil.rmtree(temp, ignore_errors=True)
            raise
        loaded = self._load(reverb_id)
        assert loaded is not None
        return loaded

    def remove(self, reverb_id: str) -> None:
        if self.impulse_path(reverb_id) is None:
            return
        trash = self.directory / f".trash-{uuid.uuid4().hex}"
        os.rename(self.directory / reverb_id, trash)
        shutil.rmtree(trash, ignore_errors=True)
