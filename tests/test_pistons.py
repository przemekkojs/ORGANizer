"""Fixed pistons MP MF F FF TT RT: computed Generals."""
import os
import random

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

from organizer.models import (  # noqa: E402
    PISTONS,
    VoiceType,
    piston_id,
    piston_name,
    piston_registration,
)
from organizer.services.combination_controller import (  # noqa: E402
    CombinationController,
)
from organizer.services.organ_service import OrganService  # noqa: E402

VOICES = {
    "I": [("Principal", VoiceType.PRINCIPAL, "8", False),
          ("Octave", VoiceType.PRINCIPAL, "4", False),
          ("Mixture", VoiceType.MIXTURE, None, False),
          ("Trompet", VoiceType.REED, "8", True),
          ("Krummhorn", VoiceType.REED, "8", False)],
    "P": [("Subbass", VoiceType.FLUTE, "16", False),
          ("Bass", VoiceType.PRINCIPAL, "8", False),
          ("Choral", VoiceType.PRINCIPAL, "4", False)],
}
ALL = {name for voices in VOICES.values() for name, *_rest in voices}


@pytest.fixture
def rig(tmp_path):
    organ = OrganService(tmp_path / "organizer.json")
    ids = {
        "I": organ.add_keyboard("I", "Manual", "one").object_id,
        "II": organ.add_keyboard("II", "Manual", "two").object_id,
        "P": organ.add_keyboard("P", "Pedal", "pedal").object_id,
    }
    voices = {}
    for keyboard, items in VOICES.items():
        for name, voice_type, footage, anches in items:
            voices[name] = organ.add_voice(
                ids[keyboard], name, voice_type, footage, anches=anches)
    return organ, ids, voices


def _sounding(organ):
    return {v.name for v in organ.state.voices.values() if v.is_enabled}


def _coupler(organ, *key):
    return next(c for c in organ.state.couplers if c.key == key)


def test_names_and_ids():
    assert PISTONS == ("mp", "mf", "f", "ff", "tt", "rt")
    assert piston_name(piston_id("tt")) == "tt"
    assert piston_name("abc") is None and piston_name(None) is None


@pytest.mark.parametrize("name, expected", [
    ("mp", {"Principal", "Subbass", "Bass"}),
    ("mf", {"Principal", "Octave", "Krummhorn", "Subbass", "Bass", "Choral"}),
    ("f", ALL - {"Mixture"}),
    ("ff", ALL),
    ("tt", ALL),
    ("rt", {"Trompet", "Krummhorn"}),
])
def test_stops(rig, name, expected):
    organ, _ids, _voices = rig
    states = piston_registration(organ.state, name).voice_states
    assert {v.name for v in organ.state.voices.values()
            if states[v.voice_id]} == expected


def test_couplers(rig):
    organ, ids, _voices = rig
    one, two, pedal = ids["I"], ids["II"], ids["P"]

    def on(name):
        states = piston_registration(organ.state, name).coupler_states
        return {key for key, value in states.items() if value}

    plain = {(two, one, 0), (two, pedal, 0), (one, pedal, 0),
             (one, one, 0), (two, two, 0), (pedal, pedal, 0)}
    for name in ("mp", "mf", "f", "ff", "rt"):
        assert on(name) == plain
    assert on("tt") == plain | {
        c.key for c in organ.state.couplers if c.octave_shift}


def test_engage_and_release_keep_the_hand_registration(rig):
    organ, _ids, voices = rig
    organ.set_voice_enabled(voices["Octave"].voice_id, True)
    organ.trigger_piston("rt")
    assert organ.active_piston == "rt"
    assert _sounding(organ) == {"Trompet", "Krummhorn"}
    assert voices["Octave"].enabled and not voices["Trompet"].enabled
    organ.trigger_piston("rt")
    assert organ.active_piston is None
    assert _sounding(organ) == {"Octave"}


