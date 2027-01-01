import os
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

from tools import build_app, build_engine


def _fake_dist(monkeypatch, tmp_path, calls, fail=None):
    """`fail` is the signtool verb ("sign" / "verify") that returns 1."""
    monkeypatch.delenv("ORGANIZER_SIGN_THUMBPRINT", raising=False)
    monkeypatch.setattr(build_app, "DIST", tmp_path)
    monkeypatch.setattr(build_engine, "check", lambda: 0)

    def pyinstaller(command, **_kwargs):
        calls.append(command)
        if "PyInstaller" not in command:
            return 1 if command[1] == fail else 0
        app = tmp_path / "ORGANizer"
        engine = app / "_internal" / "organ_engine"
        engine.mkdir(parents=True)
        (app / "ORGANizer.exe").write_bytes(b"exe")
        (engine / "organ_engine.pyd").write_bytes(b"pyd")
        return 0

    monkeypatch.setattr(build_app.subprocess, "call", pyinstaller)
    # The fake package has the Windows layout.
    monkeypatch.setattr(build_app.sys, "platform", "win32")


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
        assert sorted(opened.namelist()) == [
            "ORGANizer/ORGANizer.exe",
            "ORGANizer/_internal/organ_engine/organ_engine.pyd"]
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


def test_build_without_a_thumbprint_signs_nothing(monkeypatch, tmp_path):
    calls = []
    _fake_dist(monkeypatch, tmp_path, calls)
    assert build_app.main([]) == 0
    assert len(calls) == 1


@pytest.mark.parametrize("from_environment", [False, True])
def test_own_binaries_are_signed_and_verified_before_the_zip(
        monkeypatch, tmp_path, from_environment):
    calls, zipped_after = [], []
    _fake_dist(monkeypatch, tmp_path, calls)
    monkeypatch.setattr(build_app, "find_signtool", lambda: "signtool.exe")
    write_archive = build_app.write_archive
    monkeypatch.setattr(build_app, "write_archive",
                        lambda *a: zipped_after.append(len(calls)) or write_archive(*a))
    if from_environment:
        monkeypatch.setenv("ORGANIZER_SIGN_THUMBPRINT", "ABC123")
        assert build_app.main([]) == 0
    else:
        assert build_app.main(["--sign", "ABC123"]) == 0
    app = tmp_path / "ORGANizer"
    files = [str(app / "ORGANizer.exe"),
             str(app / "_internal" / "organ_engine" / "organ_engine.pyd")]
    assert calls[1:] == [
        ["signtool.exe", "sign", "/sha1", "ABC123", "/fd", "sha256",
         "/tr", "http://time.certum.pl", "/td", "sha256", *files],
        ["signtool.exe", "verify", "/pa", *files]]
    assert zipped_after == [3]


@pytest.mark.parametrize("verb", ["sign", "verify"])
def test_failed_signing_writes_no_zip(monkeypatch, tmp_path, verb):
    _fake_dist(monkeypatch, tmp_path, [], fail=verb)
    monkeypatch.setattr(build_app, "find_signtool", lambda: "signtool.exe")
    assert build_app.main(["--sign", "ABC123"]) == 1
    assert list(tmp_path.glob("*.zip")) == []


def test_missing_signtool_stops_before_the_build(monkeypatch, tmp_path, capsys):
    calls = []
    _fake_dist(monkeypatch, tmp_path, calls)
    monkeypatch.setattr(build_app, "find_signtool", lambda: None)
    assert build_app.main(["--sign", "ABC123"]) == 3
    assert calls == []
    assert "signtool" in capsys.readouterr().out


def test_signtool_comes_from_the_newest_windows_sdk(monkeypatch, tmp_path):
    for version in ("10.0.9600.0", "10.0.22000.0"):
        tool = tmp_path / "Windows Kits" / "10" / "bin" / version / "x64"
        tool.mkdir(parents=True)
        (tool / "signtool.exe").write_bytes(b"")
    monkeypatch.setattr(build_app.shutil, "which", lambda _name: None)
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path))
    assert "10.0.22000.0" in build_app.find_signtool()


@pytest.mark.parametrize("system, machine, tag", [
    ("win32", "AMD64", "win64"), ("darwin", "arm64", "macos-arm64"),
    ("linux", "x86_64", "linux-x86_64")])
def test_platform_tag(system, machine, tag):
    assert build_app.platform_tag(system, machine) == tag


def test_a_unix_archive_keeps_the_execute_bit(tmp_path):
    app = tmp_path / "ORGANizer"
    app.mkdir()
    (app / "ORGANizer").write_bytes(b"x")
    (app / "ORGANizer").chmod(0o755)
    archive = build_app.write_archive(app, tmp_path, "1.2.3", tag="linux-x86_64")
    assert archive.name == "ORGANizer-1.2.3-linux-x86_64.tar.gz"
    with tarfile.open(archive) as opened:
        member = opened.getmember("ORGANizer/ORGANizer")
    assert member.mode & 0o111 or sys.platform == "win32"  # no bit to keep there
    assert list(tmp_path.glob("*.tmp")) == []


def test_macos_archives_the_bundle(monkeypatch, tmp_path):
    _fake_dist(monkeypatch, tmp_path, [])
    monkeypatch.setattr(build_app.sys, "platform", "darwin")
    monkeypatch.setattr(build_app.platform, "machine", lambda: "arm64")
    stale = tmp_path / "ORGANizer.app"
    (stale / "old").mkdir(parents=True)

    def pyinstaller(command, **_kwargs):
        assert not stale.exists()
        (stale / "Contents" / "MacOS").mkdir(parents=True)
        (stale / "Contents" / "MacOS" / "ORGANizer").write_bytes(b"x")
        return 0

    monkeypatch.setattr(build_app.subprocess, "call", pyinstaller)
    assert build_app.main([]) == 0
    archive = tmp_path / f"ORGANizer-{build_app.__version__}-macos-arm64.tar.gz"
    with tarfile.open(archive) as opened:
        assert "ORGANizer.app/Contents/MacOS/ORGANizer" in opened.getnames()


def test_windows_on_arm_has_its_own_zip(tmp_path):
    assert build_app.platform_tag("win32", "ARM64") == "win-arm64"
    app = tmp_path / "ORGANizer"
    app.mkdir()
    (app / "ORGANizer.exe").write_bytes(b"x")
    archive = build_app.write_archive(app, tmp_path, "1.2.3", tag="win-arm64")
    assert archive.name == "ORGANizer-1.2.3-win-arm64.zip"
    assert zipfile.is_zipfile(archive)
