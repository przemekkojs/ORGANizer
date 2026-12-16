"""Where a sample set's files are, and which organs an installation holds."""
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from voicelib.odf.reader import read_summary

_DEFINITION_GLOB = "*.Organ_Hauptwerk_xml"


def _is_safe(path: str) -> bool:
    """Sample paths are data from the definition: they must stay in the package."""
    pure = PureWindowsPath(path)  # covers both separators, drives and UNC
    return ("\x00" not in path and not pure.anchor and bool(pure.parts)
            # Windows drops trailing dots and spaces, so ".. " is ".."
            and all(part.rstrip(" .") and ":" not in part for part in pure.parts))


@dataclass(frozen=True)
class SampleSetSource:
    definition_dirs: tuple[Path, ...]
    package_roots: tuple[Path, ...]
    temperament_dirs: tuple[Path, ...]

    @classmethod
    def installed(cls, root: Path) -> "SampleSetSource":
        root = Path(root)
        return cls((root / "OrganDefinitions",), (root / "OrganInstallationPackages",),
                   (root / "Temperaments",))

    def package_dir(self, package_id: int) -> Path | None:
        name = str(package_id).zfill(6)
        return next((root / name for root in self.package_roots
                     if (root / name).is_dir()), None)

    def sample_path(self, package_id: int, path: str) -> Path | None:
        """None for a missing package or an unsafe path; the file may not exist."""
        folder = self.package_dir(package_id)
        if folder is None or not _is_safe(path):
            return None
        return folder / path


@dataclass(frozen=True)
class DefinitionEntry:
    path: Path
    organ: str
    organ_id: str
    supplier: str
    version: str  # FileFormatVersion, or "error"
    required_packages: dict[int, str]
    missing_packages: tuple[int, ...]


def _entry(source: SampleSetSource, path: Path) -> DefinitionEntry:
    try:
        version, general, records = read_summary(path)
        packages = {}
        for record in records:
            package_id = record.int("package_id")
            if package_id is not None:
                packages.setdefault(package_id, record.get("name", ""))
        missing = tuple(sorted(i for i in packages if source.package_dir(i) is None))
    except Exception:  # one bad file must not hide the others
        return DefinitionEntry(path, path.name.split(".Organ_")[0], "", "", "error", {}, ())
    return DefinitionEntry(
        path, general.get("Identification_Name", ""),
        general.get("Identification_UniqueOrganID", ""),
        general.get("Control_OrganDefinitionSupplierName", ""), version, packages, missing)


def scan_installation(source: SampleSetSource) -> list[DefinitionEntry]:
    return [_entry(source, path) for folder in source.definition_dirs
            for path in sorted(Path(folder).glob(_DEFINITION_GLOB))]
