"""Stored data does not depend on what an edition can use."""
import json

import pytest

import edition
from organizer.models import SampleVoiceRef
from organizer.models import engine_options, synth_data
from organizer.services.organ_service import OrganService
from organizer.services.templates import load_templates
from tests.blocked_imports import run

CORRECTION = [[1.5] * 32 for _ in range(6)]


def _state(service):
    data = service.profile_store.load_profile(service.active_profile_id)
    return json.dumps(data["state"], sort_keys=True)


@pytest.fixture
def full_profile(tmp_path):
    """One profile with everything an edition may lack."""
    from sound.synth.fit_data import FIT_KNOTS

    path = tmp_path / "organizer.json"
    service = OrganService(path)
    service.create_empty_profile("Everything")
    keyboard = service.add_keyboard("Great", "Manual", "great")
    hand, fitted, sampled, noise = (
        service.add_voice(keyboard.object_id, name)
        for name in ("Hand", "Fitted", "Sampled", "Blower"))
    service.set_voice_synth(hand.voice_id, {"brightness": 0.8, "detune": 3.0})
    service.set_voice_synth(fitted.voice_id, {"aggression": 0.9})
    service.apply_voice_fit(fitted.voice_id, [[1.5] * 32 for _ in FIT_KNOTS],
                            {"volume": 2.0}, "Recorded")
    service.set_voice_sample(sampled.voice_id, SampleVoiceRef("id-1", "set/a.voice"))
    service.set_voice_synthesized(sampled.voice_id, True)
    service.set_voice_sample(noise.voice_id, SampleVoiceRef("id-2", "set/b.voice"))
    service.set_voice_noise_role(noise.voice_id, "blower")
    service.set_engine_mode("sampler")
    service.save_profile()
    service = OrganService(path)
    service.save_profile()
    return path, _state(service)


@pytest.mark.parametrize("off", [("SYNTH", "VOICE_PARAMS", "FIT"), ("SAMPLER",),
                                 ("VOICE_PARAMS", "FIT"), ("FIT",),
                                 ("SYNTH", "SAMPLER", "VOICE_PARAMS", "FIT")])
def test_full_profile_survives_a_round_trip_without_features(monkeypatch, full_profile, off):
    path, before = full_profile
    for name in off:
        monkeypatch.setattr(edition, name, False)
    service = OrganService(path)
    service.save_profile()
    assert _state(service) == before
    for key in ('"synth"', '"fit"', '"sample"', '"synthesized"', '"noise_role"',
                '"engine_mode": "sampler"'):
        assert key in before


def test_modes_of_an_edition(monkeypatch):
    assert engine_options.selectable_modes() == ("synth", "sampler", "off")
    assert engine_options.default_new_mode() == "synth"
    monkeypatch.setattr(edition, "SYNTH", False)
    assert engine_options.selectable_modes() == ("sampler", "off")
    assert engine_options.default_new_mode() == "sampler"
    assert engine_options.effective_engine_mode("synth") == "off"
    monkeypatch.setattr(edition, "SAMPLER", False)
    assert engine_options.default_new_mode() == "off"
    assert engine_options.read_engine_mode(None) == "synth"  # the on-disk meaning


@pytest.mark.parametrize("off, mode", [("SYNTH", "sampler"), ("SAMPLER", "synth")])
def test_new_profiles_use_a_mode_the_edition_has(monkeypatch, tmp_path, off, mode):
    monkeypatch.setattr(edition, off, False)
    service = OrganService(tmp_path / "organizer.json")
    assert service.state.engine_mode == mode  # a first start
    service.create_empty_profile("Empty")
    assert service.state.engine_mode == mode
    plan = load_templates()[0].plan()
    assert plan.engine_mode == mode
    service.create_profile_from_plan("From template", plan)
    assert service.state.engine_mode == mode


def test_synth_data_without_the_synthesizer(monkeypatch):
    monkeypatch.setattr(edition, "SYNTH", False)
    assert synth_data.clean_overrides({"brightness": 7.0, "bad": "x"}) == {"brightness": 7.0}
    assert synth_data.clean_overrides(None) == {}
    rows = synth_data.clean_correction(CORRECTION)
    assert rows == tuple(tuple(row) for row in CORRECTION)
    assert synth_data.clean_correction([[1.0] * 3]) is None
    assert synth_data.clean_correction("x") is None


def test_models_import_without_the_synthesizer():
    run("""
    from organizer.models import OrganState
    from organizer.services.organ_service import OrganService
    state = OrganState.from_dict({"voices": [{"id": 1, "name": "A", "synth": {"brightness": 0.7}}],
        "keyboards": [{"id": "k", "name": "Great", "type": "Manual", "device_id": "",
                       "channel": 1, "voice_ids": [1]}]})
    assert state.voices[1].synth == {"brightness": 0.7}
    """, ["sound.synth", "sound.synth_part"], SYNTH=False, VOICE_PARAMS=False, FIT=False)


@pytest.mark.parametrize("name", ["lite", "standard", "full"])
def test_every_offered_template_can_be_created(tmp_path, monkeypatch, name):
    from organizer.services import templates
    from organizer.services.organ_service import OrganService
    from tools import editions

    chosen = editions.load()[name]
    monkeypatch.setattr(edition, "MAX_VOICES", chosen.max_voices)
    offered = templates.load_templates()
    assert offered
    organ = OrganService(tmp_path / "organizer.json")
    for template in offered:
        organ.create_profile_from_plan(template.name, template.plan())
