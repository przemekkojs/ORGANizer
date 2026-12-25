"""The library on disk: one folder per import, holding import.json, .voice files and audio."""
import os
import re
import shutil
import unicodedata
import uuid
from dataclasses import dataclass
from pathlib import Path

from voicelib.voicefile import (ImportManifest, VoiceFile, VoiceFormatError, dumps,
                                load_manifest, load_voice)

_MANIFEST = "import.json"
_RESERVED = re.compile(r"con|prn|aux|nul|com\d|lpt\d")  # Windows device names
_NO_DECOMPOSITION = str.maketrans("łŁøØđĐ", "lLoOdD")


def default_library_root() -> Path:
    return Path.home() / ".organizer" / "library"


@dataclass(frozen=True)
class VoiceRef:
    voice_id: str
    rel_path: str  # "<import folder>/<file>.voice"
    name: str
    footage: str | None
    voice_type: str
    anches: bool
    import_name: str
    noise_role: str | None = None  # "blower" | "stop" | "key"


@dataclass(frozen=True)
class ImportInfo:
    folder: str
    manifest: ImportManifest


def _parts(path: str) -> list[str]:
    """Components of a relative path; ValueError for anything that could leave its base."""
    text = path.replace("\\", "/")
    parts = [p for p in text.split("/") if p not in ("", ".")]
    # ":" is a drive letter or stream; Windows reads ".. " and "..." like ".."
    if (not parts or text.startswith("/") or ":" in text or "\0" in text
            or any(not p.rstrip(" .") for p in parts)):
        raise ValueError(f"unsafe path: {path!r}")
    return parts


class Library:
    def __init__(self, root: Path):
        self.root = Path(root)

    def _is_own_folder(self, name: str) -> bool:
        """A real folder directly in the root, not a link or another spelling of one."""
        path = self.root / name
        try:
            return path.is_dir() and path.resolve() == self.root.resolve() / name
        except (OSError, ValueError, RuntimeError):
            return False

    def _folders(self) -> list[str]:
        try:
            names = sorted(os.listdir(self.root))
        except OSError:
            return []
        return [n for n in names if not n.startswith(".") and self._is_own_folder(n)]

    def _scan(self) -> tuple[list[ImportInfo], list[tuple[str, str]]]:
        found, broken = [], []
        for folder in self._folders():
            path = self.root / folder / _MANIFEST
            try:
                found.append(ImportInfo(folder, load_manifest(path.read_text("utf-8"))))
            except FileNotFoundError:
                continue  # not an import
            except (OSError, ValueError) as error:
                broken.append((f"{folder}/{_MANIFEST}", str(error)))
        return found, broken

    def imports(self) -> list[ImportInfo]:
        return self._scan()[0]

    def imports_of(self, organ_id: str, perspective: str | None) -> list[ImportInfo]:
        return [i for i in self.imports()
                if (i.manifest.organ_id, i.manifest.perspective) == (organ_id, perspective)]

    def voices(self) -> tuple[list[VoiceRef], list[tuple[str, str]]]:
        imports, broken = self._scan()
        refs = []
        for info in imports:
            for path in sorted((self.root / info.folder).glob("*.voice")):
                rel_path = f"{info.folder}/{path.name}"
                try:
                    voice = self.load_voice(rel_path)
                except VoiceFormatError as error:
                    broken.append((rel_path, str(error)))
                    continue
                refs.append(VoiceRef(voice.voice_id, rel_path, voice.name, voice.footage,
                                     voice.voice_type, voice.anches, info.manifest.name,
                                     voice.noise_role))
        return refs, sorted(broken)

    def find_voice(self, voice_id: str) -> VoiceRef | None:
        return next((r for r in self.voices()[0] if r.voice_id == voice_id), None)

    def _voice_path(self, rel_path: str) -> Path:
        parts = _parts(rel_path)
        if len(parts) != 2 or not parts[1].endswith(".voice"):
            raise ValueError(f"not a voice path: {rel_path!r}")
        return self.root.joinpath(*parts)

    def load_voice(self, rel_path: str) -> VoiceFile:
        try:
            return load_voice(self._voice_path(rel_path).read_text("utf-8"))
        except VoiceFormatError:
            raise
        except (OSError, ValueError) as error:
            raise VoiceFormatError(f"{rel_path}: {error}") from error

    def audio_path(self, rel_path: str, file: str) -> Path:
        return self.root.joinpath(*_parts(rel_path)[:-1], *_parts(file))

    def missing_audio(self, rel_path: str) -> list[str]:
        voice = self.load_voice(rel_path)
        files = dict.fromkeys(
            part.file for key in voice.keys for layer in key.layers
            for part in (layer.attack, layer.release,
                         *(r.release for r in layer.releases_by_hold),
                         *((layer.tremmed.attack, layer.tremmed.release)
                           if layer.tremmed else ()))
            if part)
        missing = []
        for file in files:
            try:
                present = self.audio_path(rel_path, file).is_file()
            except (OSError, ValueError):
                present = False
            if not present:
                missing.append(file)
        return missing

    def save_voice(self, rel_path: str, voice: VoiceFile) -> None:
        path = self._voice_path(rel_path)
        if path.parent.exists() and not self._is_own_folder(path.parent.name):
            raise ValueError(f"not an import folder: {path.parent.name!r}")
        temp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with open(temp, "w", encoding="utf-8") as stream:
                stream.write(dumps(voice))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)

    def delete_import(self, folder: str) -> None:
        if (_parts(folder) != [folder] or folder.startswith(".")
                or not self._is_own_folder(folder)):
            raise ValueError(f"not an import folder: {folder!r}")
        trash = self.root / f".trash-{uuid.uuid4().hex}"
        os.rename(self.root / folder, trash)  # gone from the library in one step
        shutil.rmtree(trash, ignore_errors=True)

    def unique_folder_name(self, base: str) -> str:
        text = unicodedata.normalize("NFKD", base.translate(_NO_DECOMPOSITION))
        text = "".join(c for c in text if not unicodedata.combining(c)).lower()
        slug = re.sub("[^a-z0-9]+", "-", text).strip("-")[:80].rstrip("-") or "import"
        name, number = slug, 1
        while _RESERVED.fullmatch(name) or (self.root / name).exists():
            number += 1
            name = f"{slug}-{number}"
        return name
