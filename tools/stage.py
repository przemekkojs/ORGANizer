"""A copy of the sources without what an edition lacks, to build a package from.

The repository is never changed: `stage` copies what the package is made of into
`build/stage`, removes the excluded files and writes the edition's own `edition`
package there."""
from __future__ import annotations

import ast
import shutil
from dataclasses import replace
from pathlib import Path

from tools import editions
from tools.editions import Edition

ROOT = Path(__file__).resolve().parent.parent
STAGE = ROOT / "build" / "stage"
COPIED = ("edition", "midi", "organizer", "sound", "voicelib", "harmonizer", "native",
          "packaging",
          "main.py", "LICENSE")
# Build output and caches; `build` and `target` only inside the engine crate.
_CACHES = ("__pycache__", "*.pyc")

_DIALOGS = "organizer/ui/dialogs"
_SAMPLER = ("sound/sampler_part.py", "sound/sample_loader.py", "sound/sampler_voice.py",
            "voicelib/compass/dsp.py", "voicelib/compass/render.py",
            "voicelib/compass/extend.py", f"{_DIALOGS}/sample_voice_dialog.py",
            f"{_DIALOGS}/sample_load_dialog.py", f"{_DIALOGS}/compass_dialog.py",
            "sound/section_samples.py", "voicelib/percussion.py",
            f"{_DIALOGS}/aux_sample_dialog.py")
_NO_LIBRARY = ("sound/samples.py", "sound/sample_pitch.py",
               "organizer/ui/panels/import_flow.py",
               f"{_DIALOGS}/assign_devices_dialog.py",
               f"{_DIALOGS}/import_preview_dialog.py",
               f"{_DIALOGS}/import_progress_dialog.py",
               f"{_DIALOGS}/import_report_dialog.py",
               f"{_DIALOGS}/import_source_dialog.py")
_SYNTH = ("sound/synth", "sound/synth_part.py", "sound/percussion.py", "sound/voice.py", "sound/pipes.py",
          f"{_DIALOGS}/synth_params_dialog.py", "organizer/ui/widgets/rank_editor.py")
_VOICE_PARAMS = (f"{_DIALOGS}/synth_params_dialog.py",
                 "organizer/ui/widgets/rank_editor.py")
_FIT = ("sound/fit", "sound/synth/correction.py", f"{_DIALOGS}/fit_dialog.py",
        f"{_DIALOGS}/match_character_dialog.py",
        "organizer/services/fit_session.py", "organizer/services/character_match.py")
_NO_SOUND = ("organizer/ui/sound_part.py", "native")
_HARMONIZER = ("harmonizer", "organizer/ui/panels/harmonizer_panel.py")


def _relative(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def _module_imports(path: Path):
    """The modules imported when `path` is, not those inside a function or under a
    condition: those are the ones an edition may leave out."""
    def walk(body):
        for node in body:
            if isinstance(node, ast.Import):
                yield from (alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                yield node.module
                yield from (f"{node.module}.{alias.name}" for alias in node.names)
            elif isinstance(node, (ast.ClassDef, ast.With, ast.Try)):
                yield from walk(node.body)

    yield from walk(ast.parse(path.read_text(encoding="utf-8")).body)


def _module_files(module: str) -> list[Path]:
    """The source files importing `module` runs: its packages and itself."""
    path, files = ROOT, []
    for part in module.split("."):
        path = path / part
        if (path / "__init__.py").is_file():
            files.append(path / "__init__.py")
        elif path.with_suffix(".py").is_file():
            files.append(path.with_suffix(".py"))
    return files


def _closure(seeds: list[Path], package: str) -> set[Path]:
    """The files of `package` that importing `seeds` runs."""
    found: set[Path] = set()
    todo = list(seeds)
    while todo:
        for module in _module_imports(todo.pop()):
            if module.split(".")[0] != package:
                continue
            for file in _module_files(module):
                if file not in found:
                    found.add(file)
                    todo.append(file)
    return found


def _outside(package: str, kept: set[Path]) -> list[str]:
    return [_relative(path) for path in sorted((ROOT / package).rglob("*.py"))
            if path not in kept]


def excluded(edition: Edition) -> list[str]:
    """The files and folders, relative to the repository, the edition lacks."""
    out: list[str] = []
    if not edition.sampler:
        out += _SAMPLER
    if not (edition.sampler or edition.fit):
        out += _NO_LIBRARY
        out += [_relative(path) for path in
                sorted((ROOT / "organizer" / "services").glob("import_*.py"))]
        kept: set[Path] = set()
        for name in ("voicelib.reverbs", "voicelib.temperaments"):
            files = _module_files(name)
            kept |= set(files) | _closure(files, "voicelib")
        out += _outside("voicelib", kept)
    if not edition.synth:
        out += _SYNTH
    if not edition.voice_params:
        out += _VOICE_PARAMS
    if not edition.fit:
        out += _FIT
    if not edition.harmonizer:
        out += _HARMONIZER
    if not (edition.synth or edition.sampler):
        out += _NO_SOUND
        gone = [ROOT / path for path in out]
        seeds = [path for package in ("edition", "midi", "organizer")
                 for path in (ROOT / package).rglob("*.py")
                 if not any(path == item or item in path.parents for item in gone)]
        out += _outside("sound", _closure(seeds, "sound"))
    return _without_nested(out)


def _without_nested(paths: list[str]) -> list[str]:
    """Without repeats and without files of a folder that is listed."""
    unique = sorted(set(paths))
    folders = {path for path in unique if (ROOT / path).is_dir()}
    return [path for path in unique
            if not any(path.startswith(folder + "/") for folder in folders)]


def _remove_empty_folders(root: Path) -> None:
    """A folder left without files would still import, as a namespace package."""
    for folder in sorted((path for path in root.rglob("*") if path.is_dir()),
                         key=lambda path: len(path.parts), reverse=True):
        if not any(folder.iterdir()):
            folder.rmdir()


def excluded_modules(edition: Edition) -> tuple[str, ...]:
    """The names a package of `edition` must not be able to import."""
    modules = set()
    for item in excluded(edition):
        path = ROOT / item
        for file in (path.rglob("*.py") if path.is_dir() else [path]):
            parts = file.relative_to(ROOT).with_suffix("").parts
            if file.suffix == ".py" and parts[0] != "native":
                modules.add(".".join(parts).removesuffix(".__init__"))
    if not (edition.synth or edition.sampler):
        modules |= {"numpy", "sounddevice", "organ_engine"}
    return tuple(sorted(modules))


def stage(edition: Edition, dest: Path = STAGE) -> Path:
    """Write the sources of `edition` into `dest`, replacing what was there."""
    dest = Path(dest).resolve()
    if dest == ROOT or dest in ROOT.parents or any(
            dest == ROOT / name or ROOT / name in dest.parents for name in COPIED):
        raise ValueError(f"not a folder for a staged copy: {dest}")
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    crate = ROOT / "native" / "organ_engine"
    caches = shutil.ignore_patterns(*_CACHES)

    def ignore(folder: str, names: list[str]):
        skipped = set(caches(folder, names))
        if Path(folder) == crate:
            skipped |= {"build", "target"}
        return skipped

    for name in COPIED:
        source = ROOT / name
        if source.is_dir():
            shutil.copytree(source, dest / name, ignore=ignore)
        else:
            shutil.copy2(source, dest / name)
    for path in excluded(edition):
        target = dest / path
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
    _remove_empty_folders(dest)
    modules = excluded_modules(edition)
    if edition.custom:
        edition = replace(edition, name=f"{edition.name}-custom")
    editions.write_package(edition, dest, modules)
    return dest
