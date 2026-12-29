"""The WAV files of an accessory, copied into the library folder."""
import struct

import numpy as np
import pytest

from voicelib import percussion
from voicelib.percussion import PercussionImportError, PercussionStore
from voicelib.wav import write_wav24


def wav(folder, name, frames=2000, rate=48000, value=0.5):
    path = folder / name
    write_wav24(path, np.full(frames, value), rate)
    return path


@pytest.fixture
def source(tmp_path):
    folder = tmp_path / "source"
    folder.mkdir()
    return folder


@pytest.fixture
def store(tmp_path):
    return PercussionStore(tmp_path / "library")


def test_import_copies_and_names_the_files_by_note(store, source):
    paths = [wav(source, name) for name in ("60.wav", "c2.wav", "C.wav", "c#.wav", "h1.wav")]
    before = {p: p.read_bytes() for p in paths}
    set_id = store.import_files("glocken", paths)
    files = store.files(set_id)
    assert sorted(files) == [36, 49, 60, 71, 72]
    assert all(path.name == f"{note}.wav" for note, path in files.items())
    assert files[60].parent == store.root / "percussion" / set_id
    assert files[72].read_bytes() == (source / "c2.wav").read_bytes()
    assert {p: p.read_bytes() for p in paths} == before


def test_zimbelstern_and_grancassa_take_one_file_of_any_name(store, source):
    loop = store.files(store.import_files("zimbelstern", [wav(source, "stars.wav")]))
    assert [(note, path.name) for note, path in loop.items()] == [(60, "loop.wav")]
    hit = store.files(store.import_files("grancassa", [wav(source, "boom.wav")]))
    assert [(note, path.name) for note, path in hit.items()] == [(36, "hit.wav")]


@pytest.mark.parametrize("name", ["C4.wav", "bell.wav", "128.wav", "c9.wav"])
def test_a_name_that_is_no_note_is_refused_by_name(store, source, name):
    with pytest.raises(PercussionImportError, match=name):
        store.import_files("celesta", [wav(source, "60.wav"), wav(source, name)])
    assert not (store.root / "percussion").exists()


def test_refused_files(store, source, monkeypatch):
    text = source / "61.wav"
    text.write_text("not audio")
    empty = source / "62.wav"
    empty.write_bytes(b"")
    silent = wav(source, "63.wav", frames=0)
    monkeypatch.setattr(percussion, "MAX_FILE_BYTES", 100)
    big = wav(source, "64.wav")
    monkeypatch.undo()
    for path in (text, empty, silent, source / "65.wav", source):
        with pytest.raises(PercussionImportError, match=path.name):
            store.import_files("bells", [path])
    monkeypatch.setattr(percussion, "MAX_FILE_BYTES", 100)
    with pytest.raises(PercussionImportError, match="64.wav"):
        store.import_files("bells", [big])
    assert percussion.MAX_FILE_BYTES == 100
    assert not list((store.root / "percussion").glob("*"))


def test_the_limit_is_50_mb_and_a_set_has_one_too(store, source, monkeypatch):
    assert percussion.MAX_FILE_BYTES == 50 * 1024 * 1024
    paths = [wav(source, "60.wav"), wav(source, "61.wav")]
    monkeypatch.setattr(percussion, "MAX_SET_BYTES", paths[0].stat().st_size + 1)
    with pytest.raises(PercussionImportError):
        store.import_files("bells", paths)


def test_two_files_for_one_note_or_too_many_are_refused(store, source):
    with pytest.raises(PercussionImportError, match="c1.wav"):
        store.import_files("bells", [wav(source, "60.wav"), wav(source, "c1.wav")])
    with pytest.raises(PercussionImportError):
        store.import_files("grancassa", [wav(source, "1.wav"), wav(source, "2.wav")])
    with pytest.raises(PercussionImportError, match="60.wav"):
        store.import_files("orage", [source / "60.wav"])
    with pytest.raises(PercussionImportError):
        store.import_files("bells", [])
    with pytest.raises(ValueError):
        store.import_files("chamade8", [source / "60.wav"])


@pytest.mark.parametrize("set_id", ["..", "../x", "a/b", "C:/x", "", "gone", None])
def test_a_set_outside_the_library_or_gone_has_no_files(store, source, set_id):
    store.import_files("bells", [wav(source, "60.wav")])
    wav(store.root, "60.wav")
    assert store.files(set_id) == {}


def test_only_the_store_s_own_names_are_read(store, source):
    set_id = store.import_files("bells", [wav(source, "60.wav")])
    folder = store.root / "percussion" / set_id
    wav(folder, "200.wav")
    wav(folder, "other.wav")
    (folder / "61.wav").mkdir()
    assert sorted(store.files(set_id)) == [60]
