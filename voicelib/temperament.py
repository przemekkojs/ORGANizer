"""Temperaments: built-in ones, Hauptwerk files and the file a set ships with."""
import math
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from voicelib import temperaments
from voicelib.odf.reader import _PARSE_ERRORS, DefinitionError, _check_prolog

_NAMES = {"equal": "Equal", "werckmeister3": "Werckmeister III",
          "kirnberger3": "Kirnberger III", "vallotti": "Vallotti",
          "meantone4": "Quarter-comma meantone"}
_FILE_GLOB = "*.Temperament_Hauptwerk_xml"
_STANDARD_SUPPLIER = 1
_PLACEHOLDER_ID = "2"  # OriginalOrganTemperament, equal tempered


@dataclass(frozen=True)
class Temperament:
    key: str  # built-in key, or the file's UniqueTemperamentID
    name: str
    a4_hz: float
    offsets_cents: tuple[float, ...]  # C..B relative to A
    supplier_id: int | None = None
    source_path: str | None = None

    def pitch_hz(self, note: int, a4_hz: float | None = None) -> float:
        """8' pitch of a MIDI note."""
        a4 = self.a4_hz if a4_hz is None else a4_hz
        return a4 * 2 ** ((note - 69 + self.offsets_cents[note % 12] / 100) / 12)


BUILTIN_TEMPERAMENTS: dict[str, Temperament] = {
    key: Temperament(key, _NAMES[key], 440.0, offsets)
    for key, offsets in temperaments.TEMPERAMENTS.items()
}


def _int(text: str | None) -> int | None:
    try:
        return int(text)
    except (TypeError, ValueError):
        return None


def read_temperament_file(path: Path) -> Temperament:
    path = Path(path)
    try:
        _check_prolog(path)
        root = ET.parse(path).getroot()
        if root.get("FileFormat") != "Temperament":
            raise DefinitionError(f"{path.name}: not a temperament")
        general = {child.tag: child.text or ""
                   for child in root.find("ObjectList/_General")}
        pitches = {int(note.findtext("MIDINoteNumberOnEightFootStop")):
                   float(note.findtext("PitchHz"))
                   for note in root.iterfind("ObjectList/note")}
        if not all(math.isfinite(hz) and hz > 0 for hz in pitches.values()):
            raise DefinitionError(f"{path.name}: bad PitchHz")
        a4 = pitches[69]
        offsets = tuple(
            round(1200 * math.log2(pitches[n] / (a4 * 2 ** ((n - 69) / 12))), 2)
            for n in range(60, 72))
    # a missing element or note, or a pitch that is not a positive number
    except (*_PARSE_ERRORS, TypeError, KeyError, ZeroDivisionError) as error:
        raise DefinitionError(f"{path.name}: {error!r}") from error
    unique_id = _int(general.get("UniqueTemperamentID"))  # drops zero padding
    return Temperament("" if unique_id is None else str(unique_id), general.get("Name", ""),
                       a4, offsets, _int(general.get("SupplierID")), str(path))


def _words(text: str) -> list[str]:
    return "".join(c if c.isalnum() else " " for c in text.casefold()).split()


def find_set_temperament(general: dict[str, str],
                         temperament_dirs: Iterable[Path]) -> Temperament | None:
    """The temperament file made for this organ; unreadable files are skipped."""
    supplier = _int(general.get("Control_OrganDefinitionSupplierID"))
    wanted = _words(general.get("Identification_Name", ""))[:2]
    if supplier in (None, _STANDARD_SUPPLIER) or not wanted:
        return None
    matches = []
    for folder in temperament_dirs:
        for path in sorted(Path(folder).glob(_FILE_GLOB)):
            try:
                found = read_temperament_file(path)
            except DefinitionError:
                continue
            name = "".join(_words(found.name))
            if (found.supplier_id == supplier and found.key != _PLACEHOLDER_ID
                    and all(word in name for word in wanted)):
                matches.append(found)
    return min(matches, key=lambda t: _int(t.key) or math.inf, default=None)