def test_one_piston_or_general_at_a_time(rig):
    organ, _ids, _voices = rig
    general = organ.create_general("G")
    organ.trigger_general(general.general_id)
    organ.trigger_piston("ff")
    assert organ.active_general_id == "piston:ff"
    organ.trigger_general(general.general_id)
    assert organ.active_piston is None


def test_hand_tremolo_keeps_sounding(rig):
    organ, ids, _voices = rig
    organ.set_tremolo_enabled(ids["I"], True)
    organ.trigger_piston("ff")
    assert organ.tremolo_enabled(ids["I"])


def test_footage_and_new_voices_are_followed(rig):
    organ, ids, voices = rig
    organ.trigger_piston("mp")
    organ.update_voice(voices["Principal"].voice_id, footage="4")
    assert "Principal" not in _sounding(organ)
    organ.add_voice(ids["I"], "Flute", VoiceType.FLUTE, "8")
    assert "Flute" in _sounding(organ)
    organ.trigger_piston("rt")
    organ.add_voice(ids["P"], "Posaune", VoiceType.REED, "16")
    assert "Posaune" in _sounding(organ)


def test_reed_canceler_silences_rt(rig):
    organ, _ids, _voices = rig
    organ.trigger_piston("rt")
    organ.set_canceler("reed", "general", True)
    assert _sounding(organ) == set()


def test_panic_releases_and_set_stores_what_the_piston_gives(rig):
    organ, _ids, _voices = rig
    organ.trigger_piston("ff")
    organ.save_combination(3)
    assert all(organ.combination_states(3).voice_states.values())
    organ.panic_reset_registers()
    assert organ.active_piston is None and _sounding(organ) == set()


def test_release_piston_leaves_a_general_alone(rig):
    organ, _ids, _voices = rig
    general = organ.create_general("G")
    organ.trigger_general(general.general_id)
    organ.release_piston()
    assert organ.active_general_id == general.general_id
    organ.trigger_piston("f")
    organ.release_piston()
    assert organ.active_general_id is None


def test_recall_releases_a_piston_but_not_a_general(rig):
    organ, ids, _voices = rig
    controller = CombinationController(organ)
    organ.save_divisional(0, ids["I"], 0)
    for recall in (controller.trigger, controller.reset, controller.cancel,
                   lambda: organ.recall_divisional(0, ids["I"], 0)):
        organ.trigger_piston("ff")
        recall()
        assert organ.active_piston is None
    general = organ.create_general("G")
    organ.trigger_general(general.general_id)
    controller.trigger()
    assert organ.active_general_id == general.general_id


def test_reset_and_cancel_turn_gc_off_recall_does_not(rig):
    organ, _ids, _voices = rig
    controller = CombinationController(organ)
    organ.set_general_coupler(True)
    controller.trigger()
    assert organ.general_coupler_on
    controller.reset()
    assert not organ.general_coupler_on
    organ.set_general_coupler(True)
    controller.cancel()
    assert not organ.general_coupler_on


def test_random_writes_the_hand_registration(rig):
    organ, ids, _voices = rig
    one, two, pedal = ids["I"], ids["II"], ids["P"]
    general = organ.create_general("G")
    organ.set_general_coupler(True)
    organ.set_coupler(two, one, 0, True)
    organ.trigger_general(general.general_id)
    organ.set_tremolo_enabled(one, True)
    organ.random_registration(random.Random(1))
    assert organ.active_general_id is None and not organ.general_coupler_on
    assert {c.key for c in organ.state.couplers if c.enabled} == {
        (one, one, 0), (two, two, 0), (pedal, pedal, 0)}
    assert organ.tremolo_enabled(one)
    drawn = [v for v in organ.state.voices.values() if v.enabled]
    assert 0 < len(drawn) < len(organ.state.voices)


def test_recalling_after_random_restores(rig):
    organ, _ids, voices = rig
    controller = CombinationController(organ)
    organ.set_voice_enabled(voices["Octave"].voice_id, True)
    organ.save_combination(0)
    organ.random_registration(random.Random(1))
    controller.trigger()
    assert _sounding(organ) == {"Octave"}
