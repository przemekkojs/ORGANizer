import pytest

from organizer.services import import_rules as rules
from voicelib.importer import VoiceOverride
from voicelib.pitch import SourceTuning
from voicelib.worker_protocol import PreviewSummary, VoiceRow

TUNING = SourceTuning(440.0, (0.0,) * 12, "measured", None, 1)


def row(stop_id, name, *, keyboard_id=1, selected=True, noise=False, partial=False,
        voice_type="principal", footage="8", anches=False, compass=(36, 96), keys=(36, 60),
        bytes_16=10, single_bytes_16=0):
    return VoiceRow(stop_id, name, name, voice_type, footage, anches, selected, noise,
                    keyboard_id, "Div", keys, partial, 1, bytes_16, 15, (), compass,
                    single_bytes_16)


def summary(rows, **kwargs):
    base = dict(definition="d", organ="O", organ_id="1", builder="b", supplier="s",
                version="3", perspectives=("front",), perspective="front", keyboards=(),
                enclosures=(), keyboard_enclosure=(), tremulants=(), voices=tuple(rows),
                tuning=TUNING, disk_bytes=1, ram_16=1, ram_24=1, problems=(),
                existing_imports=())
    base.update(kwargs)
    return PreviewSummary(**base)


def four():
    return summary([row(1, "Principal"), row(2, "Celeste", partial=True),
                    row(3, "Blower", selected=False, noise=True),
                    row(4, "Orphan", keyboard_id=None)])


def test_initial_edits_follow_the_preview():
    edits = rules.initial_edits(four())
    assert [edits[i].selected for i in (1, 2, 3, 4)] == [True, True, False, True]
    assert [edits[i].extend for i in (1, 2, 3, 4)] == [True, False, True, True]


def test_footage_validation():
    assert rules.validate_footage("2 2/3") == "2 2/3"
    assert rules.validate_footage("") is None
    assert rules.validate_footage("8'") == "8"
    with pytest.raises(ValueError):
        rules.validate_footage("abc")


def test_limits_block_create():
    many = summary([row(i, f"V{i}") for i in range(257)])
    blockers = rules.create_blockers(many, rules.initial_edits(many))
    assert blockers == ["257 voices are selected; a profile holds at most 256."]
    seven = summary([row(i, f"V{i}", keyboard_id=i) for i in range(1, 8)])
    blockers = rules.create_blockers(seven, rules.initial_edits(seven))
    assert blockers == ["The selected voices sit on 7 keyboards; a profile holds at most 6."]
    assert rules.create_blockers(four(), rules.initial_edits(four())) == []


def test_choices_contain_only_real_overrides():
    s = four()
    edits = rules.initial_edits(s)
    picked, extend = rules.choices(s, edits, mode="new", replace_folder=None)
    assert picked.overrides == {} and picked.selected_stop_ids == frozenset({1, 2, 4})
    assert extend == frozenset({1, 4})
    edits[1].voice_type = "reed"
    edits[1].footage = None
    edits[2].name = "Voix"
    edits[3].name = "ignored: not selected"
    picked, _ = rules.choices(s, edits, mode="replace", replace_folder="o-front")
    assert picked.overrides == {1: VoiceOverride(voice_type="reed", footage=""),
                                2: VoiceOverride(name="Voix")}
    assert picked.mode == "replace" and picked.replace_folder == "o-front"


def test_library_only_rows():
    s = four()
    assert [r.stop_id for r in rules.library_only_rows(s, rules.initial_edits(s))] == [4]


def test_totals_text_states():
    gib = 2 ** 30
    text, state = rules.totals_text(gib, gib, 2 * gib, 24, 16 * gib, 75, 100 * gib)
    assert text == ("Disk: 1.0 GB (free 100.0 GB). RAM at 24 bit: 2.0 GB of 12.0 GB allowed.")
    assert state == ""
    assert rules.totals_text(10 * gib, gib, gib, 16, 16 * gib, 75, 10 * gib)[1] == "error"
    assert rules.totals_text(gib, 13 * gib, 13 * gib, 16, 16 * gib, 75, 100 * gib)[1] == "warning"
