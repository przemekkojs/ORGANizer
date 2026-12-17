import pytest

from organizer.models import UNASSIGNED_DEVICE
from organizer.services.instrument_builder import build_instrument_plan
from organizer.services.organ_service import OrganService
from tests.test_import_rules import TUNING, row, summary
from voicelib.organ.model import KeyboardInfo, TremulantInfo
from voicelib.pitch import SourceTuning
from voicelib.worker_protocol import ImportedVoice, ReportSummary


def kb(keyboard_id, name, first=36, count=58):
    return KeyboardInfo(keyboard_id, name, tuple(range(first, first + count)), (1,))


def report(rows, tuning=TUNING):
    voices = tuple(ImportedVoice(r.stop_id, f"id{r.stop_id}", f"imp/v{r.stop_id}.voice",
                                 r.name, r.voice_type, r.footage, r.anches) for r in rows)
    return ReportSummary("imp", voices, 1, 1, (), 0, tuning, None)


def build(rows, keyboards, **kw):
    s = summary(rows, keyboards=tuple(keyboards), **kw)
    return build_instrument_plan(s, report(rows, s.tuning)), s


def test_keyboards_voices_and_refs():
    rows = [row(1, "Montre", keyboard_id=2), row(2, "Bourdon", keyboard_id=2, voice_type="flute"),
            row(3, "Pedalbass", keyboard_id=1, footage="16")]
    plan, _ = build(rows, [kb(2, "Grand Orgue"), kb(1, "Pedale", count=30)])
    assert [k.name for k in plan.keyboards] == ["Pedale", "Grand Orgue"]
    assert [k.keyboard_type for k in plan.keyboards] == ["Pedal", "Manual"]
    assert [v.name for v in plan.keyboards[1].voices] == ["Montre", "Bourdon"]
    assert plan.keyboards[0].voices[0].library_voice_id == "id3"
    assert plan.keyboards[0].voices[0].rel_path == "imp/v3.voice"


def test_second_pedal_becomes_a_manual():
    rows = [row(1, "A", keyboard_id=1), row(2, "B", keyboard_id=2)]
    plan, _ = build(rows, [kb(1, "Pedal"), kb(2, "Pedale II")])
    assert [k.keyboard_type for k in plan.keyboards] == ["Pedal", "Manual"]


def test_pedal_by_compass_when_the_name_does_not_say():
    rows = [row(1, "A", keyboard_id=1), row(2, "B", keyboard_id=2)]
    plan, _ = build(rows, [kb(2, "Positif"), kb(1, "Clavier I", first=36, count=30)])
    assert plan.keyboards[0].name == "Clavier I" and plan.keyboards[0].keyboard_type == "Pedal"


def test_shared_enclosure_goes_to_the_first_keyboard():
    rows = [row(1, "A", keyboard_id=1), row(2, "B", keyboard_id=2)]
    plan, _ = build(rows, [kb(1, "Great"), kb(2, "Swell")], enclosures=((7, "Box"),),
                    keyboard_enclosure=((1, 7), (2, 7)))
    assert [k.swell_name for k in plan.keyboards] == ["Box", None]
    assert any("Swell" in n and "Box" in n for n in plan.notes)


def test_tremolo_rate_from_the_tremulant_and_clamped():
    rows = [row(1, "A", keyboard_id=1), row(2, "B", keyboard_id=2), row(3, "C", keyboard_id=3)]
    trem = (TremulantInfo(1, "T1", 4.3, (1,)), TremulantInfo(2, "T2", 30.0, (2,)),
            TremulantInfo(3, "T3", None, (3,)))
    plan, _ = build(rows, [kb(1, "A"), kb(2, "B"), kb(3, "C")], tremulants=trem)
    assert [k.tremolo_rate_hz for k in plan.keyboards] == [4.3, 15.0, None]


