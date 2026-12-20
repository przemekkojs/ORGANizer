"""Zip builders: every archive the tests use is generated here."""
import stat
import zipfile
from pathlib import Path


def write_zip(path: Path, entries: dict[str, bytes], *, compression=zipfile.ZIP_DEFLATED) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return path


def info(name: str, *, size: int = 10, compressed: int | None = None, flags: int = 0x800,
         compression=zipfile.ZIP_STORED, mode: int | None = None) -> zipfile.ZipInfo:
    """A ZipInfo that was never written: lets a test claim any size, flag or attribute."""
    made = zipfile.ZipInfo(name)
    made.file_size = size
    made.compress_size = size if compressed is None else compressed
    made.flag_bits = flags
    made.compress_type = compression
    if mode is not None:
        made.external_attr = mode << 16
    return made


def symlink_info(name: str) -> zipfile.ZipInfo:
    return info(name, mode=stat.S_IFLNK | 0o777)


def zip_tree(root: Path, archive: Path, *, include=lambda relative: True) -> Path:
    """Zips the files below root (entry names relative to it, '/' separators)."""
    root = Path(root)
    entries = {p.relative_to(root).as_posix(): p.read_bytes()
               for p in sorted(root.rglob("*")) if p.is_file()
               and include(p.relative_to(root).as_posix())}
    return write_zip(archive, entries)


def zip_mini_set(root: Path, directory: Path, *, split: bool = False) -> list[Path]:
    """The mini set as zips: one archive, or (split) the definition apart from each package."""
    directory = Path(directory)
    if not split:
        return [zip_tree(root, directory / "mini.zip")]
    return [
        zip_tree(root, directory / "definition.zip",
                 include=lambda r: not r.startswith("OrganInstallationPackages/")),
        zip_tree(root, directory / "main.zip", include=lambda r: "/000901/" in "/" + r),
        zip_tree(root, directory / "rear.zip", include=lambda r: "/000902/" in "/" + r),
    ]
