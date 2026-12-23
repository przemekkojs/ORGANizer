import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from tools import build_app, build_engine


def _fake_dist(monkeypatch, tmp_path, calls):
    monkeypatch.setattr(build_app, "DIST", tmp_path)
    monkeypatch.setattr(build_engine, "check", lambda: 0)

    def pyinstaller(command, **_kwargs):
        calls.append(command)
        app = tmp_path / "ORGANizer"
        app.mkdir()
        (app / "ORGANizer.exe").write_bytes(b"exe")
        return 0

    monkeypatch.setattr(build_app.subprocess, "call", pyinstaller)


def test_stale_engine_stops_the_build(monkeypatch, tmp_path):
    calls = []
    _fake_dist(monkeypatch, tmp_path, calls)
    monkeypatch.setattr(build_engine, "check", lambda: 1)
    assert build_app.main([]) == 1
    assert calls == []


def test_build_writes_a_versioned_zip_with_one_top_folder(monkeypatch, tmp_path):
    _fake_dist(monkeypatch, tmp_path, [])
    assert build_app.main([]) == 0
    archive = tmp_path / f"ORGANizer-{build_app.__version__}-win64.zip"
    with zipfile.ZipFile(archive) as opened:
        assert opened.namelist() == ["ORGANizer/ORGANizer.exe"]
    assert list(tmp_path.glob("*.tmp")) == []


@pytest.mark.skipif(sys.platform != "win32", reason="locking of a running .exe")
def test_running_app_is_reported_and_nothing_is_touched(monkeypatch, tmp_path, capsys):
    calls = []
    _fake_dist(monkeypatch, tmp_path, calls)
    app = tmp_path / "ORGANizer"
    app.mkdir()
    (app / "aaa-data").write_bytes(b"x")
    shutil.copy(Path(os.environ["SystemRoot"]) / "System32" / "PING.EXE",
                app / "ORGANizer.exe")
    running = subprocess.Popen([str(app / "ORGANizer.exe"), "-n", "60", "127.0.0.1"],
                               stdout=subprocess.DEVNULL)
    try:
        assert build_app.main([]) == 2
    finally:
        running.kill()
        running.wait()
    assert "Close ORGANizer" in capsys.readouterr().out
    assert calls == [] and (app / "aaa-data").exists()
    assert list(tmp_path.glob("*.zip")) == []
