"""Compile the Windows package with Nuitka instead of freezing it with PyInstaller.

Used by `tools/build_app.py --nuitka`. The sources (the repository or a staged
edition) become machine code, without docstrings; needs `pip install nuitka`
and the MSVC build tools."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

PACKAGES = ("edition", "midi", "organizer", "sound", "voicelib")
DATA_DIRECTORIES = ("organizer/themes", "organizer/styles", "organizer/assets")
ICON = "organizer/ui/favicon.ico"
EXCLUDES = ("pytest", "optuna", "matplotlib", "librosa", "scipy", "tkinter")


def engine_site(source: Path) -> Path:
    return source / "native" / "organ_engine" / "build" / "site"


def command(source: Path, output: Path, name: str) -> list[str]:
    """The compiler call for the sources in `source`; only what is there goes in."""
    out = [sys.executable, "-m", "nuitka", "--standalone", "--msvc=latest",
           "--enable-plugin=pyside6", "--disable-ccache",
           "--python-flag=no_docstrings", "--windows-console-mode=disable",
           f"--windows-icon-from-ico={source / ICON}",
           f"--output-dir={output}", f"--output-filename={name}.exe",
           f"--report={output / 'report.xml'}"]
    out += [f"--include-package={package}" for package in PACKAGES
            if (source / package / "__init__.py").is_file()]
    excludes = list(EXCLUDES)
    if engine_site(source).is_dir():
        out.append("--include-module=organ_engine")
    else:
        excludes += ["organ_engine"]
    if not (source / "sound" / "entry.py").is_file():  # no sound engine at all
        excludes += ["numpy", "sounddevice"]
    out.append(f"--nofollow-import-to={','.join(excludes)}")
    out += [f"--include-data-dir={source / folder}={folder}"
            for folder in DATA_DIRECTORIES]
    out.append(f"--include-data-files={source / ICON}={ICON}")
    out.append(str(source / "main.py"))
    return out


def build(source: Path, output: Path, app_dir: Path) -> int:
    """Compile `source` into `app_dir`; the compiler's exit code."""
    if output.exists():
        shutil.rmtree(output)
    output.mkdir(parents=True)
    environment = dict(os.environ)
    environment["PYTHONPATH"] = os.pathsep.join(
        [str(source), str(engine_site(source))])
    # No input: a question (a tool download) is answered with its default, no.
    code = subprocess.call(command(source, output, app_dir.name), cwd=source,
                           env=environment, stdin=subprocess.DEVNULL)
    if code:
        return code
    app_dir.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(output / "main.dist"), str(app_dir))
    shutil.copy(source / "LICENSE", app_dir / "LICENSE")
    return 0
