"""Read a Hauptwerk organ definition into typed-access records."""
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from voicelib.odf.schema import DEFAULTS, FIELDS, IGNORED

_COMPACTED = "Control_FileIsCompacted_AlwaysSetThisToNIfEditingManually"
_LETTERS = {kind: {attr: letter for letter, attr in fields.items()}
            for kind, fields in FIELDS.items()}
_HEAD_BYTES = 4096


class DefinitionError(Exception):
    """The file is not a readable organ definition."""


class Record:
    """One object; holds the file's tags only and resolves attrs on access."""

    __slots__ = ("type", "raw")

    def __init__(self, type: str, raw: dict[str, str]):
        self.type = type
        self.raw = raw

    def _raw_value(self, attr):
        letter = _LETTERS.get(self.type, {}).get(attr)
        if letter is not None and letter in self.raw:
            return self.raw[letter]
        return self.raw.get(attr)

    def has(self, attr: str) -> bool:
        return self._raw_value(attr) is not None

    def get(self, attr: str, default: str | None = None) -> str | None:
        value = self._raw_value(attr)
        if value is None:
            value = DEFAULTS.get(self.type, {}).get(attr, default)
        return value

    def float(self, attr: str, default: float | None = None) -> float | None:
        try:
            return float(self.get(attr))
        except (TypeError, ValueError):
            return default

    def int(self, attr: str, default: int | None = None) -> int | None:
        # through float first: "2e+1" occurs
        try:
            return int(float(self.get(attr)))
        except (TypeError, ValueError, OverflowError):
            return default

    def flag(self, attr: str, default: bool = False) -> bool:
        return {"Y": True, "N": False}.get(self.get(attr), default)


@dataclass
class OdfDocument:
    path: Path
    version: str
    compacted: bool
    general: dict[str, str]
    objects: dict[str, list[Record]]

    def records(self, type: str) -> list[Record]:
        return self.objects.get(type, [])

    def unknown_fields(self) -> dict[str, set[str]]:
        """Tags of mapped types that are neither mapped nor known to be ignored."""
        result = {}
        for kind, fields in FIELDS.items():
            known = set(fields) if self.compacted else set(fields.values())
            if self.compacted:
                known.update(IGNORED.get(kind, "").split())
            tags = set()
            for record in self.records(kind):
                tags.update(record.raw)
            if tags - known:
                result[kind] = tags - known
        return result


def _check_prolog(path: Path) -> None:
    """Refuse DTDs: archive contents end up here (entity expansion)."""
    with open(path, "rb") as file:
        head = file.read(_HEAD_BYTES)
    if b"<!DOCTYPE" in head or b"<!ENTITY" in head:
        raise DefinitionError(f"{path.name}: document type declarations are not allowed")
    # A DTD precedes the root, so the root must start within the scanned bytes.
    # NUL means UTF-16/32, which the byte scan above cannot read.
    plain = re.sub(rb"<!--.*?-->|<\?.*?\?>", b"", head, flags=re.DOTALL)
    plain = plain.split(b"<!--")[0].split(b"<?")[0]
    if b"\x00" in head or not re.search(rb"<Hauptwerk[\s/>]", plain):
        raise DefinitionError(f"{path.name}: not a Hauptwerk file")


def _check_root(path: Path, root: ET.Element) -> None:
    if root.tag != "Hauptwerk" or root.get("FileFormat") != "Organ":
        raise DefinitionError(f"{path.name}: not an organ definition")


def _fields(element: ET.Element) -> dict[str, str]:
    return {child.tag: child.text or "" for child in element}


# ParseError is a SyntaxError; LookupError/ValueError come from bad encodings.
_PARSE_ERRORS = (OSError, ET.ParseError, LookupError, ValueError)


def read_definition(path: Path) -> OdfDocument:
    path = Path(path)
    try:
        _check_prolog(path)
        root = ET.parse(path).getroot()
    except _PARSE_ERRORS as error:
        raise DefinitionError(f"{path.name}: {error}") from error
    _check_root(path, root)

    general: dict[str, str] = {}
    objects: dict[str, list[Record]] = {}
    for object_list in root.iterfind("ObjectList"):
        kind = object_list.get("ObjectType", "")
        if kind == "_General":
            for element in object_list:
                general.update(_fields(element))
        else:
            objects.setdefault(kind, []).extend(
                Record(kind, _fields(element)) for element in object_list)
        object_list.clear()  # the records replace the tree
    return OdfDocument(path, root.get("FileFormatVersion", ""),
                       general.get(_COMPACTED) == "Y", general, objects)


def read_general(path: Path) -> dict[str, str]:
    """Read `_General` only, without parsing the object lists."""
    path = Path(path)
    try:
        _check_prolog(path)
        with open(path, "rb") as file:
            events = ET.iterparse(file, events=("start", "end"))
            _check_root(path, next(events)[1])
            for event, element in events:
                if event == "end" and element.tag == "_General":
                    return _fields(element)
    except (*_PARSE_ERRORS, StopIteration) as error:
        raise DefinitionError(f"{path.name}: {error}") from error
    return {}


def read_summary(path: Path) -> tuple[str, dict[str, str], list[Record]]:
    """(format version, `_General`, required packages), without keeping the rest."""
    path = Path(path)
    general: dict[str, str] = {}
    packages: list[Record] = []
    wanted = {"_General", "RequiredInstallationPackage"}
    try:
        _check_prolog(path)
        with open(path, "rb") as file:
            events = ET.iterparse(file, events=("start", "end"))
            root = next(events)[1]
            _check_root(path, root)
            version = root.get("FileFormatVersion", "")
            for event, element in events:
                if event != "end" or element.tag != "ObjectList":
                    continue
                kind = element.get("ObjectType", "")
                if kind == "_General":
                    for child in element:
                        general.update(_fields(child))
                elif kind == "RequiredInstallationPackage":
                    packages += [Record(kind, _fields(child)) for child in element]
                wanted.discard(kind)
                if not wanted:
                    break
                root.clear()  # nothing else is kept
    except (*_PARSE_ERRORS, StopIteration) as error:
        raise DefinitionError(f"{path.name}: {error}") from error
    return version, general, packages
