"""The staged build: a copy of the sources without what the edition lacks."""
import ast
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from tools import build_app, build_engine, editions, stage

ROOT = Path(__file__).resolve().parent.parent
PACKAGES = ("edition", "midi", "organizer", "sound", "voicelib", "harmonizer")
EDITIONS = editions.load()
FULL = EDITIONS["full"]
COMBINATIONS = {
    **EDITIONS,
    "no-synth": editions.override(FULL, no_synth=True),
    "no-sampler": editions.override(FULL, no_sampler=True),
    "no-voice-params": editions.override(FULL, no_voice_params=True),
    "no-fit": editions.override(FULL, no_fit=True),
    "controller-only": editions.override(FULL, no_synth=True, no_sampler=True),
}


def test_excluded_lists_follow_the_table():
    lite = stage.excluded(EDITIONS["lite"])
    assert "sound/sample_loader.py" in lite and "sound/fit" in lite
    assert "sound/synth" not in lite
    assert "organizer/ui/panels/import_flow.py" in lite
    assert "voicelib/reverbs.py" not in lite and "voicelib/library.py" not in lite
    assert "voicelib/importer.py" in lite
    assert stage.excluded(FULL) == []
    controller = stage.excluded(COMBINATIONS["controller-only"])
    assert {"native", "sound/core.py", "organizer/ui/sound_part.py"} <= set(controller)
    assert "sound/settings.py" not in controller and "sound/spatial.py" not in controller
    assert all((ROOT / path).exists() for path in [*lite, *controller])


def test_the_code_applying_a_correction_goes_with_fit():
    assert "sound/synth/correction.py" in stage.excluded(EDITIONS["lite"])
    assert "sound/synth/correction.py" in stage.excluded(EDITIONS["standard"])
    assert "sound/synth/correction.py" not in stage.excluded(FULL)


def test_a_pipe_ignores_a_correction_without_fit(monkeypatch):
    import numpy as np

    import edition
    from sound.synth.pipe import build_pipe_data

    loud = tuple((12.0,) + (0.0,) * 31 for _ in range(6))

    def tables(correction):
        return build_pipe_data(1, "principal", 60, 261.6, 0, 1.0, 48000,
                               correction=correction).tables

    assert not np.array_equal(tables(loud), tables(None))
    monkeypatch.setattr(edition, "FIT", False)
    assert np.array_equal(tables(loud), tables(None))


def _module_imports(path: Path):
    """The imports that run when `path` is imported: not those in a function or
    under a condition."""
    def walk(body):
        for node in body:
            if isinstance(node, ast.Import):
                yield from (alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                yield node.module
                yield from (f"{node.module}.{alias.name}" for alias in node.names)
            elif isinstance(node, (ast.ClassDef, ast.With)):
                yield from walk(node.body)
            elif isinstance(node, ast.Try):
                yield from walk(node.body)

    yield from walk(ast.parse(path.read_text(encoding="utf-8")).body)


def _exists(root: Path, module: str) -> bool:
    path = root.joinpath(*module.split("."))
    return path.with_suffix(".py").is_file() or path.is_dir()


@pytest.mark.parametrize("name", list(COMBINATIONS))
def test_kept_code_imports_only_kept_modules(name, tmp_path):
    edition = COMBINATIONS[name]
    copy = stage.stage(edition, tmp_path / "stage")
    broken, third_party = [], set()
    for package in PACKAGES:
        for path in (copy / package).rglob("*.py"):
            for module in _module_imports(path):
                third_party.add(module.split(".")[0])
                if module.split(".")[0] in PACKAGES and _exists(ROOT, module) \
                        and not _exists(copy, module):
                    broken.append((path.relative_to(copy).as_posix(), module))
    assert broken == []
    if not (edition.synth or edition.sampler):
        assert not {"numpy", "sounddevice", "organ_engine"} & third_party


def _status():
    return subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, check=True,
                          capture_output=True, text=True).stdout


def test_stage_leaves_the_repository_untouched(tmp_path):
    before = _status()
    source = (ROOT / "edition" / "__init__.py").read_bytes()
    copy = stage.stage(EDITIONS["lite"], tmp_path / "stage")
    assert _status() == before
    assert (ROOT / "edition" / "__init__.py").read_bytes() == source
    assert 'NAME = \'lite\'' in (copy / "edition" / "__init__.py").read_text("utf-8")
    assert (copy / "main.py").is_file() and (copy / "packaging" / "organizer.spec").is_file()
    assert not (copy / "sound" / "fit").exists()
    assert not list(copy.rglob("__pycache__"))
    assert not (copy / "native" / "organ_engine" / "target").exists()


def test_stale_stage_is_removed(tmp_path):
    stale = tmp_path / "stage" / "sound" / "fit" / "old.py"
    stale.parent.mkdir(parents=True)
    stale.write_text("", "utf-8")
    stage.stage(EDITIONS["lite"], tmp_path / "stage")
    assert not stale.exists()


