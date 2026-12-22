"""Build the Windows package: `dist/ORGANizer/` and its ZIP.

    python tools/build_app.py

Needs a current engine build (`python tools/build_engine.py`) and PyInstaller
(`requirements-dev.txt`).
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.append(str(ROOT))

from organizer import __version__  # noqa: E402
from tools import build_engine  # noqa: E402

DIST = ROOT / "dist"
SPEC = ROOT / "packaging" / "organizer.spec"
NAME = "ORGANizer"


def clear_app_dir(app_dir: Path) -> None:
    """Remove the previous build; PermissionError while the app runs from it.

    Windows lets a folder with a running program be renamed, so the check is
    opening the .exe for writing, which a running image refuses."""
    exe = app_dir / f"{NAME}.exe"
    if exe.exists():
        with open(exe, "r+b"):
            pass
    if app_dir.exists():
        shutil.rmtree(app_dir)


def write_zip(app_dir: Path, dist: Path, version: str) -> Path:
    archive = dist / f"{NAME}-{version}-win64.zip"
    partial = archive.with_suffix(".tmp")
    with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as out:
        for path in sorted(app_dir.rglob("*")):
            if path.is_file():
                out.write(path, path.relative_to(app_dir.parent).as_posix())
    partial.replace(archive)
    return archive


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(description=__doc__.splitlines()[0]).parse_args(argv)
    if build_engine.check():
        return 1
    app_dir = DIST / NAME
    try:
        clear_app_dir(app_dir)
    except PermissionError:
        print(f"Close ORGANizer (running from {app_dir}) and run again.")
        return 2
    code = subprocess.call(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
         "--distpath", str(DIST), "--workpath", str(ROOT / "build"), str(SPEC)],
        cwd=ROOT)
    if code:
        return code
    print(f"Package: {write_zip(app_dir, DIST, __version__)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
