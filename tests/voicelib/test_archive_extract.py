import os
import subprocess
import sys
import threading
import zipfile
from collections import namedtuple

import pytest

from tests.voicelib.archive_fixtures import write_zip
from voicelib.archives import extract
from voicelib.archives.extract import (extract_entries, new_extraction_root,
                                       release_extraction_root, remove_tree,
                                       sweep_extraction_roots)
from voicelib.archives.safety import ArchiveError, check_listing
from voicelib.progress import CancelToken, ImportCancelled

_Usage = namedtuple("_Usage", "total used free")


@pytest.fixture(autouse=True)
def _local_appdata(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
    monkeypatch.setattr(extract, "DISK_MARGIN", 0)


def _listing(archive):
    with zipfile.ZipFile(archive) as z:
        return check_listing(z.infolist(), 20)


def _five(tmp_path):
    return write_zip(tmp_path / "a.zip", {f"d/f{i}.wav": bytes([i]) * 100 for i in range(5)})


def _files(folder):
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())


def test_extracts_only_the_wanted_files(tmp_path):
    archive = _five(tmp_path)
    dest = tmp_path / "out"
    assert extract_entries(archive, _listing(archive), ["d/f1.wav", "d/f3.wav"], dest) == []
    assert _files(dest) == ["d/f1.wav", "d/f3.wav"]
    assert (dest / "d/f3.wav").read_bytes() == bytes([3]) * 100


def test_unknown_keys_are_reported_missing(tmp_path):
    archive = _five(tmp_path)
    problems = extract_entries(archive, _listing(archive), ["d/nope.wav"], tmp_path / "out")
    assert [(p.path, p.reason) for p in problems] == [("d/nope.wav", "missing")]


def test_second_call_skips_existing_files(tmp_path):
    archive = _five(tmp_path)
    dest = tmp_path / "out"
    listing = _listing(archive)
    extract_entries(archive, listing, ["d/f1.wav"], dest)
    marker = dest / "d/f1.wav"
    before = marker.stat().st_mtime_ns
    seen = []
    extract_entries(archive, listing, ["d/f1.wav", "d/f2.wav"], dest, progress=seen.append)
    assert marker.stat().st_mtime_ns == before
    assert _files(dest) == ["d/f1.wav", "d/f2.wav"]
    assert seen and all(p.phase == "extract" and p.bytes_total == 100 for p in seen)


def test_not_enough_space_fails_before_writing(tmp_path, monkeypatch):
    archive = _five(tmp_path)
    monkeypatch.setattr(extract.shutil, "disk_usage", lambda _: _Usage(10, 10, 50))
    dest = tmp_path / "out"
    with pytest.raises(ArchiveError, match="not enough disk space"):
        extract_entries(archive, _listing(archive), ["d/f1.wav"], dest)
    assert not dest.exists()


def test_oversized_entry_is_aborted_and_removed(tmp_path):
    archive = _five(tmp_path)
    listing = _listing(archive)
    listing.files["d/f2.wav"][1].file_size = 40  # claims less than the data holds
    dest = tmp_path / "out"
    problems = extract_entries(archive, listing, ["d/f1.wav", "d/f2.wav"], dest)
    assert [(p.path, p.reason) for p in problems] == [("d/f2.wav", "corrupt")]
    assert _files(dest) == ["d/f1.wav"]


def test_cancel_removes_the_folder(tmp_path):
    archive = _five(tmp_path)
    dest = tmp_path / "out"
    token = CancelToken()

    def progress(report):
        if report.done >= 2:
            token.cancel()

    with pytest.raises(ImportCancelled):
        extract_entries(archive, _listing(archive), [f"d/f{i}.wav" for i in range(5)], dest,
                        progress=progress, cancel=token)
    assert not dest.exists()


def test_cancel_with_keep_existing_removes_only_new_files(tmp_path):
    archive = _five(tmp_path)
    dest = tmp_path / "out"
    listing = _listing(archive)
    extract_entries(archive, listing, ["d/f0.wav"], dest)
    token = CancelToken()
    token.cancel()
    with pytest.raises(ImportCancelled):
        extract_entries(archive, listing, ["d/f0.wav", "d/f1.wav"], dest, cancel=token,
                        keep_existing=True)
    assert _files(dest) == ["d/f0.wav"]


def test_sweep_removes_leftovers_and_keeps_live_roots(tmp_path):
    live = new_extraction_root()
    (live / "x.wav").write_bytes(b"1")
    dead = new_extraction_root()
    (dead / "x.wav").write_bytes(b"1")
    dead.with_name(dead.name + ".owner").write_text("999999999")
    orphan = live.parent / "deadbeef"
    orphan.mkdir()
    assert sweep_extraction_roots() == []
    assert live.exists() and live.with_name(live.name + ".owner").exists()
    assert not dead.exists() and not dead.with_name(dead.name + ".owner").exists()
    assert not orphan.exists()
    release_extraction_root(live)
    assert not live.exists() and not live.with_name(live.name + ".owner").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="junctions are a Windows feature")
def test_remove_tree_does_not_follow_junctions(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("x")
    tree = tmp_path / "tree"
    (tree / "sub").mkdir(parents=True)
    (tree / "sub" / "ro.txt").write_text("y")
    os.chmod(tree / "sub" / "ro.txt", 0o444)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(tree / "link"), str(outside)],
                   check=True, capture_output=True)
    remove_tree(tree)
    assert not tree.exists()
    assert (outside / "keep.txt").read_text() == "x"
