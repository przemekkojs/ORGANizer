import json

import numpy as np
import pytest

from tests.voicelib.builders import write_wav
from voicelib.library import Library
from voicelib.reverbs import (
    DEFINITION_SUFFIX, MAX_SECONDS, ReverbImportError, ReverbLibrary, read_definition,
)

NOISE = (np.random.default_rng(1).standard_normal(4800) * 0.1)

DEFINITION = """<?xml version="1.0" encoding="UTF-8"?>
<Hauptwerk FileFormat="ImpulseResponseReverbDefinition" FileFormatVersion="5.00">
<ObjectList ObjectType="_General"><_General>
<Name>Hauptwerk reverb: Church 07 Prague St. Vit</Name>
<DefaultForUserWetMixSettingPct>41</DefaultForUserWetMixSettingPct>
<IncludedPredelayMs>30</IncludedPredelayMs>
<ApproxConvolverAmplitudeAdjustReqdToMaintainLevelsDb>-13</ApproxConvolverAmplitudeAdjustReqdToMaintainLevelsDb>
<ApproxRT60ReverbTimeMs>5900</ApproxRT60ReverbTimeMs>
<SupplierName>Sonus Paradisi</SupplierName>
</_General></ObjectList></Hauptwerk>"""


def wav(tmp_path, name="room.wav", channels=1, frames=4800, **kw):
    data = np.tile(NOISE[:frames, None], (1, channels)) if channels > 1 else NOISE[:frames]
    return write_wav(tmp_path / name, data.reshape(-1).tolist(), channels=channels, **kw)


def test_import_stereo_and_mono_and_list_sorted(tmp_path):
    lib = ReverbLibrary(tmp_path / "lib")
    b = lib.import_wav(wav(tmp_path, "b.wav", channels=2), "Beta")
    a = lib.import_wav(wav(tmp_path, "a.wav"), "Alpha")
    assert (a.id, b.id) == ("alpha", "beta")
    assert [r.name for r in lib.reverbs()] == ["Alpha", "Beta"]
    assert (a.channels, b.channels, a.sample_rate, a.frames) == (1, 2, 48000, 4800)
    assert lib.impulse_path("alpha").read_bytes() == (tmp_path / "a.wav").read_bytes()


def test_same_name_gets_a_new_id(tmp_path):
    lib = ReverbLibrary(tmp_path / "lib")
    first = lib.import_wav(wav(tmp_path), "Room")
    second = lib.import_wav(wav(tmp_path), "Room")
    assert first.id == "room" and second.id == "room-2"


def test_name_defaults_to_the_file_stem(tmp_path):
    assert ReverbLibrary(tmp_path / "lib").import_wav(wav(tmp_path, "My Hall.wav")).name == "My Hall"


@pytest.mark.parametrize("make", [
    lambda t: (t / "bad.wav").write_bytes(b"not a wav at all"),
    lambda t: (t / "bad.wav").write_bytes(b""),
    lambda t: wav(t, "bad.wav", frames=10),
    lambda t: write_wav(t / "bad.wav", [0.0] * (4800 * 3), channels=3),
])
def test_unusable_files_are_refused_and_leave_nothing(tmp_path, make):
    make(tmp_path)
    lib = ReverbLibrary(tmp_path / "lib")
    with pytest.raises(ReverbImportError):
        lib.import_wav(tmp_path / "bad.wav")
    assert lib.reverbs() == []
    assert not any(p.name.startswith(".tmp") for p in lib.directory.glob("*"))


def test_too_long_is_refused(tmp_path):
    lib = ReverbLibrary(tmp_path / "lib")
    path = write_wav(tmp_path / "long.wav", [0.0] * (8000 * (MAX_SECONDS + 1)),
                     sample_rate=8000, bits=16)
    with pytest.raises(ReverbImportError, match="longer"):
        lib.import_wav(path)


def test_hauptwerk_definition_beside_the_wav_fills_in_the_numbers(tmp_path):
    path = wav(tmp_path, "Church07 {x}-48000Hz.wav")
    (tmp_path / ("Church07 {x}-48000Hz" + DEFINITION_SUFFIX)).write_text(DEFINITION, "utf-8")
    reverb = ReverbLibrary(tmp_path / "lib").import_wav(path)
    assert reverb.name == "Hauptwerk reverb: Church 07 Prague St. Vit"
    assert (reverb.meta.rt60_ms, reverb.meta.predelay_ms, reverb.meta.level_db) == (5900, 30, -13)
    assert reverb.meta.supplier == "Sonus Paradisi"
    stored = json.loads((reverb.path.parent / "reverb.json").read_text("utf-8"))
    assert stored["meta"]["wet_percent"] == 41


def test_definitions_with_entities_or_garbage_are_ignored(tmp_path):
    for text in ("<!DOCTYPE x [<!ENTITY a 'b'>]><x/>", "<<<", "<x><Name></Name></x>"):
        (tmp_path / "d.xml").write_text(text, "utf-8")
        assert read_definition(tmp_path / "d.xml") is None
    assert read_definition(tmp_path / "missing.xml") is None


def test_remove_and_unknown_ids(tmp_path):
    lib = ReverbLibrary(tmp_path / "lib")
    reverb = lib.import_wav(wav(tmp_path), "Room")
    lib.remove("../etc")  # not a plain id: ignored
    assert lib.impulse_path("../room") is None and lib.find("room") is not None
    lib.remove(reverb.id)
    assert lib.reverbs() == [] and lib.find("room") is None
    lib.remove("room")  # already gone: no error


def test_broken_folders_are_skipped(tmp_path):
    lib = ReverbLibrary(tmp_path / "lib")
    lib.import_wav(wav(tmp_path), "Good")
    (lib.directory / "junk").mkdir()
    (lib.directory / "half").mkdir()
    (lib.directory / "half" / "impulse.wav").write_bytes(b"x")
    assert [r.id for r in lib.reverbs()] == ["good"]


def test_reverbs_folder_does_not_look_like_an_import(tmp_path):
    ReverbLibrary(tmp_path / "lib").import_wav(wav(tmp_path), "Room")
    library = Library(tmp_path / "lib")
    assert library.imports() == []
    assert library.unique_folder_name("Reverbs") == "reverbs-2"
