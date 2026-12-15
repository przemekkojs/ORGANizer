"""Build the Rust sound core into `native/organ_engine/build/site`.

    python tools/build_engine.py            # release build
    python tools/build_engine.py --debug    # debug build
    python tools/build_engine.py --check    # is the build present and current?
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parent.parent))

from sound import native  # noqa: E402


def check() -> int:
    try:
        module = native.load_native()
    except native.NativeEngineUnavailable as exc:
        print(f"organ_engine not built or unusable: {exc}")
        return 1
    expected = native.source_hash()
    if module.SOURCE_HASH != expected:
        print(f"organ_engine is stale (built {module.SOURCE_HASH}, sources "
              f"{expected}); run: {native.BUILD_COMMAND}")
        return 1
    print(f"organ_engine up to date ({expected})")
    return 0


def build(debug: bool) -> int:
    with tempfile.TemporaryDirectory() as wheels:
        command = [sys.executable, "-m", "maturin", "build",
                   "--manifest-path", str(native.NATIVE_DIR / "Cargo.toml"),
                   "--interpreter", sys.executable, "--out", wheels]
        if not debug:
            command.append("--release")
        code = subprocess.call(command)
        if code:
            return code
        wheel = next(Path(wheels).glob("*.whl"))
        try:
            if native.NATIVE_SITE.exists():
                shutil.rmtree(native.NATIVE_SITE)
        except PermissionError:
            print("Close ORGANizer (the sound engine module is in use) and run again.")
            return 2
        return subprocess.call([sys.executable, "-m", "pip", "install", "--no-deps",
                                "--target", str(native.NATIVE_SITE), str(wheel)])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true",
                        help="report whether the build is present and current")
    parser.add_argument("--debug", action="store_true", help="build without optimizations")
    args = parser.parse_args(argv)
    return check() if args.check else build(args.debug)


if __name__ == "__main__":
    sys.exit(main())
