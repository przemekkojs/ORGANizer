"""Mixture ranks in the model, the profile and the service."""
import pytest

from organizer.models import VoiceType
from organizer.services.organ_service import OrganService


def _organ(tmp_path):
    organ = OrganService(tmp_path / "organizer.json")
    organ.create_profile("M")
    great = organ.add_keyboard("Great", "Manual", "great", 1)
    voice = organ.add_voice(great.object_id, "Cornett", VoiceType.MIXTURE, "2 2/3")
    return organ, voice.voice_id


def _reloaded(tmp_path, organ):
    other = OrganService(tmp_path / "organizer.json")
    other.load_profile(organ.active_profile_id)
    return other


def test_ranks_and_breaks_survive_the_profile(tmp_path):
    organ, voice_id = _organ(tmp_path)
    organ.set_voice_ranks(voice_id, [("flute", "8'"), ("principal", "1 3/5")], True)
    organ.update_voice(voice_id, name="Renamed")
    organ.save_profile()
    voice = _reloaded(tmp_path, organ).state.voices[voice_id]
    assert voice.ranks == (("flute", "8"), ("principal", "1 3/5"))
    assert voice.repeats is True


def test_unset_ranks_are_not_written(tmp_path):
    organ, voice_id = _organ(tmp_path)
    record = organ.state.to_dict()["voices"][0]
    assert "ranks" not in record and "repeats" not in record


@pytest.mark.parametrize("ranks", [
    [("mixture", "2")], [("flute", "abc")], [("flute", "0")], [("flute", "2")] * 11])
def test_bad_ranks_are_refused(tmp_path, ranks):
    organ, voice_id = _organ(tmp_path)
    with pytest.raises(ValueError):
        organ.set_voice_ranks(voice_id, ranks, None)


def test_the_app_and_the_engine_agree_on_rank_limits():
    from organizer.models import voice_types
    from sound.synth import mixture
    assert voice_types.RANK_TYPES == mixture.RANK_TYPES
    assert voice_types.MAX_RANKS == mixture.MAX_RANKS
