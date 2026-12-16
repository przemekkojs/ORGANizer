import dataclasses
import os
import subprocess

import pytest

from voicelib.library import Library, VoiceRef, default_library_root
from voicelib.voicefile import ImportManifest, VoiceFormatError, dumps


def write_import(library, folder, voices, organ_id="12", perspective="front"):
    path = library.root / folder
    path.mkdir(parents=True)
    names = tuple(f"voice-{i}.voice" for i in range(len(voices)))
    for name, voice in zip(names, voices):
        (path / name).write_text(dumps(voice), encoding="utf-8")
    manifest = ImportManifest(folder, f"Import {folder}", "2026-12-16", "Caen", organ_id,
                              "d.xml", perspective,
                              voices[0].source_tuning, names, {}, None)
    (path / "import.json").write_text(dumps(manifest), encoding="utf-8")
    return path


def test_default_root():
    assert default_library_root().parts[-2:] == (".organizer", "library")


def test_library_lists_valid_voices_and_reports_broken_ones(tmp_library, sample_voice):
    write_import(tmp_library, "a", [sample_voice])
    (tmp_library.root / "a" / "bad.voice").write_text("{", encoding="utf-8")
    (tmp_library.root / "a" / "binary.voice").write_bytes(b"\xff\xfe\x00")
    (tmp_library.root / "a" / "dir.voice").mkdir()
    refs, broken = tmp_library.voices()
    assert refs == [VoiceRef(sample_voice.voice_id, "a/voice-0.voice", "Montre 8", "8",
                             "principal", False, "Import a")]
    assert [p for p, _ in broken] == ["a/bad.voice", "a/binary.voice", "a/dir.voice"]
    assert tmp_library.find_voice(sample_voice.voice_id) == refs[0]
    assert tmp_library.find_voice("nope") is None
    assert tmp_library.load_voice("a\\voice-0.voice") == sample_voice


def test_broken_manifest_and_hidden_folders(tmp_library, sample_voice):
    write_import(tmp_library, ".tmp-1", [sample_voice])
    (tmp_library.root / "b").mkdir()
    (tmp_library.root / "b" / "import.json").write_text("[", encoding="utf-8")
    (tmp_library.root / "stray.txt").write_text("", encoding="utf-8")
    assert tmp_library.imports() == []
    refs, broken = tmp_library.voices()
    assert refs == [] and [p for p, _ in broken] == ["b/import.json"]


def test_missing_root_is_empty(tmp_path):
    library = Library(tmp_path / "absent")
    assert library.imports() == [] and library.voices() == ([], [])


def test_imports_of(tmp_library, sample_voice):
    write_import(tmp_library, "a", [sample_voice])
    write_import(tmp_library, "b", [sample_voice], perspective=None)
    assert [i.folder for i in tmp_library.imports_of("12", "front")] == ["a"]
    assert [i.folder for i in tmp_library.imports_of("12", None)] == ["b"]
    assert tmp_library.imports_of("13", "front") == []


BAD_PATHS = ["../../etc/passwd", "..\\..\\x", "audio/../../x", "/etc/passwd", "\\x",
             "\\\\host\\share\\x", "C:\\x", "C:x", "audio/.. /x", "a\0b", "", "."]


@pytest.mark.parametrize("bad", BAD_PATHS)
def test_audio_path_rejects_escape(tmp_library, bad):
    with pytest.raises(ValueError):
        tmp_library.audio_path("a/x.voice", bad)
    with pytest.raises(ValueError):
        tmp_library.audio_path(bad, "audio/x.wav")


def test_audio_path(tmp_library):
    assert tmp_library.audio_path("a/x.voice", "audio\\1/x.wav") == (
        tmp_library.root / "a" / "audio" / "1" / "x.wav")


@pytest.mark.parametrize("bad", BAD_PATHS + ["a/import.json", "x.voice", "a/b/x.voice"])
def test_voice_paths_are_checked(tmp_library, sample_voice, bad):
    with pytest.raises(VoiceFormatError):
        tmp_library.load_voice(bad)
    with pytest.raises(ValueError):
        tmp_library.save_voice(bad, sample_voice)


