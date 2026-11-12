import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from organizer.models import VoiceType
from organizer.services.midi_components.engine_adapter import EngineAdapter, voice_key
from organizer.services.organ_service import OrganService
from tests.fakes import FakeEngine


def _qt_app():
    from tests.fakes import qt_app

    return qt_app()


def _setup(tmp_path, voice_type=VoiceType.REED, enabled=True, adapter=True):
    _qt_app()
    organ = OrganService(tmp_path / "organizer.json")
    kb = organ.add_keyboard("Great", "Manual", "great-device")
    voice = organ.add_voice(kb.object_id, "Trompete", voice_type, "8")
    voice.enabled = enabled
    engine = FakeEngine()
    if adapter:
        engine.adapter = EngineAdapter(engine, organ)
    return organ, kb, voice, engine


def test_engaging_reed_canceler_sends_host_off_only(tmp_path):
    organ, kb, voice, engine = _setup(tmp_path)
    assert organ.set_canceler("reed", kb.object_id, True) is True
    assert engine.unconfirmed == [(voice_key(voice.voice_id), 0, {"host"})]
    assert engine.requests == []
    assert voice.enabled is True
    assert voice.cancelled is True
    assert organ.canceler_state("reed", kb.object_id) is True


def test_releasing_canceler_sends_host_on_when_still_enabled(tmp_path):
    organ, kb, voice, engine = _setup(tmp_path)
    organ.set_canceler("reed", kb.object_id, True)
    organ.set_canceler("reed", kb.object_id, False)
    assert engine.unconfirmed[-1] == (voice_key(voice.voice_id), 1, {"host"})
    assert voice.cancelled is False


def test_general_canceler_wins_over_keyboard(tmp_path):
    organ, kb, voice, engine = _setup(tmp_path)
    organ.set_canceler("reed", "general", True)
    organ.set_canceler("reed", kb.object_id, True)
    sent = len(engine.unconfirmed)
    organ.set_canceler("reed", kb.object_id, False)
    assert len(engine.unconfirmed) == sent
    assert voice.cancelled is True


def test_flute_never_cancelled(tmp_path):
    organ, kb, voice, engine = _setup(tmp_path, VoiceType.FLUTE)
    organ.set_canceler("reed", kb.object_id, True)
    organ.set_canceler("mixture", kb.object_id, True)
    assert engine.unconfirmed == []
    assert voice.cancelled is False


def test_hand_toggle_while_cancelled_is_model_only(tmp_path):
    organ, kb, voice, engine = _setup(tmp_path, enabled=False)
    organ.set_canceler("reed", kb.object_id, True)
    assert engine.unconfirmed == []
    assert organ.set_voice_enabled(voice.voice_id, True) is True
    assert voice.enabled is True
    assert engine.requests == [] and engine.unconfirmed == []
    organ.set_canceler("reed", kb.object_id, False)
    assert engine.unconfirmed == [(voice_key(voice.voice_id), 1, {"host"})]


def test_type_change_into_reed_under_canceler_sends_off_and_back_sends_on(tmp_path):
    organ, kb, voice, engine = _setup(tmp_path, VoiceType.FLUTE)
    organ.set_canceler("reed", kb.object_id, True)
    organ.update_voice(voice.voice_id, voice_type=VoiceType.REED)
    assert engine.unconfirmed == [(voice_key(voice.voice_id), 0, {"host"})]
    organ.update_voice(voice.voice_id, voice_type=VoiceType.FLUTE)
    assert engine.unconfirmed[-1] == (voice_key(voice.voice_id), 1, {"host"})


def test_assign_to_cancelled_keyboard_sends_off_and_remove_sends_on(tmp_path):
    organ, kb, voice, engine = _setup(tmp_path)
    other = organ.add_keyboard("Swell", "Manual", "swell-device")
    organ.set_canceler("reed", other.object_id, True)
    assert engine.unconfirmed == []
    organ.assign_voice(other.object_id, voice.voice_id)
    assert engine.unconfirmed == [(voice_key(voice.voice_id), 0, {"host"})]
    organ.remove_voice(other.object_id, voice.voice_id)
    assert engine.unconfirmed[-1] == (voice_key(voice.voice_id), 1, {"host"})


