"""packaging/organizer.spec, run with PyInstaller's classes replaced by recorders."""
import ctypes.util
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SONAME = "libportaudio.so.2"
LDCONFIG = f"\t{SONAME} (libc6,x86-64) => /usr/lib/x86_64-linux-gnu/{SONAME}\n"


class _Made:
    pure = scripts = binaries = datas = ()


def _run_spec(monkeypatch, tmp_path, platform, ldconfig=LDCONFIG):
    calls = {}

    def recorder(name):
        def make(*args, **kwargs):
            calls.setdefault(name, []).append((args, kwargs))
            return _Made()
        return make

    (tmp_path / "ORGANizer").mkdir(exist_ok=True)
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(ctypes.util, "find_library", lambda name: SONAME)
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **k: ldconfig)
    runpy.run_path(str(ROOT / "packaging" / "organizer.spec"), init_globals={
        "SPECPATH": str(ROOT / "packaging"), "DISTPATH": str(tmp_path),
        **{name: recorder(name)
           for name in ("Analysis", "PYZ", "EXE", "COLLECT", "BUNDLE")}})
    assert (tmp_path / "ORGANizer" / "LICENSE").is_file()
    return calls


@pytest.mark.parametrize("platform", ["win32", "linux", "darwin"])
def test_only_macos_makes_a_bundle(monkeypatch, tmp_path, platform):
    calls = _run_spec(monkeypatch, tmp_path, platform)
    assert len(calls.get("BUNDLE", [])) == (1 if platform == "darwin" else 0)
    if platform == "darwin":
        options = calls["BUNDLE"][0][1]
        assert options["name"] == "ORGANizer.app"
        assert options["bundle_identifier"] == "io.github.przemekkojs.organizer"


@pytest.mark.parametrize("platform", ["win32", "linux"])
def test_linux_ships_portaudio(monkeypatch, tmp_path, platform):
    options = _run_spec(monkeypatch, tmp_path, platform)["Analysis"][0][1]
    shipped = [source for source, _ in options["binaries"]]
    hooks = [Path(hook).name for hook in options["runtime_hooks"]]
    if platform == "linux":
        assert shipped == [f"/usr/lib/x86_64-linux-gnu/{SONAME}"]
        assert hooks == ["rthook_portaudio.py"]
    else:
        assert shipped == [] and hooks == []


def test_linux_without_portaudio_stops_the_build(monkeypatch, tmp_path):
    with pytest.raises(SystemExit, match="libportaudio2"):
        _run_spec(monkeypatch, tmp_path, "linux", ldconfig="")


def test_the_hook_points_portaudio_at_the_bundled_copy(monkeypatch, tmp_path):
    monkeypatch.setattr(ctypes.util, "find_library", lambda name: f"system-{name}")
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    runpy.run_path(str(ROOT / "packaging" / "rthook_portaudio.py"))
    assert ctypes.util.find_library("portaudio") == str(tmp_path / SONAME)
    assert ctypes.util.find_library("c") == "system-c"
