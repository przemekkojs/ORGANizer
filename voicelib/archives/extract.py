"""Writes validated archive entries into a fresh temporary folder, and cleans it up."""
import ctypes
import lzma
import os
import secrets
import shutil
import stat
import sys
import tempfile
import zipfile
import zlib
from collections.abc import Iterable
from pathlib import Path

from voicelib.archives.safety import ArchiveError, CheckedListing, Rejected
from voicelib.progress import CancelToken, Progress, ProgressFn

DISK_MARGIN = 1024 ** 3
CHUNK = 1024 * 1024
_REPARSE_POINT = 0x400
_OWNER_SUFFIX = ".owner"


def temp_base(*, create: bool = True) -> Path:
    """A short folder (long paths are a problem on Windows): %LOCALAPPDATA%\\ORGANizer\\x."""
    local = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    base = Path(local) / "ORGANizer" / "x"
    if create:
        base.mkdir(parents=True, exist_ok=True)
    return base


def new_extraction_root() -> Path:
    """An empty folder of its own; `<root>.owner` beside it names the process that made it."""
    base = temp_base()
    while True:
        root = base / secrets.token_hex(4)
        try:
            root.mkdir()
            break
        except FileExistsError:
            continue
    root.with_name(root.name + _OWNER_SUFFIX).write_text(str(os.getpid()), encoding="ascii")
    return root


def release_extraction_root(root: Path) -> None:
    remove_tree(root)
    try:
        root.with_name(root.name + _OWNER_SUFFIX).unlink()
    except OSError:
        pass


def _alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.restype = ctypes.c_void_p
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5 or kernel32.GetLastError() == 5  # access denied
        try:
            code = ctypes.c_ulong()
            return bool(kernel32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
                        ) and code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(ctypes.c_void_p(handle))
    try:
        os.kill(pid, 0)  # signal 0 only checks; never used on Windows
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _owner_pid(owner: Path) -> int:
    try:
        return int(owner.read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return 0


def sweep_extraction_roots() -> list[str]:
    """Removes the folders (and owner files) of processes that are gone; returns errors."""
    errors: list[str] = []
    base = temp_base(create=False)
    if not base.is_dir():
        return errors
    for entry in sorted(base.iterdir()):
        if entry.name.endswith(_OWNER_SUFFIX):
            folder = entry.with_name(entry.name[:-len(_OWNER_SUFFIX)])
            if _alive(_owner_pid(entry)):
                continue
            targets = [folder, entry]
        elif entry.with_name(entry.name + _OWNER_SUFFIX).exists():
            continue  # judged through its owner file
        else:
            targets = [entry]  # no owner file: nothing says it is in use
        for target in targets:
            try:
                if target.is_dir() or _is_link(target):
                    remove_tree(target)
                elif target.exists():
                    target.unlink()
            except OSError as error:
                errors.append(f"{target}: {error}")
    return errors


def _is_link(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0)
                                              & _REPARSE_POINT)


def _remove_link(path: Path) -> None:
    try:
        os.rmdir(path)  # a junction or a directory link: removes only the link
    except OSError:
        os.unlink(path)


def _unlink_file(path: Path) -> None:
    try:
        os.unlink(path)
    except PermissionError:
        os.chmod(path, stat.S_IWRITE)
        os.unlink(path)


def remove_tree(path: Path) -> None:
    """Deletes a folder, read-only files included. Links and junctions are removed, never
    followed, so nothing outside the tree is touched."""
    path = Path(path)
    if _is_link(path):
        _remove_link(path)
        return
    if not path.exists():
        return
    with os.scandir(path) as entries:
        children = list(entries)
    for child in children:
        child_path = Path(child.path)
        if _is_link(child_path):
            _remove_link(child_path)
        elif child.is_dir(follow_symlinks=False):
            remove_tree(child_path)
        else:
            _unlink_file(child_path)
    try:
        os.rmdir(path)
    except PermissionError:
        os.chmod(path, stat.S_IWRITE)
        os.rmdir(path)


_READ_ERRORS = (zipfile.BadZipFile, zlib.error, EOFError, lzma.LZMAError, OSError)


def _inside(root: Path, target: Path) -> bool:
    real_root = os.path.realpath(root)
    real = os.path.realpath(target)
    return os.path.commonpath([real_root, real]) == real_root


def extract_entries(archive: Path, listing: CheckedListing, wanted: Iterable[str],
                    dest: Path, *, progress: ProgressFn | None = None,
                    cancel: CancelToken | None = None,
                    keep_existing: bool = False) -> list[Rejected]:
    """Extracts the wanted keys of `listing` below `dest`. A failure or cancel removes
    `dest` (with keep_existing, only the files this call wrote) and re-raises."""
    cancel = cancel or CancelToken()
    dest = Path(dest)
    problems: list[Rejected] = []
    chosen = []
    for key in dict.fromkeys(wanted):
        found = listing.files.get(key)
        if found is None:
            problems.append(Rejected(key, "missing"))
        else:
            chosen.append(found)
    todo = []
    for relative, info in chosen:
        target = dest / relative
        if target.is_file() and not _is_link(target) and target.stat().st_size == info.file_size:
            continue
        todo.append((relative, info, target))
    total = sum(info.file_size for _, info, _ in todo)
    written_files: list[Path] = []
    dest.mkdir(parents=True, exist_ok=True)
    try:
        free = shutil.disk_usage(dest).free
        if free < total + DISK_MARGIN:
            raise ArchiveError(
                f"not enough disk space: {(total + DISK_MARGIN) / 1024 ** 3:.1f} GB needed "
                f"(including a 1 GB margin), {free / 1024 ** 3:.1f} GB free")
        done_bytes = 0
        with zipfile.ZipFile(archive) as source:
            for index, (relative, info, target) in enumerate(todo):
                cancel.check()
                target.parent.mkdir(parents=True, exist_ok=True)
                if not _inside(dest, target.parent):
                    problems.append(Rejected(str(relative), "unsafe-name"))
                    continue
                if os.path.lexists(target):
                    _unlink_file(target) if not _is_link(target) else _remove_link(target)
                written = 0
                corrupt = False
                with open(target, "xb") as out:
                    written_files.append(target)
                    with source.open(info) as data:
                        while True:
                            cancel.check()
                            try:
                                chunk = data.read(CHUNK)
                            except _READ_ERRORS:
                                corrupt = True
                                break
                            if not chunk:
                                break
                            written += len(chunk)
                            if written > info.file_size:
                                corrupt = True
                                break
                            out.write(chunk)
                            if progress:
                                progress(Progress("extract", index, len(todo),
                                                  done_bytes + written, total, str(relative)))
                if corrupt or written != info.file_size:
                    _unlink_file(target)
                    written_files.remove(target)
                    problems.append(Rejected(str(relative), "corrupt"))
                done_bytes += info.file_size
                if progress:
                    progress(Progress("extract", index + 1, len(todo), done_bytes, total,
                                      str(relative)))
    except BaseException:
        if keep_existing:
            for path in written_files:
                try:
                    _unlink_file(path)
                except OSError:
                    pass
        else:
            remove_tree(dest)
        raise
    return problems
