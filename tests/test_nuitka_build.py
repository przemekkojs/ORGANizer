"""The compiler call of `build_app.py --nuitka` (nothing is compiled here)."""
from pathlib import Path

from tools import editions, nuitka_build, stage

ROOT = Path(__file__).resolve().parent.parent


def _command(source, tmp_path):
    return nuitka_build.command(source, tmp_path / "out", "ORGANizer")


def test_full_sources_go_in_whole(tmp_path):
    args = _command(ROOT, tmp_path)
    for package in nuitka_build.PACKAGES:
        assert f"--include-package={package}" in args
    assert "--python-flag=no_docstrings" in args
    assert not any("assume-yes" in arg for arg in args)  # never downloads by itself
    assert args[-1] == str(ROOT / "main.py")


def test_controller_only_copy_leaves_the_engine_out(tmp_path):
    cut = editions.override(editions.load()["full"], no_synth=True, no_sampler=True)
    source = stage.stage(cut, tmp_path / "stage")
    args = _command(source, tmp_path)
    nofollow, = [arg for arg in args if arg.startswith("--nofollow-import-to=")]
    assert {"organ_engine", "numpy", "sounddevice"} <= set(
        nofollow.split("=", 1)[1].split(","))
    assert "--include-module=organ_engine" not in args
