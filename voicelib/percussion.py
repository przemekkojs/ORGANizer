"""The accessories' own WAV files: ``<library>/percussion/<set id>/``.

A set holds one file per key, named ``<MIDI note>.wav``; the Zimbelstern's one
file is ``loop.wav`` and the bass drum's ``hit.wav``. numpy-free (the engine
process reads the samples). The chosen files are untrusted: they are read,
checked and copied, never written.
"""
import os
import re
import shutil
import uuid
from pathlib import Path

from voicelib.wav import UnsupportedAudio, read_wav_info

DIRECTORY = "percussion"
MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_SET_BYTES = 512 * 1024 * 1024
MAX_CHANNELS = 8
RATES = (4000, 384000)
# accessory -> (the one file's name, the note it stands for)
_SINGLE = {"zimbelstern": ("loop.wav", 60), "grancassa": ("hit.wav", 36)}
_PER_NOTE = ("orage", "glocken", "celesta", "xylophone", "bells")
_ORAGE_NOTES = range(36, 39)
_ID = re.compile(r"[a-z0-9][a-z0-9-]*")
_STORED = re.compile(r"(\d{1,3})\.wav")
# Organ notation: C = 36, c = 48, c1 = 60, c4 = 96; "h" is the English "b".
_NOTE = re.compile(r"([A-Ha-h])(#?)([1-5]?)")
_SEMITONES = {"c": 0, "d": 2, "e": 4, "f": 5, "g": 7, "a": 9, "b": 11, "h": 11}


class PercussionImportError(Exception):
    """The files cannot be used (the text says which and why)."""


def note_of(stem: str) -> int | None:
    """The MIDI note a file name stands for, else ``None``. Upper case with a
    number (``C4``) is refused: it could mean scientific pitch notation."""
    if stem.isascii() and stem.isdigit():
        return int(stem) if int(stem) <= 127 else None
    found = _NOTE.fullmatch(stem)
    if found is None:
        return None
    letter, sharp, octave = found.groups()
    if letter.isupper() and octave:
        return None
    base = 36 if letter.isupper() else 48 + 12 * int(octave or 0)
    return base + _SEMITONES[letter.lower()] + len(sharp)


def check_file(path: Path) -> int:
    """The size of a WAV file that can be played; ``PercussionImportError``."""
    name = path.name
    try:
        if not path.is_file():
            raise PercussionImportError(f"{name}: there is no such file.")
        size = path.stat().st_size
        if size > MAX_FILE_BYTES:
            raise PercussionImportError(
                f"{name}: larger than {MAX_FILE_BYTES // (1024 * 1024)} MB.")
        info = read_wav_info(path)
    except UnsupportedAudio as error:
        raise PercussionImportError(f"{name}: not a usable WAV file ({error}).") from error
    except OSError as error:
        raise PercussionImportError(f"{name}: cannot be read ({error}).") from error
    if (not info.frames or info.channels > MAX_CHANNELS
            or not RATES[0] <= info.sample_rate <= RATES[1]):
        raise PercussionImportError(f"{name}: empty or an unusable format.")
    return size


def _targets(accessory: str, paths: list[Path]) -> list[tuple[Path, str]]:
    """``(source, stored name)`` for every chosen file."""
    if not paths:
        raise PercussionImportError("No file was chosen.")
    if accessory in _SINGLE:
        if len(paths) != 1:
            raise PercussionImportError("Choose exactly one file.")
        return [(paths[0], _SINGLE[accessory][0])]
    allowed = _ORAGE_NOTES if accessory == "orage" else range(128)
    named: dict[int, Path] = {}
    for path in paths:
        note = note_of(path.stem)
        if note is None or note not in allowed:
            hint = ("36, 37 or 38 (C, C#, D)" if accessory == "orage"
                    else "a MIDI note number (60) or a name like C, c or c1")
            raise PercussionImportError(f"{path.name}: the file name must be {hint}.")
        if note in named:
            raise PercussionImportError(
                f"{path.name}: the same note as {named[note].name}.")
        named[note] = path
    return [(path, f"{note}.wav") for note, path in sorted(named.items())]


class PercussionStore:
    def __init__(self, library_root: Path):
        self.root = Path(library_root)

    def import_files(self, accessory: str, paths) -> str:
        """Copy the files into a new set and return its id."""
        if accessory not in _SINGLE and accessory not in _PER_NOTE:
            raise ValueError(f"not an accessory: {accessory!r}")
        targets = _targets(accessory, [Path(path) for path in paths])
        if sum(check_file(source) for source, _name in targets) > MAX_SET_BYTES:
            raise PercussionImportError(
                f"Together the files are larger than {MAX_SET_BYTES // (1024 * 1024)} MB.")
        set_id = f"{accessory}-{uuid.uuid4().hex[:12]}"
        folder = self.root / DIRECTORY
        temp = folder / f".tmp-{set_id}"
        try:
            temp.mkdir(parents=True)
            for source, name in targets:
                shutil.copyfile(source, temp / name)
                check_file(temp / name)  # the source may have changed meanwhile
            os.rename(temp, folder / set_id)
        except OSError as error:
            raise PercussionImportError(f"The files could not be copied: {error}") from error
        finally:
            shutil.rmtree(temp, ignore_errors=True)
        return set_id

    def files(self, set_id: str | None) -> dict[int, Path]:
        """``{note: file}`` of a set; empty when the set is gone or the id is
        not one of this library's."""
        if not isinstance(set_id, str) or not _ID.fullmatch(set_id):
            return {}
        folder = self.root / DIRECTORY / set_id
        single = {name: note for name, note in _SINGLE.values()}
        found: dict[int, Path] = {}
        try:
            own = folder.resolve() == (self.root / DIRECTORY).resolve() / set_id
            for path in sorted(folder.iterdir()) if own else ():
                stored = _STORED.fullmatch(path.name)
                note = int(stored.group(1)) if stored else single.get(path.name)
                if (note is not None and note <= 127 and path.is_file()
                        and path.resolve() == folder.resolve() / path.name
                        and path.stat().st_size <= MAX_FILE_BYTES):
                    found[note] = path
        except OSError:
            return {}
        return found