def test_recall_and_crescendo_do_not_send_cancelled_voice(tmp_path):
    organ, kb, voice, engine = _setup(tmp_path, enabled=False)
    key = voice_key(voice.voice_id)
    organ.set_canceler("reed", kb.object_id, True)

    organ.set_combination_states({voice.voice_id: True}, {})
    assert voice.enabled is True
    assert engine.requests == [] and engine.unconfirmed == []

    voice.enabled = False
    organ.add_crescendo_stage()
    stage = organ.add_crescendo_stage()
    organ.set_crescendo_route(stage.stage_id, "voice", voice.voice_id, True)
    crescendo = organ.add_controller("Crescendo", "Crescendo", "pedal", cc=11)
    organ.set_value("Crescendo", crescendo.object_id, 127)
    assert voice.crescendo_enabled is True
    assert all(item[0] != key for item in engine.requests)
    assert engine.unconfirmed == []

    organ.set_canceler("reed", kb.object_id, False)
    assert engine.unconfirmed == [(key, 1, {"host"})]


def test_canceler_state_persists_and_refreshes_on_load(tmp_path):
    organ, kb, voice, _engine = _setup(tmp_path)
    organ.set_canceler("reed", kb.object_id, True)
    reloaded = OrganService(tmp_path / "organizer.json")
    assert reloaded.canceler_state("reed", kb.object_id) is True
    assert reloaded.state.voices[voice.voice_id].cancelled is True


def test_remove_keyboard_releases_its_cancelled_voice_state(tmp_path):
    organ, kb, voice, _engine = _setup(tmp_path)
    organ.set_canceler("reed", kb.object_id, True)
    organ.remove_keyboard(kb.object_id)
    assert voice.voice_id not in organ.state.voices


def test_without_requester_cancelers_are_model_only(tmp_path):
    organ, kb, voice, _engine = _setup(tmp_path, adapter=False)
    assert organ.set_canceler("mixture", "general", True) is True
    assert organ.canceler_state("mixture", "general") is True
    assert organ.set_canceler("reed", kb.object_id, True) is True
    assert voice.cancelled is True


def test_unknown_kind_or_keyboard_rejected(tmp_path):
    import pytest

    organ, kb, _voice, _engine = _setup(tmp_path)
    with pytest.raises(ValueError):
        organ.canceler_state("flute", kb.object_id)
    with pytest.raises(ValueError):
        organ.set_canceler("reed", "nope", True)


# --- MIDI controls ---------------------------------------------------------

from midi.messages import ControlKey  # noqa: E402
from organizer.models import MidiControlAssignment, midi_control_id  # noqa: E402


def _cid(kind, scope):
    return midi_control_id("canceler", kind, scope)


def test_canceler_ids_listed_assignable_and_pruned_with_keyboard(tmp_path):
    organ, kb, _voice, _engine = _setup(tmp_path)
    ids = organ.midi_control_ids()
    for kind in ("reed", "mixture"):
        assert _cid(kind, kb.object_id) in ids
        assert _cid(kind, "general") in ids
    organ.set_midi_assignment(
        _cid("reed", kb.object_id), MidiControlAssignment(3, 10, ["pad"])
    )
    organ.add_keyboard("Swell", "Manual", "swell-device")
    organ.remove_keyboard(kb.object_id)
    assert _cid("reed", kb.object_id) not in organ.state.midi_assignments
    assert _cid("reed", kb.object_id) not in organ.midi_control_ids()


def test_canceler_route_never_includes_host(tmp_path):
    organ, kb, _voice, engine = _setup(tmp_path)
    organ.set_midi_assignment(
        _cid("reed", kb.object_id),
        MidiControlAssignment(3, 10, ["pad"], host_confirms=True),
    )
    engine.adapter.refresh()
    assert engine.resolver(ControlKey("note", 3, 10)) == {"pad"}


def test_assigned_canceler_is_requested_then_applied_on_confirmation(tmp_path):
    organ, kb, voice, engine = _setup(tmp_path)
    organ.set_midi_assignment(
        _cid("reed", kb.object_id), MidiControlAssignment(3, 10, ["pad"])
    )
    key = ControlKey("note", 3, 10)
    assert organ.set_canceler("reed", kb.object_id, True) is False
    assert engine.requests == [(key, 1, 0)]
    assert organ.canceler_state("reed", kb.object_id) is False

    engine.on_apply(key, 1)

    assert organ.canceler_state("reed", kb.object_id) is True
    assert voice.cancelled is True
    assert engine.unconfirmed == [(voice_key(voice.voice_id), 0, {"host"})]


def test_device_press_on_cancelled_voice_edits_hand_register_only(tmp_path):
    organ, kb, voice, engine = _setup(tmp_path, enabled=False)
    organ.set_canceler("reed", kb.object_id, True)
    key = voice_key(voice.voice_id)
    assert engine.press_interceptor(key, 1, "pad") is True
    _qt_app()
    from PySide6.QtCore import QCoreApplication

    QCoreApplication.processEvents()
    assert voice.enabled is True
    assert (key, 1, {"pad"}) in engine.unconfirmed
    assert all(item[2] != {"host"} for item in engine.unconfirmed)
    assert engine.requests == []