def test_load_missing_voice_raises_format_error(tmp_library):
    with pytest.raises(VoiceFormatError):
        tmp_library.load_voice("a/none.voice")


def test_missing_audio(tmp_library, sample_voice):
    write_import(tmp_library, "a", [sample_voice])
    layer = sample_voice.keys[0].layers[0]
    present = tmp_library.audio_path("a/voice-0.voice", layer.attack.file)
    present.parent.mkdir(parents=True)
    present.write_bytes(b"x")
    assert tmp_library.missing_audio("a/voice-0.voice") == [layer.release.file]


def test_unique_folder_name(tmp_library):
    assert tmp_library.unique_folder_name("Caen Surround – front") == "caen-surround-front"
    (tmp_library.root / "caen-surround-front").mkdir()
    assert tmp_library.unique_folder_name("Caen Surround – front") == "caen-surround-front-2"
    (tmp_library.root / "caen-surround-front-2").mkdir()
    assert tmp_library.unique_folder_name("Caen Surround – front") == "caen-surround-front-3"
    assert tmp_library.unique_folder_name("Flûte Łódź") == "flute-lodz"
    assert tmp_library.unique_folder_name("../..") == "import"
    assert tmp_library.unique_folder_name("CON") == "con-2"


def test_save_voice(tmp_library, sample_voice):
    write_import(tmp_library, "a", [sample_voice])
    changed = dataclasses.replace(sample_voice, footage="4")
    tmp_library.save_voice("a/voice-0.voice", changed)
    assert tmp_library.load_voice("a/voice-0.voice") == changed


def test_save_voice_is_atomic(tmp_library, sample_voice, monkeypatch):
    write_import(tmp_library, "a", [sample_voice])

    def fail(*args):
        raise OSError("disk")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError):
        tmp_library.save_voice("a/voice-0.voice",
                               dataclasses.replace(sample_voice, name="x"))
    assert tmp_library.load_voice("a/voice-0.voice") == sample_voice
    assert sorted(p.name for p in (tmp_library.root / "a").iterdir()) == [
        "import.json", "voice-0.voice"]


def test_delete_import_removes_folder(tmp_library, sample_voice):
    write_import(tmp_library, "a", [sample_voice])
    tmp_library.delete_import("a")
    assert list(tmp_library.root.iterdir()) == []


@pytest.mark.parametrize("bad", ["", ".", "..", "../x", "a/b", "C:\\x", ".tmp-1", "a."])
def test_delete_import_rejects_other_paths(tmp_library, sample_voice, bad):
    write_import(tmp_library, "a", [sample_voice])
    (tmp_library.root / ".tmp-1").mkdir()
    with pytest.raises((ValueError, OSError)):
        tmp_library.delete_import(bad)
    assert (tmp_library.root / "a" / "import.json").exists()
    assert (tmp_library.root / ".tmp-1").exists()


def test_linked_folder_is_not_followed(tmp_library, tmp_path, sample_voice):
    outside = write_import(Library(tmp_path / "outside"), "a", [sample_voice])
    link = tmp_library.root / "a"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:  # no symlink privilege: a junction needs none
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)],
                       check=True, capture_output=True)
    assert tmp_library.imports() == [] and tmp_library.voices() == ([], [])
    with pytest.raises(ValueError):
        tmp_library.delete_import("a")
    with pytest.raises(ValueError):
        tmp_library.save_voice("a/voice-0.voice", sample_voice)
    assert (outside / "import.json").exists()


def test_non_ascii_names_round_trip(tmp_path, sample_voice):
    library = Library(tmp_path / "Przemysław" / "library")
    voice = dataclasses.replace(sample_voice, name="Flûte harmonique")
    write_import(library, "a", [voice])
    assert library.voices()[0][0].name == "Flûte harmonique"
    library.save_voice("a/voice-0.voice", voice)
    assert library.load_voice("a/voice-0.voice") == voice
    assert "Flûte" in (library.root / "a" / "voice-0.voice").read_text(encoding="utf-8")
