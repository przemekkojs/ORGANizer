"""Build the user manual: docs/manual/en -> docs/manual/ORGANizer-Manual.pdf."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PDF_NAME = "ORGANizer-Manual.pdf"
PASSES = 3  # contents, references and the page overlays settle on the third
TIMEOUT_S = 600


class BuildError(Exception):
    """The manual could not be built; the old PDF is left as it was."""


def read_version(root: Path) -> str:
    text = (root / "organizer" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'__version__ = "([^"]+)"', text)
    if match is None:
        raise BuildError("No __version__ in organizer/__init__.py.")
    return match.group(1)


def _first_error(log: Path) -> str:
    if log.exists():
        lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
        for index, line in enumerate(lines):
            if line.startswith("!"):
                return "\n".join(lines[index:index + 4])
    return f"See {log}."


def build(root: Path, run=subprocess.run) -> Path:
    manual = root / "docs" / "manual"
    source = manual / "en"
    output = root / "build" / "manual"
    (source / "version.tex").write_text(
        f"\\newcommand{{\\manualversion}}{{{read_version(root)}}}\n", encoding="utf-8")
    output.mkdir(parents=True, exist_ok=True)
    command = ["lualatex", "-interaction=nonstopmode", "-halt-on-error",
               f"-output-directory={output}", "main.tex"]
    for _ in range(PASSES):
        try:
            result = run(command, cwd=source, capture_output=True, text=True,
                         errors="replace", timeout=TIMEOUT_S)
        except FileNotFoundError as error:
            raise BuildError("lualatex not found: install MiKTeX or TeX Live.") from error
        except subprocess.TimeoutExpired as error:
            raise BuildError("lualatex did not finish (a package prompt?).") from error
        if result.returncode != 0:
            raise BuildError(_first_error(output / "main.log"))
    target = manual / PDF_NAME
    temporary = output / PDF_NAME
    shutil.copyfile(output / "main.pdf", temporary)
    try:
        os.replace(temporary, target)
    except PermissionError as error:
        raise BuildError(f"Cannot replace {target}: close the PDF and try again.") from error
    return target


def main() -> int:
    try:
        pdf = build(ROOT)
    except BuildError as error:
        print(f"Manual not built: {error}", file=sys.stderr)
        return 1
    print(f"Built {pdf}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