def test_external_host_on_for_cancelled_voice_is_silenced_again(tmp_path):
    organ, kb, voice, engine = _setup(tmp_path, enabled=False)
    organ.set_canceler("reed", kb.object_id, True)
    key = voice_key(voice.voice_id)
    engine.on_external(key, 1)
    assert voice.enabled is True
    assert (key, 0, {"host"}) in engine.unconfirmed


def test_set_midi_control_state_without_route_engages_model_only(tmp_path):
    organ, kb, voice, engine = _setup(tmp_path)
    assert organ.set_midi_control_state(_cid("reed", kb.object_id), True) is True
    assert organ.canceler_state("reed", kb.object_id) is True
    assert voice.cancelled is True
    assert organ.midi_control_states()[_cid("reed", kb.object_id)] is True


def test_saved_combination_keeps_cancelled_voice_on(tmp_path):
    organ, kb, voice, _engine = _setup(tmp_path)  # reed hand-drawn
    organ.set_canceler("reed", kb.object_id, True)
    organ.save_combination(1)
    assert organ.state.combination_presets[1].voice_states[voice.voice_id] is True


# -- Anches / Fonds group switches ---------------------------------------------

import pytest

from organizer.models.organ_objects import OrganState

_SPEC = [  # (name, type, anches)
    ("A", VoiceType.PRINCIPAL, False),
    ("B", VoiceType.PRINCIPAL, False),
    ("C", VoiceType.PRINCIPAL, False),
    ("D", VoiceType.REED, False),
    ("E", VoiceType.MIXTURE, False),
    ("F", VoiceType.PRINCIPAL, True),
    ("G", VoiceType.REED, True),
    ("H", VoiceType.MIXTURE, True),
]


def _spec_organ(tmp_path):
    _qt_app()
    organ = OrganService(tmp_path / "organizer.json")
    kb = organ.add_keyboard("Great", "Manual", "great-device")
    for name, vtype, anches in _SPEC:
        voice = organ.add_voice(kb.object_id, name, vtype, "8", anches=anches)
        voice.enabled = True
    organ.state.refresh_cancellations()
    return organ, kb


def _sounding(organ):
    return "".join(v.name for v in organ.state.voices.values() if v.is_enabled)


@pytest.mark.parametrize(
    "ops,expected",
    [
        ([], "ABCDEFGH"),
        ([("group", "anches", False)], "ABCDE"),
        ([("cancel", "mixture", True)], "ABCDFG"),
        ([("cancel", "reed", True)], "ABCEFH"),
        ([("cancel", "reed", True), ("cancel", "mixture", True)], "ABCF"),
        (
            [
                ("cancel", "reed", True),
                ("cancel", "mixture", True),
                ("group", "anches", False),
            ],
            "ABC",
        ),
        ([("group", "fonds", False)], "FGH"),
        ([("group", "fonds", False), ("cancel", "reed", True)], "FH"),
    ],
)
@pytest.mark.parametrize("scope_kind", ["general", "keyboard"])
def test_group_truth_table(tmp_path, ops, expected, scope_kind):
    organ, kb = _spec_organ(tmp_path)
    scope = "general" if scope_kind == "general" else kb.object_id
    for kind, name, value in ops:
        if kind == "group":
            organ.set_group(name, scope, value)
        else:
            organ.set_canceler(name, scope, value)
    assert _sounding(organ) == expected


def test_voice_on_two_keyboards_cancelled_if_either_group_off(tmp_path):
    organ, kb, voice, _ = _setup(tmp_path, VoiceType.PRINCIPAL)
    kb2 = organ.add_keyboard("Swell", "Manual", "swell-device")
    organ.assign_voice(kb2.object_id, voice.voice_id)
    assert voice.is_enabled
    organ.set_group("fonds", kb2.object_id, False)
    assert voice.cancelled
    organ.set_group("fonds", kb2.object_id, True)
    assert not voice.cancelled


def test_group_switch_sends_host_only_unconfirmed(tmp_path):
    organ, kb, voice, engine = _setup(tmp_path, VoiceType.PRINCIPAL)
    assert organ.set_group("fonds", kb.object_id, False) is True
    assert engine.unconfirmed == [(voice_key(voice.voice_id), 0, {"host"})]
    assert engine.requests == []
    assert organ.group_state("fonds", kb.object_id) is False
    assert organ.set_group("fonds", kb.object_id, False) is False


