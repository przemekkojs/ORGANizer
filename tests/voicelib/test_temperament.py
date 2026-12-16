import re

import pytest

from organizer.models.engine_options import TEMPERAMENTS
from tests.voicelib.builders import write_temperament
from voicelib import temperaments
from voicelib.odf.reader import DefinitionError
from voicelib.temperament import (BUILTIN_TEMPERAMENTS, find_set_temperament,
                                  read_temperament_file)

SUFFIX = ".Temperament_Hauptwerk_xml"
GENERAL = {"Identification_Name": "St. Maximin Extended",
           "Control_OrganDefinitionSupplierID": "5"}
PUBLISHED = {
    "equal": (0,) * 12,
    "werckmeister3": (11.7, 2.0, 3.9, 5.9, 2.0, 9.8, 0.0, 7.8, 3.9, 0, 7.8, 3.9),
    "kirnberger3": (10.5, 0.5, 3.5, 4.5, -3.0, 8.5, 0.5, 7.0, 2.5, 0, 6.5, -1.0),
    "vallotti": (6, 0, 2, 4, -2, 8, -2, 4, 2, 0, 6, -4),
    "meantone4": (10.3, -13.7, 3.5, 20.6, -3.4, 13.7, -10.2, 6.9, -17.1, 0, 17.1, -6.8),
}


def write(folder, stem, name="St. Maximin - original tuning", supplier_id=5, **kwargs):
    return write_temperament(folder / (stem + SUFFIX), name=name, supplier_id=supplier_id,
                             a4=390.0, offsets_cents=[0] * 12, **kwargs)


def test_file_round_trip(tmp_path):
    offsets = [6.6, -6.3, 3.3, 1.9, -1.5, 7.5, -7.9, 4.5, -4.6, 0, 6.4, -3.7]
    p = write_temperament(tmp_path / ("x" + SUFFIX), name="St. Maximin - original tuning",
                          supplier_id=5, a4=390.0, offsets_cents=offsets)
    t = read_temperament_file(p)
    assert t.a4_hz == pytest.approx(390.0)
    assert t.offsets_cents == pytest.approx(tuple(offsets), abs=0.01)
    assert (t.name, t.supplier_id, t.source_path) == (
        "St. Maximin - original tuning", 5, str(p))


@pytest.mark.parametrize("old, new", [
    ('FileFormat="Temperament"', 'FileFormat="Organ"'),
    ("<MIDINoteNumberOnEightFootStop>69<", "<MIDINoteNumberOnEightFootStop>999<"),
    ("<Hauptwerk ", "<!DOCTYPE Hauptwerk [ ]>\n<Hauptwerk "),
    ("<PitchHz>", "<PitchHz>x"),
    ("</Hauptwerk>", ""),
])
def test_bad_files_are_rejected_and_skipped(tmp_path, old, new):
    p = write(tmp_path, "bad")
    p.write_text(p.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
    with pytest.raises(DefinitionError):
        read_temperament_file(p)
    assert find_set_temperament(GENERAL, [tmp_path]) is None
    write(tmp_path, "good")
    assert find_set_temperament(GENERAL, [tmp_path]).source_path.endswith("good" + SUFFIX)


@pytest.mark.parametrize("value", ["0", "-440", "nan", "inf"])
@pytest.mark.parametrize("note", [10, 64, 69])
def test_bad_pitch_values_are_rejected(tmp_path, value, note):
    p = write(tmp_path, "bad")
    head = f"<MIDINoteNumberOnEightFootStop>{note}</MIDINoteNumberOnEightFootStop><PitchHz>"
    text, count = re.subn(re.escape(head) + "[^<]*", head + value,
                          p.read_text(encoding="utf-8"))
    assert count == 1
    p.write_text(text, encoding="utf-8")
    with pytest.raises(DefinitionError):
        read_temperament_file(p)


def test_set_match_needs_supplier_and_name(tmp_path):
    write(tmp_path, "a")
    assert find_set_temperament(GENERAL, [tmp_path]).name.startswith("St. Maximin")
    caen = {**GENERAL, "Identification_Name": "Caen Surround"}
    assert find_set_temperament(caen, [tmp_path]) is None
    other = {**GENERAL, "Control_OrganDefinitionSupplierID": "29"}
    assert find_set_temperament(other, [tmp_path]) is None
    assert find_set_temperament({}, [tmp_path]) is None
    assert find_set_temperament(GENERAL, [tmp_path / "missing"]) is None


def test_standard_supplier_never_matches(tmp_path):
    write(tmp_path, "a", supplier_id=1)
    general = {**GENERAL, "Control_OrganDefinitionSupplierID": "000001"}
    assert find_set_temperament(general, [tmp_path]) is None


def test_placeholder_is_ignored_and_lowest_id_wins(tmp_path):
    write(tmp_path, "a", temperament_id=2)
    assert find_set_temperament(GENERAL, [tmp_path]) is None
    write(tmp_path, "b", temperament_id=1000)
    write(tmp_path, "c", temperament_id=830)
    assert find_set_temperament(GENERAL, [tmp_path]).key == "830"


def test_builtin_keys_match_engine_options():
    assert set(BUILTIN_TEMPERAMENTS) == set(TEMPERAMENTS) - {"original"}
    assert BUILTIN_TEMPERAMENTS["vallotti"].name == "Vallotti"
    assert all(t.key == key for key, t in BUILTIN_TEMPERAMENTS.items())


def test_builtin_offsets_match_the_published_table():
    assert set(PUBLISHED) == set(BUILTIN_TEMPERAMENTS)
    for key, published in PUBLISHED.items():
        offsets = BUILTIN_TEMPERAMENTS[key].offsets_cents
        assert offsets == pytest.approx(published, abs=0.5), key
        assert offsets[9] == 0.0


def test_builtin_offsets_are_the_shared_table():
    assert set(temperaments.TEMPERAMENTS) == set(BUILTIN_TEMPERAMENTS)
    for key, temperament in BUILTIN_TEMPERAMENTS.items():
        assert temperament.offsets_cents == temperaments.TEMPERAMENTS[key]


def test_pitch_hz_equal_and_meantone():
    equal = BUILTIN_TEMPERAMENTS["equal"]
    assert equal.pitch_hz(60) == pytest.approx(261.6256, abs=1e-4)
    assert equal.pitch_hz(69, 415.0) == pytest.approx(415.0)
    meantone = BUILTIN_TEMPERAMENTS["meantone4"]
    raised = 2 ** (meantone.offsets_cents[0] / 1200)
    assert meantone.pitch_hz(60) == pytest.approx(equal.pitch_hz(60) * raised)
