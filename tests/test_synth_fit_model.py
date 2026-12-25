"""A voice's fit: model, profile storage and the engine message."""
import json

import pytest

from organizer.models.synth_fit import NEUTRAL_PARAMS, VoiceFit, read_voice_fit
from organizer.models.voice_types import VoiceType
from organizer.services.organ_service import OrganService
from organizer.services.sound_service import _voice_message
from sound.protocol import VoiceAdded

C = tuple((2.0,) * 32 for _ in range(6))
MEASURED = {"volume_db": -6.0, "noise": 0.2, "attack": 2.0}
BEFORE = {"width": 0.8, "brightness": 0.9}


def _organ(tmp_path):
    organ = OrganService(tmp_path / "organizer.json")
    organ.create_empty_profile("P")
    keyboard = organ.add_keyboard("Great", "Manual", "great-device")
    voice = organ.add_voice(keyboard.object_id, "Principal", VoiceType.PRINCIPAL, "8")
    organ.set_voice_synth(voice.voice_id, BEFORE)
    organ.save_profile()
    return organ, voice


def test_apply_sets_neutral_and_measured_sliders_and_keeps_the_rest(tmp_path):
    organ, voice = _organ(tmp_path)
    organ.apply_voice_fit(voice.voice_id, C, MEASURED, "Lib 8'")
    assert voice.synth == {"width": 0.8, **NEUTRAL_PARAMS, **MEASURED}
    assert voice.fit == VoiceFit(C, BEFORE, "Lib 8'")


def test_fit_again_then_remove_restores_the_first_sliders(tmp_path):
    organ, voice = _organ(tmp_path)
    organ.apply_voice_fit(voice.voice_id, C, MEASURED, "A")
    organ.set_voice_synth(voice.voice_id, {**voice.synth, "brightness": 0.1})
    organ.apply_voice_fit(voice.voice_id, C, MEASURED, "B")
    assert voice.fit.source == "B"
    organ.remove_voice_fit(voice.voice_id)
    assert voice.fit is None and voice.synth == BEFORE
    organ.remove_voice_fit(voice.voice_id)  # nothing to remove
    assert voice.synth == BEFORE


def test_changing_the_type_removes_the_fit_and_restores_sliders(tmp_path):
    organ, voice = _organ(tmp_path)
    organ.apply_voice_fit(voice.voice_id, C, MEASURED, "A")
    organ.update_voice(voice.voice_id, voice_type=VoiceType.FLUTE)
    assert voice.fit is None and voice.synth == BEFORE


def test_rename_footage_and_same_type_keep_it(tmp_path):
    organ, voice = _organ(tmp_path)
    organ.apply_voice_fit(voice.voice_id, C, MEASURED, "A")
    organ.update_voice(voice.voice_id, name="X", footage="4", voice_type=VoiceType.PRINCIPAL)
    assert voice.fit is not None and voice.synth["volume_db"] == -6.0


def test_fit_round_trips_through_the_profile(tmp_path):
    organ, voice = _organ(tmp_path)
    organ.save_profile()
    path = next(p for p in tmp_path.rglob("P.json"))
    assert "fit" not in json.loads(path.read_text(encoding="utf-8"))["state"]["voices"][0]
    organ.apply_voice_fit(voice.voice_id, C, MEASURED, "A")
    organ.flush()
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["version"] == 13
    assert saved["state"]["voices"][0]["fit"]["source"] == "A"
    reloaded = OrganService(tmp_path / "organizer.json")
    assert reloaded.state.voices[voice.voice_id].fit == VoiceFit(C, BEFORE, "A")


@pytest.mark.parametrize("broken", [
    None, 5, {}, {"correction": [[1.0] * 32] * 5, "previous": {}, "source": "A"},
    {"correction": [["x"] * 32] * 6, "previous": {}, "source": "A"},
])
def test_broken_fit_on_disk_is_dropped(broken):
    assert read_voice_fit(broken) is None


def test_read_voice_fit_cleans_previous_and_source():
    fit = read_voice_fit({"correction": [[1] * 32] * 6, "previous": {"brightness": 9, "x": 1},
                          "source": 3})
    assert fit.previous == {"brightness": 1.0} and fit.source == ""


def test_apply_rejects_a_bad_correction(tmp_path):
    organ, voice = _organ(tmp_path)
    with pytest.raises(ValueError):
        organ.apply_voice_fit(voice.voice_id, C[:5], MEASURED, "A")
    assert voice.fit is None and voice.synth == BEFORE


def test_sound_message_carries_the_correction(tmp_path):
    organ, voice = _organ(tmp_path)
    assert _voice_message(VoiceAdded, voice).correction == ()
    organ.apply_voice_fit(voice.voice_id, C, MEASURED, "A")
    assert _voice_message(VoiceAdded, voice).correction == C