def test_group_validation(tmp_path):
    organ, kb, _, _ = _setup(tmp_path)
    with pytest.raises(ValueError):
        organ.set_group("reed", kb.object_id, True)
    with pytest.raises(ValueError):
        organ.set_group("fonds", "nope", True)


def test_update_voice_anches_moves_group(tmp_path):
    organ, kb, voice, _ = _setup(tmp_path, VoiceType.PRINCIPAL)
    organ.set_group("anches", "general", False)
    assert voice.is_enabled
    organ.update_voice(voice.voice_id, anches=True)
    assert voice.cancelled


def test_anches_round_trip_and_switches_not_persisted(tmp_path):
    organ, kb = _spec_organ(tmp_path)
    organ.set_group("anches", kb.object_id, False)
    organ.set_group("fonds", "general", False)
    data = organ.state.to_dict()
    text = str(data)
    assert "anches_on" not in text and "fonds_on" not in text
    loaded = OrganState.from_dict(data)
    assert [v.anches for v in loaded.voices.values()] == [a for *_, a in _SPEC]
    assert loaded.general_anches_on and loaded.general_fonds_on
    assert all(k.anches_on and k.fonds_on for k in loaded.keyboards)


def test_old_dict_loads_with_anches_false(tmp_path):
    organ, kb = _spec_organ(tmp_path)
    data = organ.state.to_dict()
    for voice in data["voices"]:
        voice.pop("anches", None)
    loaded = OrganState.from_dict(data)
    assert not any(v.anches for v in loaded.voices.values())


def _reed_organ_with_two_crescendo_configs(tmp_path, scope):
    organ, kb, voice, _ = _setup(tmp_path)  # anches reed, hand-drawn
    organ.update_voice(voice.voice_id, anches=True)
    organ.create_profile("P")
    first = organ.active_crescendo_id
    second = organ.create_crescendo_config("Second")
    organ.set_group("anches", kb.object_id if scope == "keyboard" else "general", False)
    assert not voice.is_enabled
    return organ, kb, voice, first, second


def _assert_anches_still_off(organ, kb, voice_id, scope):
    keyboard = next(k for k in organ.state.keyboards if k.object_id == kb.object_id)
    if scope == "keyboard":
        assert keyboard.anches_on is False
    else:
        assert organ.state.general_anches_on is False
    assert organ.group_state("anches", kb.object_id if scope == "keyboard" else "general") is False
    voice = organ.state.voices[voice_id]
    assert voice.drawn and voice.cancelled and not voice.is_enabled


@pytest.mark.parametrize("scope", ["keyboard", "general"])
def test_load_crescendo_config_keeps_group_switches(tmp_path, scope):
    organ, kb, voice, first, _second = _reed_organ_with_two_crescendo_configs(
        tmp_path, scope
    )
    organ.load_crescendo_config(first)
    _assert_anches_still_off(organ, kb, voice.voice_id, scope)


@pytest.mark.parametrize("scope", ["keyboard", "general"])
def test_delete_active_crescendo_config_keeps_group_switches(tmp_path, scope):
    organ, kb, voice, _first, second = _reed_organ_with_two_crescendo_configs(
        tmp_path, scope
    )
    assert organ.active_crescendo_id == second
    organ.delete_crescendo_config(second)
    _assert_anches_still_off(organ, kb, voice.voice_id, scope)


def test_crescendo_config_switch_keeps_active_general_applied(tmp_path):
    organ, kb, voice, _ = _setup(tmp_path, VoiceType.PRINCIPAL, enabled=False)
    organ.create_profile("P")
    first = organ.active_crescendo_id
    second = organ.create_crescendo_config("Second")
    general = organ.create_general("Tutti")
    organ.set_general_voice_state(general.general_id, voice.voice_id, True)
    organ.set_general_tremolo_state(general.general_id, kb.object_id, True)
    organ.set_general_active(general.general_id, True)
    for action in (lambda: organ.load_crescendo_config(first),
                   lambda: organ.delete_crescendo_config(second)):
        action()
        assert organ.state.voices[voice.voice_id].is_enabled
        assert organ.state.tremolos[kb.object_id].general_enabled is True
        unison = next(c for c in organ.state.couplers if c.source_id == c.destination_id)
        assert unison.general_enabled is True


def test_load_profile_resets_switches(tmp_path):
    organ, kb = _spec_organ(tmp_path)
    pid = organ.create_profile("P")
    organ.set_group("anches", "general", False)
    organ.set_group("fonds", kb.object_id, False)
    organ.load_profile(pid)
    assert organ.group_state("anches", "general")
    assert organ.state.general_anches_on and organ.state.general_fonds_on
    assert all(k.anches_on and k.fonds_on for k in organ.state.keyboards)
