"""Cleaning up after an import worker that was killed (numpy-free)."""
import os
import shutil
from pathlib import Path

_PREFIXES = (".tmp-", ".trash-")


def library_snapshot(root: Path) -> frozenset[str]:
    """Names of the root's ``.tmp-*`` and ``.trash-*`` folders."""
    try:
        return frozenset(n for n in os.listdir(root)
                         if n.startswith(_PREFIXES) and (Path(root) / n).is_dir())
    except OSError:
        return frozenset()


def repair_after_kill(root: Path, before: frozenset[str],
                      replace_folder: str | None) -> list[str]:
    """Remove temp folders the killed import made; put a half-replaced import back.

    ``before`` is ``library_snapshot`` taken when the import started. Returns one line
    per action, for the log.
    """
    root = Path(root)
    actions = []
    new = sorted(library_snapshot(root) - before)
    trash = [n for n in new if n.startswith(".trash-")]
    for name in new:
        if name.startswith(".tmp-"):
            shutil.rmtree(root / name, ignore_errors=True)
            actions.append(f"removed {name}")
    if replace_folder and not (root / replace_folder).exists():
        if len(trash) == 1:
            try:
                os.rename(root / trash[0], root / replace_folder)
                actions.append(f"restored {replace_folder} from {trash[0]}")
                trash = []
            except OSError as error:
                actions.append(f"could not restore {replace_folder}: {error}")
        elif trash:
            actions.append(f"{replace_folder} is missing and {len(trash)} trash folders "
                           f"exist; left alone: {', '.join(trash)}")
    return actions
