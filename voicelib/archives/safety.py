"""Names and sizes inside an archive are untrusted: only validated entries are ever written."""
import stat
import zipfile
from dataclasses import dataclass
from pathlib import PurePosixPath

MAX_ENTRIES = 500_000
MAX_TOTAL_BYTES = 2 * 1024 ** 4
BOMB_RATIO = 1000
BOMB_MIN_BYTES = 256 * 1024 ** 2
MAX_FINAL_PATH = 250

_UTF8_FLAG = 0x800
_ENCRYPTED_FLAG = 0x1
_SUPPORTED_COMPRESSION = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2,
                          zipfile.ZIP_LZMA)
_FORBIDDEN_CHARS = frozenset('<>"|?*')
_RESERVED = frozenset({"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
                      | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)})
_JUNK_FILES = frozenset({".ds_store", "thumbs.db", "desktop.ini"})
_LEGACY_CODEPAGES = ("cp1250", "cp1252")


class ArchiveError(Exception):
    pass


def safe_relative(name: str) -> PurePosixPath | None:
    """The entry name as a relative path, or None when it could leave its folder."""
    if not name or name[0] in "/\\" or ":" in name:
        return None
    parts = name.replace("\\", "/").split("/")
    for part in parts:
        if part in ("", ".", ".."):
            return None
        if any(ord(c) < 32 or ord(c) == 127 or c in _FORBIDDEN_CHARS for c in part):
            return None
        if part[-1] in ". ":
            return None
        if part.split(".", 1)[0].rstrip(" ").upper() in _RESERVED:
            return None
    return PurePosixPath(*parts)


@dataclass(frozen=True)
class Rejected:
    path: str
    reason: str  # "unsafe-name"|"link"|"encrypted"|"bomb"|"too-long"|"duplicate"|"unsupported"


@dataclass(frozen=True)
class CheckedListing:
    files: dict[str, tuple[PurePosixPath, zipfile.ZipInfo]]  # key = casefolded posix path
    rejected: tuple[Rejected, ...]
    total_bytes: int


def _is_junk(name: str) -> bool:
    parts = name.replace("\\", "/").split("/")
    return parts[0] == "__MACOSX" or parts[-1].casefold() in _JUNK_FILES


def _legacy_names(info: zipfile.ZipInfo) -> list[str]:
    """A name without the UTF-8 flag was decoded as cp437; zips made on Windows hold the
    machine's code page, so the same bytes are decoded again as cp1250 and cp1252."""
    if info.flag_bits & _UTF8_FLAG or info.filename.isascii():
        return []
    try:
        raw = info.filename.encode("cp437")
    except UnicodeEncodeError:
        return []
    found = []
    for codepage in _LEGACY_CODEPAGES:
        try:
            decoded = raw.decode(codepage)
        except UnicodeDecodeError:
            continue
        if decoded != info.filename and decoded not in found:
            found.append(decoded)
    return found


def _problem(info: zipfile.ZipInfo, relative: PurePosixPath | None, dest_len: int) -> str | None:
    if relative is None:
        return "unsafe-name"
    if stat.S_ISLNK(info.external_attr >> 16):
        return "link"
    if info.flag_bits & _ENCRYPTED_FLAG:
        return "encrypted"
    if info.compress_type not in _SUPPORTED_COMPRESSION:
        return "unsupported"
    if info.file_size > BOMB_MIN_BYTES and info.file_size > info.compress_size * BOMB_RATIO:
        return "bomb"
    if dest_len + 1 + len(str(relative)) > MAX_FINAL_PATH:
        return "too-long"
    return None


def check_listing(infos: list[zipfile.ZipInfo], dest_len: int) -> CheckedListing:
    """Keeps the entries that are safe to write below a folder whose path has dest_len
    characters. Raises ArchiveError for an archive that is too large to be believed."""
    if len(infos) > MAX_ENTRIES:
        raise ArchiveError(f"the archive has {len(infos)} entries (limit {MAX_ENTRIES})")
    if sum(i.file_size for i in infos) > MAX_TOTAL_BYTES:
        raise ArchiveError("the archive declares an unbelievable total size")
    files: dict[str, tuple[PurePosixPath, zipfile.ZipInfo]] = {}
    rejected: list[Rejected] = []
    total = 0
    for info in infos:
        name = info.filename
        if info.is_dir() or _is_junk(name):
            continue
        relative = safe_relative(name)
        reason = _problem(info, relative, dest_len)
        if reason is None and relative.as_posix().casefold() in files:
            reason = "duplicate"
        if reason is not None:
            rejected.append(Rejected(name, reason))
            continue
        files[relative.as_posix().casefold()] = (relative, info)
        total += info.file_size
        for alternative in _legacy_names(info):
            other = safe_relative(alternative)
            if other is not None and other.as_posix().casefold() not in files \
                    and dest_len + 1 + len(str(other)) <= MAX_FINAL_PATH:
                files[other.as_posix().casefold()] = (other, info)
    return CheckedListing(files, tuple(rejected), total)