def test_voice_without_keyboard_stays_library_only():
    rows = [row(1, "A", keyboard_id=1), row(2, "Orphan", keyboard_id=None)]
    plan, _ = build(rows, [kb(1, "Great")])
    assert [v.name for k in plan.keyboards for v in k.voices] == ["A"]
    assert plan.notes == ("1 voices are in the library only: no keyboard plays their division.",)


@pytest.mark.parametrize("a4,source,expected", [
    (390.003, "measured", 390.0), (440.0, "unknown", 440.0), (300.0, "measured", 440.0)])
def test_tuning_original_at_the_source_a4(a4, source, expected):
    tuning = SourceTuning(a4, (0.0,) * 12, source, None, 1)
    plan, _ = build([row(1, "A", keyboard_id=1)], [kb(1, "Great")], tuning=tuning)
    assert (plan.tuning_a4, plan.temperament) == (expected, "original")


def test_too_many_keyboards_raise():
    rows = [row(i, f"V{i}", keyboard_id=i) for i in range(1, 8)]
    with pytest.raises(ValueError, match="7 keyboards"):
        build(rows, [kb(i, f"K{i}") for i in range(1, 8)])


def two_keyboard_plan():
    rows = [row(1, "Montre", keyboard_id=2, anches=False), row(2, "Trompette", keyboard_id=2,
            voice_type="reed", anches=True), row(3, "Bourdon", keyboard_id=1, footage="16")]
    plan, _ = build(rows, [kb(2, "Great"), kb(1, "Pedal", count=30)], enclosures=((7, "Expr"),),
                    keyboard_enclosure=((2, 7),),
                    tremulants=(TremulantInfo(1, "T", 6.0, (2,)),))
    return plan


def test_create_profile_from_plan_builds_the_profile(tmp_path):
    organ = OrganService(tmp_path / "organizer.json")
    organ.create_empty_profile("Old")
    profile_id = organ.create_profile_from_plan("New", two_keyboard_plan())
    assert organ.active_profile_id == profile_id
    state = organ.state
    assert [k.name for k in state.keyboards] == ["Pedal", "Great"]
    assert all(k.device_id == UNASSIGNED_DEVICE for k in state.keyboards)
    assert len({k.channel for k in state.keyboards}) == 2
    great = state.keyboards[1]
    names = {state.voices[i].name: state.voices[i] for i in great.voice_ids}
    assert names["Trompette"].anches and names["Trompette"].sample.library_voice_id == "id2"
    assert state.voices[state.keyboards[0].voice_ids[0]].footage == "16"
    assert state.swells[0].device_id == "" and great.swell_id == state.swells[0].object_id
    assert state.tremolos[great.object_id].rate_hz == 6.0
    assert state.engine_mode == "sampler" and state.temperament == "original"
    assert any(p["profile_id"] == profile_id for p in organ.list_profiles())


def test_failure_rolls_back_to_the_previous_profile(tmp_path, monkeypatch):
    organ = OrganService(tmp_path / "organizer.json")
    old_id = organ.create_empty_profile("Old")
    organ.add_keyboard("Kept", "Manual", UNASSIGNED_DEVICE)
    organ.save_profile()
    calls = []
    real = organ.set_voice_sample

    def failing(voice_id, ref):
        calls.append(voice_id)
        if len(calls) == 2:
            raise RuntimeError("boom")
        real(voice_id, ref)

    monkeypatch.setattr(organ, "set_voice_sample", failing)
    with pytest.raises(RuntimeError):
        organ.create_profile_from_plan("New", two_keyboard_plan())
    assert [p["profile_id"] for p in organ.list_profiles()] == [old_id]
    assert organ.active_profile_id == old_id
    assert [k.name for k in organ.state.keyboards] == ["Kept"]


def test_pedal_by_name_wins_over_compass_even_when_later():
    rows = [row(1, "A", keyboard_id=1), row(2, "B", keyboard_id=2)]
    plan, _ = build(rows, [kb(1, "Clavier I", count=30), kb(2, "Pedale")])
    assert [(k.name, k.keyboard_type) for k in plan.keyboards] == [
        ("Pedale", "Pedal"), ("Clavier I", "Manual")]
