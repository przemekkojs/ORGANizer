import pytest

from tests.voicelib.builders import OdfBuilder, write_temperament
from voicelib.odf.reader import DefinitionError, read_definition, read_general
from voicelib.odf.schema import DEFAULTS, FIELDS

NAME = "t.Organ_Hauptwerk_xml"


def test_letters_map_to_fields_and_defaults_fill_in(tmp_path):
    b = OdfBuilder()
    b.general(Identification_Name="Test", AudioOut_AmplitudeLevelAdjustDecibels="-3.5")
    b.add("Pipe_SoundEngine01", pipe_id="7", rank_id="2", harmonic="16")  # no note -> 60
    doc = read_definition(b.write(tmp_path / NAME))
    pipe = doc.records("Pipe_SoundEngine01")[0]
    assert pipe.raw == {"a": "7", "b": "2", "f": "16"}
    assert pipe.int("pipe_id") == 7 and pipe.int("note") == 60 and pipe.float("harmonic") == 16.0
    assert not pipe.has("note") and pipe.has("harmonic")
    assert doc.general["Identification_Name"] == "Test"
    assert doc.compacted and doc.version == "9.00000" and doc.path == tmp_path / NAME


def test_missing_values_and_flags(tmp_path):
    b = OdfBuilder()
    b.add("Keyboard", keyboard_id="1", name="Pédale & co", generate_keys="N")
    b.add("Keyboard", keyboard_id="2", name="")
    doc = read_definition(b.write(tmp_path / NAME))
    first, second = doc.records("Keyboard")
    assert first.get("name") == "Pédale & co" and first.flag("generate_keys") is False
    assert second.flag("generate_keys") is True and second.int("key_count") == 61
    assert second.get("name") == "" and second.int("name") is None
    assert second.get("division_id") is None and second.get("division_id", "x") == "x"
    assert second.int("division_id", 5) == 5 and second.float("division_id") is None
    assert second.flag("division_id", True) is True
    assert doc.records("Stop") == []


def test_float_text_like_2e1_parses_as_int(tmp_path):
    b = OdfBuilder()
    b.add("Tremulant", tremulant_id="1", f="2e+1")
    doc = read_definition(b.write(tmp_path / NAME))
    assert doc.records("Tremulant")[0].int("f") == 20


def test_uncompacted_tags_use_attr_names(tmp_path):
    b = OdfBuilder(version="6.00", compacted=False)
    b.add("Stop", stop_id="3", name="Flute", division_id="1")
    doc = read_definition(b.write(tmp_path / NAME))
    stop = doc.records("Stop")[0]
    assert stop.raw == {"stop_id": "3", "name": "Flute", "division_id": "1"}
    assert stop.int("stop_id") == 3 and stop.get("name") == "Flute" and stop.has("division_id")
    assert not doc.compacted and doc.version == "6.00" and doc.unknown_fields() == {}


def test_unknown_fields_are_reported(tmp_path):
    b = OdfBuilder()
    b.add("Stop", stop_id="1", y="?")
    b.add("DisplayPage", a="1")  # unmapped type: not reported
    doc = read_definition(b.write(tmp_path / NAME))
    assert doc.unknown_fields() == {"Stop": {"y"}}


def test_every_letter_in_fields_is_unique_per_type():
    for t, m in FIELDS.items():
        assert len(set(m.values())) == len(m), t


def test_defaults_name_mapped_attrs():
    for t, m in DEFAULTS.items():
        assert set(m) <= set(FIELDS[t].values()), t


@pytest.mark.parametrize("payload", [
    b'<!DOCTYPE x [<!ENTITY a "b">]><Hauptwerk FileFormat="Organ"/>',
    b'<Hauptwerk FileFormat="Temperament"/>',
    b'<Other FileFormat="Organ"/>',
    b"not xml",
    b'<!--' + b" " * 5000 + b'--><!DOCTYPE x [<!ENTITY a "b">]><Hauptwerk FileFormat="Organ"/>',
    b'<!--<Hauptwerk -->' + b" " * 5000 + b'<!DOCTYPE x><Hauptwerk FileFormat="Organ"/>',
    '<!DOCTYPE x><Hauptwerk FileFormat="Organ"/>'.encode("utf-16"),
    b'<?xml version="1.0" encoding="nope"?><Hauptwerk FileFormat="Organ"/>',
])
@pytest.mark.parametrize("read", [read_definition, read_general])
def test_rejects_doctype_wrong_kind_and_garbage(tmp_path, payload, read):
    p = tmp_path / "bad.Organ_Hauptwerk_xml"
    p.write_bytes(payload)
    with pytest.raises(DefinitionError):
        read(p)


@pytest.mark.parametrize("read", [read_definition, read_general])
def test_missing_file_is_a_definition_error(tmp_path, read):
    with pytest.raises(DefinitionError):
        read(tmp_path / "absent")


def test_read_general_stops_early(tmp_path):
    b = OdfBuilder()
    b.general(Identification_Name="Early", OrganInfo_Builder="")
    b.add("Stop", stop_id="1")
    p = b.write(tmp_path / NAME)
    p.write_bytes(p.read_bytes().replace(b"</Hauptwerk>", b"<broken"))
    general = read_general(p)
    assert general["Identification_Name"] == "Early" and general["OrganInfo_Builder"] == ""
    with pytest.raises(DefinitionError):
        read_definition(p)


def test_temperament_writer(tmp_path):
    offsets = [6.0, 0, 0, 0, 0, 0, 0, 0, 0, 1.0, 0, 0]
    p = write_temperament(tmp_path / "x", name="N", supplier_id=5, a4=390, offsets_cents=offsets)
    text = p.read_text(encoding="utf-8")
    assert text.count("<note>") == 133 and "<SupplierID>000005</SupplierID>" in text
    assert "<MIDINoteNumberOnEightFootStop>69</MIDINoteNumberOnEightFootStop><PitchHz>390.0<" in text
