"""A sample set inside .zip archives, as the SampleSetSource the preview and importer read.

Definitions are extracted when the source is opened; the sample files only when a preview
asks for them, and only the ones the chosen perspective needs.
"""
import dataclasses
import zipfile
from collections.abc import Sequence
from pathlib import Path

from voicelib.archives.extract import extract_entries, new_extraction_root, release_extraction_root
from voicelib.archives.safety import CheckedListing, check_listing
from voicelib.odf.reader import read_definition
from voicelib.organ.model import OrganStructure
from voicelib.organ.structure import build_structure
from voicelib.preview import Problem
from voicelib.progress import CancelToken, Progress, ProgressFn
from voicelib.source import DefinitionEntry, SampleSetSource, _is_safe, scan_installation

_DEFINITIONS = "organdefinitions"
_PACKAGES = "organinstallationpackages"
_TEMPERAMENTS = "temperaments"


def needed_files(structure: OrganStructure, perspective: str | None) -> set[tuple[int, str]]:
    """(package id, path) of every attack and release sample the preview reads."""
    found: set[tuple[int, str]] = set()
    noises = tuple(s for s in structure.noise_stops if s.perspective in (None, perspective))
    for stop in structure.stops + noises:
        keys = structure.filtered_keys(stop, perspective, keep_noise=stop.noise)
        pipes = [pipe for group in keys.values() for pipe in group]
        if not stop.noise:  # the recordings with the tremulant running
            pipes += structure.tremmed_partners(stop, keys, perspective).values()
        for pipe in pipes:
            for layer in pipe.layers:
                for choice in (layer.attack, layer.release, *layer.short_releases):
                    if choice is not None:
                        found.add((choice.sample.package_id, choice.sample.path))
    return found


def entry_key(package_id: int, path: str) -> str:
    return f"{_PACKAGES}/{package_id:06d}/{path.replace(chr(92), '/')}".casefold()


def _direct_child(key: str, folder: str, suffix: str) -> bool:
    return key.startswith(folder + "/") and key.count("/") == 1 and key.endswith(suffix)


def _is_set_file(key: str) -> bool:
    return (_direct_child(key, _DEFINITIONS, ".organ_hauptwerk_xml")
            or _direct_child(key, _TEMPERAMENTS, ".temperament_hauptwerk_xml")
            or _direct_child(key, _PACKAGES, "_hauptwerk_xml"))


class ArchiveSource:
    def __init__(self, archives: Sequence[Path], *, installed_root: Path | None) -> None:
        self._archive_paths = [Path(a) for a in archives]
        self._installed = Path(installed_root) if installed_root else None
        self._root: Path | None = None
        self._listings: list[tuple[Path, CheckedListing]] = []

    # -- opening -------------------------------------------------------

    def open(self, progress: ProgressFn | None, cancel: CancelToken) -> list[DefinitionEntry]:
        self.close()
        self._root = root = new_extraction_root()
        try:
            self._list(root, progress, cancel)
            known = self._package_ids()
            self._extract_set_files(root, progress, cancel)
            entries = scan_installation(SampleSetSource((root / "OrganDefinitions",), (), ()))
        except BaseException:
            self.close()
            raise
        if self._installed is not None:
            known |= {int(p.name) for p in (self._installed / "OrganInstallationPackages").glob("*")
                      if p.is_dir() and p.name.isdigit()}
        return [dataclasses.replace(e, missing_packages=tuple(
            sorted(i for i in e.required_packages if i not in known))) for e in entries]

    def _list(self, root: Path, progress, cancel: CancelToken) -> None:
        self._listings = []
        for index, path in enumerate(self._archive_paths):
            cancel.check()
            if progress:
                progress(Progress("list", index, len(self._archive_paths), current=path.name))
            with zipfile.ZipFile(path) as archive:
                self._listings.append((path, check_listing(archive.infolist(), len(str(root)))))
        if progress:
            progress(Progress("list", len(self._archive_paths), len(self._archive_paths)))

    def _package_ids(self) -> set[int]:
        found = set()
        for _, listing in self._listings:
            for key in listing.files:
                parts = key.split("/")
                if len(parts) >= 3 and parts[0] == _PACKAGES and parts[1].isdigit():
                    found.add(int(parts[1]))
        return found

    def _extract_set_files(self, root: Path, progress, cancel: CancelToken) -> None:
        taken: set[str] = set()
        for path, listing in self._listings:
            wanted = [k for k in listing.files if _is_set_file(k) and k not in taken]
            taken.update(wanted)
            if wanted:
                extract_entries(path, listing, wanted, root, progress=progress, cancel=cancel,
                                keep_existing=True)

    # -- reading -------------------------------------------------------

    def sample_set_source(self) -> SampleSetSource:
        root = self._require_root()
        packages = [root / "OrganInstallationPackages"]
        temperaments = [root / "Temperaments"]
        if self._installed is not None:
            packages.append(self._installed / "OrganInstallationPackages")
            temperaments.append(self._installed / "Temperaments")
        return SampleSetSource((root / "OrganDefinitions",), tuple(packages),
                               tuple(temperaments))

    def prepare(self, definition: Path, perspective: str | None, progress: ProgressFn | None,
                cancel: CancelToken) -> list[Problem]:
        """Extracts the sample files the perspective needs. A file that is in no archive is
        left for the preview to report; one an archive holds but refuses is a Problem."""
        root = self._require_root()
        structure = build_structure(read_definition(Path(definition)))
        if perspective is None:
            perspective = structure.default_perspective()
        problems: list[Problem] = []
        by_archive: dict[int, list[str]] = {}
        names: dict[str, str] = {}
        for package_id, path in sorted(needed_files(structure, perspective)):
            if not _is_safe(path):
                continue
            key = entry_key(package_id, path)
            names[key] = path
            for index, (_, listing) in enumerate(self._listings):
                if key in listing.files:
                    by_archive.setdefault(index, []).append(key)
                    break
            else:
                reason = self._rejected_reason(key)
                if reason:
                    problems.append(Problem("warning", f"archive-{reason}",
                                            f"{path}: the archive entry was refused ({reason})",
                                            path=path))
        for index, wanted in by_archive.items():
            archive, listing = self._listings[index]
            for rejected in extract_entries(archive, listing, wanted, root, progress=progress,
                                            cancel=cancel, keep_existing=True):
                if rejected.reason != "missing":
                    problems.append(Problem(
                        "warning", f"archive-{rejected.reason}",
                        f"{rejected.path}: could not be extracted ({rejected.reason})",
                        path=names.get(rejected.path.casefold(), rejected.path)))
        return problems

    def _rejected_reason(self, key: str) -> str | None:
        for _, listing in self._listings:
            for rejected in listing.rejected:
                if rejected.path.replace("\\", "/").casefold() == key:
                    return rejected.reason
        return None

    def _require_root(self) -> Path:
        if self._root is None:
            raise RuntimeError("the archive source is closed")
        return self._root

    def close(self) -> None:
        root, self._root = self._root, None
        self._listings = []
        if root is not None:
            release_extraction_root(root)
