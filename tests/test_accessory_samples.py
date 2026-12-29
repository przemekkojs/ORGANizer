"""Accessory samples in the model, the profile and the sound service."""
import pytest

from organizer.models.aux_registers import accessory_key, stop_key
from organizer.models.sample_ref import SampleVoiceRef
from organizer.services.organ_service import OrganService
from sound.protocol import FullSync, SamplerStatus, VoiceChanged
from tests.test_sound_service import Setup, wait_for

REF = SampleVoiceRef("lib", "imp/a.voice", -3.0)


def _organ(tmp_path):
    organ = OrganService(tmp_path / "organizer.json")
    manual = organ.add_keyboard("Great", "Manual", "a")
    return organ, accessory_key("bells", manual.object_id)


def test_a_library_voice_or_a_set_replace_each_other(tmp_path):
    organ, _key = _organ(tmp_path)
    voice = organ.state.fixed_voices[267]
    organ.set_accessory_sample("bells", REF)
    assert (voice.sample, voice.percussion) == (REF, None)
    organ.set_accessory_sample("bells", "bells-1a2b")
    assert (voice.sample, voice.percussion) == (None, "bells-1a2b")
    organ.set_accessory_sample("bells", None)
    assert (voice.sample, voice.percussion) == (None, None)


@pytest.mark.parametrize("name, ref", [
    ("chamade8", "x"), ("nope", None), ("bells", "../x"), ("bells", ""), ("bells", 3)])
def test_what_is_refused(tmp_path, name, ref):
    organ, _key = _organ(tmp_path)
    with pytest.raises(ValueError):
        organ.set_accessory_sample(name, ref)


def test_the_samples_are_stored_in_the_profile(tmp_path):
    organ, _key = _organ(tmp_path)
    profile = organ.create_profile("Cathedral")
    organ.add_keyboard("Great", "Manual", "a")
    organ.set_accessory_sample("bells", REF)
    organ.set_accessory_sample("celesta", "celesta-1a2b")
    organ.autosave()
    loaded = OrganService(tmp_path / "organizer.json")
    loaded.load_profile(profile)
    assert loaded.state.fixed_voices[267].sample == REF
    assert loaded.state.fixed_voices[264].percussion == "celesta-1a2b"


def test_in_sampler_mode_an_accessory_needs_a_sample(tmp_path):
    organ, key = _organ(tmp_path)
    assert organ.aux_available(key)  # synth mode
    organ.state.engine_mode = "sampler"
    assert not organ.aux_available(key)
    assert organ.aux_available(stop_key(257))
    organ.set_accessory_sample("bells", "bells-1a2b")
    assert organ.aux_available(key)
    organ.set_silent_accessories({267})  # the engine could not read it
    assert not organ.aux_available(key)
    organ.set_accessory_sample("bells", "bells-ffff")
    assert organ.aux_available(key)
    organ.state.engine_mode = "synth"
    organ.set_silent_accessories({267})
    assert organ.aux_available(key)  # synthesized: the refs are kept


@pytest.fixture
def setup(tmp_path):
    s = Setup(tmp_path)
    yield s
    s.service.shutdown()


def _voices(setup, count):
    assert wait_for(lambda: len(setup.process.messages(FullSync)) >= count)
    return {v.voice_id: v for v in setup.process.messages(FullSync)[-1].voices}


def test_the_engine_gets_the_set_only_in_sampler_mode(setup):
    setup.organ.set_accessory_sample("bells", "bells-1a2b")
    setup.run()
    assert _voices(setup, 1)[267].percussion is None
    assert _voices(setup, 1)[267].synthesized
    setup.set_mode("sampler")
    voices = _voices(setup, 2)
    assert voices[267].percussion == "bells-1a2b" and not voices[267].synthesized
    setup.organ.set_accessory_sample("bells", "bells-ffff")
    setup.service.poll()
    assert wait_for(lambda: setup.process.messages(VoiceChanged))
    assert setup.process.messages(VoiceChanged)[-1].percussion == "bells-ffff"


def test_what_the_engine_cannot_read_is_unavailable(setup):
    key = accessory_key("bells", setup.great.object_id)
    setup.run()
    setup.set_mode("sampler")
    setup.organ.set_accessory_sample("bells", "bells-1a2b")
    assert setup.service.voice_silence(267) is None
    assert setup.organ.aux_available(key)
    setup.process.outbox.append(SamplerStatus(((267, "missing-audio"),), 0, True, None))
    setup.service.poll()
    assert setup.service.voice_silence(267) == "missing-audio"
    assert not setup.organ.aux_available(key)
    setup.process.outbox.append(SamplerStatus((), 0, True, None))
    setup.service.poll()
    assert setup.organ.aux_available(key)
