"""Build the Windows package: `dist/ORGANizer/` and its ZIP.

    python tools/build_app.py [--sign THUMBPRINT]
    python tools/build_app.py --edition lite [--no-fit ...]
    python tools/build_app.py --edition lite --nuitka

With `--edition` (packaging/editions.toml) or an override, the package is built
from a staged copy of the sources without what the edition lacks (tools/stage.py),
with its own engine build. `--nuitka` compiles the sources to machine code
(tools/nuitka_build.py) instead of freezing them with PyInstaller.

With a certificate thumbprint (`--sign`, or the ORGANIZER_SIGN_THUMBPRINT
environment variable) ORGANizer's own binaries are signed before the ZIP is
written; this needs `signtool` from the Windows SDK.

Needs a current engine build (`python tools/build_engine.py`) and PyInstaller
(`requirements-dev.txt`).
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.append(str(ROOT))

from organizer import __version__  # noqa: E402
from tools import build_engine, editions, nuitka_build  # noqa: E402
from tools import stage as staging  # noqa: E402

DIST = ROOT / "dist"
SPEC = ROOT / "packaging" / "organizer.spec"
STAGE = staging.STAGE
NAME = "ORGANizer"
# What this project builds itself; Python and Qt files carry their vendors' signatures.
OWN_BINARIES = (f"{NAME}.exe", "organ_engine*.pyd")
TIMESTAMP_URL = "http://time.certum.pl"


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


def find_signtool() -> str | None:
    """`signtool` from PATH, else from the newest installed Windows SDK."""
    found = shutil.which("signtool")
    if found:
        return found
    kits = Path(os.environ.get("ProgramFiles(x86)", "")) / "Windows Kits" / "10" / "bin"
    tools = sorted(kits.glob("10.*/x64/signtool.exe"),
                   key=lambda tool: [int(part) for part in tool.parts[-3].split(".")])
    return str(tools[-1]) if tools else None


def sign(signtool: str, app_dir: Path, thumbprint: str) -> int:
    """Sign and verify ORGANizer's own binaries; the failing exit code, or 0."""
    files = [str(path) for pattern in OWN_BINARIES
             for path in sorted(app_dir.rglob(pattern))]
    return (subprocess.call([signtool, "sign", "/sha1", thumbprint, "/fd", "sha256",
                             "/tr", TIMESTAMP_URL, "/td", "sha256", *files])
            or subprocess.call([signtool, "verify", "/pa", *files]))


def write_zip(app_dir: Path, dist: Path, version: str, label: str = "") -> Path:
    archive = dist / f"{NAME}-{version}{f'-{label}' if label else ''}-win64.zip"
    partial = archive.with_suffix(".tmp")
    with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as out:
        for path in sorted(app_dir.rglob("*")):
            if path.is_file():
                out.write(path, path.relative_to(app_dir.parent).as_posix())
    partial.replace(archive)
    return archive


def chosen_edition(args) -> editions.Edition | None:
    """The edition asked for; None for the plain build of the sources as they are."""
    switches = {key: getattr(args, key) for key in
                ("no_synth", "no_sampler", "no_voice_params", "no_fit",
                 "max_voices", "max_polyphony")}
    if args.edition is None and all(value is None or value is False
                                    for value in switches.values()):
        return None
    known = editions.load()
    name = args.edition or "full"
    if name not in known:
        raise ValueError(f"unknown edition {name!r}; known: {', '.join(known)}")
    return editions.override(known[name], **switches)


def build_staged_engine(edition: editions.Edition, root: Path) -> int:
    features = [name for name in ("synth", "sampler") if getattr(edition, name)]
    if not features:
        return 0  # a controller-only edition has no engine
    return build_engine.build(
        False, features=features, native_dir=root / "native" / "organ_engine",
        env={"ORGAN_MAX_VOICES": str(edition.max_voices),
             "ORGAN_MAX_POLYPHONY": str(edition.max_polyphony),
             "CARGO_TARGET_DIR": str(ROOT / "build" / "cargo" / edition.name)})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sign", metavar="THUMBPRINT",
                        default=os.environ.get("ORGANIZER_SIGN_THUMBPRINT"),
                        help="SHA-1 thumbprint of the code signing certificate")
    parser.add_argument("--edition", help="an edition of packaging/editions.toml")
    for feature in ("synth", "sampler", "voice-params", "fit"):
        parser.add_argument(f"--no-{feature}", action="store_true",
                            help=f"leave {feature} out")
    parser.add_argument("--max-voices", type=int)
    parser.add_argument("--max-polyphony", type=int)
    parser.add_argument("--nuitka", action="store_true",
                        help="compile with Nuitka (experimental)")
    args = parser.parse_args(argv)
    thumbprint = args.sign
    try:
        edition = chosen_edition(args)
    except ValueError as error:
        print(error)
        return 4
    signtool = find_signtool() if thumbprint else None
    if thumbprint and not signtool:
        print("signtool.exe not found; install the Windows SDK (Signing Tools).")
        return 3
    if edition is None and build_engine.check():
        return 1
    dist = DIST / "nuitka" if args.nuitka else DIST  # never over the other package
    app_dir = dist / NAME
    try:
        clear_app_dir(app_dir)
    except PermissionError:
        print(f"Close ORGANizer (running from {app_dir}) and run again.")
        return 2
    source, spec, label = ROOT, SPEC, ""
    if edition is not None:
        source = staging.stage(edition, STAGE)
        spec = source / "packaging" / SPEC.name
        label = f"{edition.name}-custom" if edition.custom else edition.name
        code = build_staged_engine(edition, source)
        if code:
            return code
    if args.nuitka:
        code = nuitka_build.build(
            source, ROOT / "build" / "nuitka" / (label or "plain"), app_dir)
    else:
        code = subprocess.call(
            [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
             "--distpath", str(DIST), "--workpath", str(ROOT / "build"), str(spec)],
            cwd=source)
    if code:
        return code
    if thumbprint:
        code = sign(signtool, app_dir, thumbprint)
        if code:
            print("Signing failed; no ZIP was written.")
            return code
    print(f"Package: {write_zip(app_dir, dist, __version__, label)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