@pytest.mark.parametrize("dest", [ROOT, ROOT.parent, ROOT / "organizer"])
def test_the_sources_are_never_the_stage(dest):
    with pytest.raises(ValueError):
        stage.stage(FULL, dest)
    assert (ROOT / "organizer").is_dir()


def _fake_build(monkeypatch, tmp_path):
    calls = {"engine": [], "pyinstaller": []}
    monkeypatch.delenv("ORGANIZER_SIGN_THUMBPRINT", raising=False)
    monkeypatch.setattr(build_app, "DIST", tmp_path / "dist")
    monkeypatch.setattr(build_app, "STAGE", tmp_path / "stage")
    monkeypatch.setattr(build_engine, "check", lambda: 0)
    monkeypatch.setattr(build_engine, "build",
                        lambda debug, **kwargs: calls["engine"].append(kwargs) or 0)

    def pyinstaller(command, cwd=None, **_kwargs):
        calls["pyinstaller"].append((command, Path(cwd)))
        app = tmp_path / "dist" / "ORGANizer"
        app.mkdir(parents=True)
        (app / "ORGANizer.exe").write_bytes(b"exe")
        return 0

    monkeypatch.setattr(build_app.subprocess, "call", pyinstaller)
    return calls


def _zips(tmp_path):
    return sorted(path.name for path in (tmp_path / "dist").glob("*.zip"))


def test_override_names_the_package_custom(monkeypatch, tmp_path):
    calls = _fake_build(monkeypatch, tmp_path)
    assert build_app.main(["--no-fit"]) == 0
    assert _zips(tmp_path) == [f"ORGANizer-{build_app.__version__}-full-custom-win64.zip"]
    command, cwd = calls["pyinstaller"][0]
    assert cwd == tmp_path / "stage"
    assert command[-1] == str(tmp_path / "stage" / "packaging" / "organizer.spec")
    assert "NAME = 'full-custom'" in (
        tmp_path / "stage" / "edition" / "__init__.py").read_text("utf-8")


def test_edition_build_compiles_its_own_engine(monkeypatch, tmp_path):
    calls = _fake_build(monkeypatch, tmp_path)
    assert build_app.main(["--edition", "lite"]) == 0
    assert _zips(tmp_path) == [f"ORGANizer-{build_app.__version__}-lite-win64.zip"]
    (kwargs,) = calls["engine"]
    assert kwargs["features"] == ["synth"]
    assert kwargs["native_dir"] == tmp_path / "stage" / "native" / "organ_engine"
    assert kwargs["env"]["ORGAN_MAX_VOICES"] == "32"
    assert kwargs["env"]["ORGAN_MAX_POLYPHONY"] == "256"
    assert Path(kwargs["env"]["CARGO_TARGET_DIR"]).parts[-2:] == ("cargo", "lite")


def test_controller_only_builds_no_engine(monkeypatch, tmp_path):
    calls = _fake_build(monkeypatch, tmp_path)
    assert build_app.main(["--no-synth", "--no-sampler"]) == 0
    assert calls["engine"] == []


def test_plain_build_is_unchanged(monkeypatch, tmp_path):
    calls = _fake_build(monkeypatch, tmp_path)
    assert build_app.main([]) == 0
    assert _zips(tmp_path) == [f"ORGANizer-{build_app.__version__}-win64.zip"]
    assert calls["engine"] == [] and calls["pyinstaller"][0][1] == ROOT
    assert not (tmp_path / "stage").exists()


@pytest.mark.parametrize("argv", [["--edition", "nothing"], ["--max-voices", "0"]])
def test_unknown_edition_or_limit_stops_the_build(monkeypatch, tmp_path, argv, capsys):
    calls = _fake_build(monkeypatch, tmp_path)
    assert build_app.main(argv) == 4
    assert calls["pyinstaller"] == [] and capsys.readouterr().out


def test_about_shows_the_edition_of_a_build_only(monkeypatch):
    import edition
    from organizer.ui.about_page import AboutPage
    from tests.fakes import qt_app

    qt_app()
    assert "edition" not in AboutPage().version_label.text()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(edition, "NAME", "lite")
    assert AboutPage().version_label.text().endswith(", lite edition")


def test_the_harmonizer_ships_with_full_only(tmp_path):
    for name in ("lite", "standard"):
        copy = stage.stage(EDITIONS[name], tmp_path / name)
        assert not (copy / "harmonizer").exists()
        assert not (copy / "organizer" / "ui" / "panels" / "harmonizer_panel.py").exists()
    full = stage.stage(FULL, tmp_path / "full")
    for table in ("major.json", "minor.json"):
        assert (full / "harmonizer" / "tables" / table).is_file()
    assert '"harmonizer"' in (ROOT / "packaging" / "organizer.spec").read_text("utf-8")
