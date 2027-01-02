"""Edition definitions (`packaging/editions.toml`) and the `edition` package a
build writes from them."""
from __future__ import annotations

import re
import tomllib
from dataclasses import asdict, dataclass, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EDITIONS_FILE = ROOT / "packaging" / "editions.toml"
SOURCE_PACKAGE = ROOT / "edition" / "__init__.py"

FEATURES = ("synth", "sampler", "voice_params", "fit", "harmonizer")
LIMITS = {"max_voices": 256, "max_polyphony": 16384}
# feature -> the feature it cannot work without (in cascade order)
REQUIRES = {"voice_params": "synth", "fit": "voice_params"}


@dataclass(frozen=True)
class Edition:
    name: str
    synth: bool
    sampler: bool
    voice_params: bool
    fit: bool
    harmonizer: bool
    max_voices: int
    max_polyphony: int
    custom: bool = False


def _validate(edition: Edition) -> Edition:
    for feature in FEATURES:
        if type(getattr(edition, feature)) is not bool:
            raise ValueError(f"{edition.name}: {feature} must be true or false")
    for feature, needed in REQUIRES.items():
        if getattr(edition, feature) and not getattr(edition, needed):
            raise ValueError(f"{edition.name}: {feature} needs {needed}")
    for limit, highest in LIMITS.items():
        value = getattr(edition, limit)
        if type(value) is not int or not 1 <= value <= highest:
            raise ValueError(f"{edition.name}: {limit} must be 1..{highest}")
    return edition


def load(path: Path = EDITIONS_FILE) -> dict[str, Edition]:
    """The editions of `path`, in file order. ValueError on a broken definition."""
    with open(path, "rb") as file:
        tables = tomllib.load(file)
    keys = {*FEATURES, *LIMITS}
    editions = {}
    for name, table in tables.items():
        if not re.fullmatch(r"[a-z0-9]+", name):
            raise ValueError(f"{name}: an edition name is lower-case letters and digits")
        if not isinstance(table, dict) or set(table) != keys:
            raise ValueError(f"{name}: needs exactly the keys {', '.join(sorted(keys))}")
        editions[name] = _validate(Edition(name, **table))
    return editions


def override(base: Edition, *, no_synth: bool = False, no_sampler: bool = False,
             no_voice_params: bool = False, no_fit: bool = False,
             no_harmonizer: bool = False,
             max_voices: int | None = None, max_polyphony: int | None = None) -> Edition:
    """`base` with features switched off (and what needs them) or other limits;
    `custom` when anything changed."""
    off = {"synth": no_synth, "sampler": no_sampler,
           "voice_params": no_voice_params, "fit": no_fit,
           "harmonizer": no_harmonizer}
    changes: dict = {feature: False for feature, wanted in off.items() if wanted}
    for feature, needed in REQUIRES.items():
        if not changes.get(needed, getattr(base, needed)):
            changes[feature] = False
    for limit, value in (("max_voices", max_voices), ("max_polyphony", max_polyphony)):
        if value is not None:
            changes[limit] = value
    result = _validate(replace(base, **changes))
    return result if result == base else replace(result, custom=True)


def write_package(edition: Edition, root: Path,
                  excluded: tuple[str, ...] = ()) -> None:
    """Write `root/edition/__init__.py` for `edition`: the source file with its
    values replaced. `excluded`: the modules the package lacks."""
    text = SOURCE_PACKAGE.read_text(encoding="utf-8")
    values = asdict(edition)
    del values["custom"]
    values["excluded"] = tuple(excluded)
    for key, value in values.items():
        line = f"{key.upper()} = {value!r}"
        text, count = re.subn(rf"(?m)^{key.upper()} = .*$", lambda _: line, text)
        if count != 1:
            raise ValueError(f"{SOURCE_PACKAGE}: no single line for {key.upper()}")
    target = root / "edition" / "__init__.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
