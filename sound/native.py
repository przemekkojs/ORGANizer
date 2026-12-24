"""Loader of the Rust sound core (`native/organ_engine`, built with PyO3)."""
from __future__ import annotations

import importlib
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

REQUIRED_API_VERSION = 11
NATIVE_DIR = Path(__file__).resolve().parent.parent / "native" / "organ_engine"
# Per-checkout install target, so nothing lands in the system site-packages.
NATIVE_SITE = NATIVE_DIR / "build" / "site"
BUILD_COMMAND = "python tools/build_engine.py"


class NativeEngineUnavailable(RuntimeError):
    """The Rust core is not built, or was built for another API version."""


def load_native() -> ModuleType:
    site = str(NATIVE_SITE)
    if NATIVE_SITE.is_dir() and site not in sys.path:
        sys.path.insert(0, site)
    try:
        module = importlib.import_module("organ_engine")
    except ImportError as exc:
        raise NativeEngineUnavailable(
            f"The native sound engine could not be imported ({exc}). "
            f"Build it with: {BUILD_COMMAND}") from exc
    version = getattr(module, "API_VERSION", None)
    if version != REQUIRED_API_VERSION:
        raise NativeEngineUnavailable(
            f"The native sound engine has API version {version}, "
            f"{REQUIRED_API_VERSION} is required; rebuild it with: {BUILD_COMMAND}")
    return module


def create_engine(sample_rate: int, max_polyphony: int) -> Any:
    """A Rust `organ_engine.Engine`; raises NativeEngineUnavailable without a build."""
    return load_native().Engine(sample_rate, max_polyphony)


def source_hash(root: Path = NATIVE_DIR) -> str:
    """FNV-1a 64 of the crate sources; `build.rs` embeds the same value."""
    files = [root / "Cargo.toml", root / "build.rs", *(root / "src").rglob("*.rs")]
    named = sorted((path.relative_to(root).as_posix(), path) for path in files)
    value = 0xcbf29ce484222325
    for name, path in named:
        for byte in name.encode() + b"\0" + path.read_bytes() + b"\0":
            value = ((value ^ byte) * 0x100000001b3) & 0xFFFFFFFFFFFFFFFF
    return f"{value:016x}"
