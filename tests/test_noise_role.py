"""The noise role of a voice: model, profile, menu, import and engine messages."""
from dataclasses import replace

import pytest

from organizer.models.sample_ref import SampleVoiceRef
from organizer.services.instrument_builder import build_instrument_plan
from organizer.services.organ_service import OrganService
from organizer.services.sound_service import _voice_message
from sound.protocol import VoiceAdded
from tests.test_import_preview_dialog import _env, make  # noqa: F401 - QApplication
from tests.test_import_rules import row, summary
from tests.test_instrument_builder import kb, report
from tests.test_sampler_ui import win  # noqa: F401 - fixture


def _voice(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    keyboard = service.add_keyboard("Great", "Manual", "great")
    return service, service.add_voice(keyboard.object_id, "Blower")


def test_the_role_is_kept_in_the_profile(tmp_path):
    service, voice = _voice(tmp_path)
    assert voice.noise_role is None
    assert "noise_role" not in service.state.to_dict()["voices"][0]
    service.set_voice_noise_role(voice.voice_id, "blower")
    profile_id = service.create_profile("P")
    service.save_profile()
    service.load_profile(profile_id)
    assert service.state.voices[voice.voice_id].noise_role == "blower"
    assert service.profile_store.VERSION == 13


def test_an_unknown_role_is_refused_and_loads_as_none(tmp_path):
    service, voice = _voice(tmp_path)
    with pytest.raises(ValueError):
        service.set_voice_noise_role(voice.voice_id, "bang")
    data = service.state.to_dict()
    data["voices"][0]["noise_role"] = "bang"
    assert type(service.state).from_dict(data).voices[voice.voice_id].noise_role is None


def test_the_engine_is_told_the_role(tmp_path):
    service, voice = _voice(tmp_path)
    assert _voice_message(VoiceAdded, voice).noise_role is None
    service.set_voice_noise_role(voice.voice_id, "key")
    assert _voice_message(VoiceAdded, voice).noise_role == "key"


def test_an_imported_noise_voice_gets_its_role():
    rows = [row(1, "Principal", keyboard_id=1),
            replace(row(2, "Blower", keyboard_id=1, noise=True), noise_role="blower")]
    s = summary(rows, keyboards=(kb(1, "Great"),))
    plan = build_instrument_plan(s, report(rows, s.tuning))
    assert [v.noise_role for v in plan.keyboards[0].voices] == [None, "blower"]


def test_the_preview_can_leave_out_noises_and_tremulant_recordings(tmp_path):
    rows = [row(1, "Principal"), replace(row(2, "Blower", noise=True), noise_role="blower")]
    dialog, session = make(tmp_path, summ=summary(rows))
    noises, tremmed = dialog.noises_check, dialog.tremmed_check
    assert noises.objectName() == "import-noises" and noises.isChecked()
    assert tremmed.objectName() == "import-tremmed" and tremmed.isChecked()
    assert dialog.result_choices()[0].selected_stop_ids == {1, 2}
    assert dialog.result_choices()[0].tremmed
    noises.setChecked(False)
    assert dialog.result_choices()[0].selected_stop_ids == {1}
    assert session.recomputed[-1] == frozenset({1})
    tremmed.setChecked(False)
    assert session.tremmed is False
    assert not dialog.result_choices()[0].tremmed
    noises.setChecked(True)
    assert dialog.result_choices()[0].selected_stop_ids == {1, 2}
    dialog.deleteLater()


def test_without_noise_voices_the_box_is_disabled(tmp_path):
    dialog, _ = make(tmp_path, summ=summary([row(1, "Principal")]))
    assert not dialog.noises_check.isEnabled()
    dialog.deleteLater()


def test_the_voice_menu_sets_the_role(win):  # noqa: F811
    voice = win._voice
    assert win._voice_menu_actions(voice) == ["Assign MIDI...", "Synthesized",
                                             "Sample voice...", "Noise role"]
    win._set_noise_role(voice, "stop")
    assert win.organ_service.state.voices[voice.voice_id].noise_role == "stop"


def test_choosing_another_library_voice_takes_its_role(win):  # noqa: F811
    voice = win._voice
    win._apply_sample_choice(voice, SampleVoiceRef("a", "i/a.voice"), "key")
    assert voice.noise_role == "key"
    win.organ_service.set_voice_noise_role(voice.voice_id, "stop")
    win._apply_sample_choice(voice, SampleVoiceRef("a", "i/a.voice", 2.0), "key")
    assert voice.noise_role == "stop"  # the same voice: the hand choice stays
    win._apply_sample_choice(voice, SampleVoiceRef("b", "i/b.voice"), None)
    assert voice.noise_role is None
