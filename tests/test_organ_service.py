from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from organizer.models import OrganState, Voice, midi_control_id
from organizer.ui.main_window import MainWindow
from organizer.services.organ_service import OrganService


def test_keyboard_add_remove_generates_and_preserves_only_relevant_couplers(
    tmp_path,
):
    service = OrganService(tmp_path / "organizer.json")
    manual = service.add_keyboard("Great", "Manual", "great-device")
    self_super = next(
        item
        for item in service.state.couplers
        if item.source_id == manual.object_id
        and item.destination_id == manual.object_id
        and item.octave_shift == 12
    )
    service.set_coupler(
        manual.object_id, manual.object_id, 12, True
    )
    pedal = service.add_keyboard("Pedal", "Pedal", "pedal-device")
    service.add_keyboard("Swell", "Manual", "swell-device")

    assert len(service.state.couplers) == 27 + 18  # plus bass and melody
    assert next(
        item for item in service.state.couplers if item.key == self_super.key
    ).enabled
    service.remove_keyboard(pedal.object_id)

    assert len(service.state.keyboards) == 2
    assert len(service.state.couplers) == 12 + 8
    assert all(
        item.source_id != pedal.object_id
        and item.destination_id != pedal.object_id
        for item in service.state.couplers
    )
    assert next(
        item for item in service.state.couplers if item.key == self_super.key
    ).enabled


def test_coupler_midi_notes_are_stable_and_fit_six_keyboard_limit(tmp_path):
    path = tmp_path / "organizer.json"
    service = OrganService(path)
    keyboards = [
        service.add_keyboard(f"Keyboard {index}", "Manual", f"device-{index}")
        for index in range(6)
    ]

    def coupler_note(source_index, destination_index, shift):
        return next(
            item.midi_note
            for item in service.state.couplers
            if item.source_id == keyboards[source_index].object_id
            and item.destination_id == keyboards[destination_index].object_id
            and item.octave_shift == shift
        )

    assert [
        coupler_note(0, 0, shift) for shift in (0, 12, -12)
    ] == [0, 1, 2]
    assert [
        coupler_note(1, 0, shift) for shift in (0, 12, -12)
    ] == [3, 4, 5]
    assert [
        coupler_note(0, 1, shift) for shift in (0, 12, -12)
    ] == [21, 22, 23]
    assert len(service.state.couplers) == 108 + 72  # plus bass and melody
    assert len({(item.midi_channel, item.midi_note)
                for item in service.state.couplers}) == 180
    assert max(item.midi_note for item in service.state.couplers) <= 127

    stable_id = coupler_note(2, 4, -12)
    removed_slot = keyboards[1].coupler_slot
    service.remove_keyboard(keyboards[1].object_id)
    replacement = service.add_keyboard("Replacement", "Manual", "replacement")

    assert replacement.coupler_slot == removed_slot
    assert next(
        item.midi_note
        for item in service.state.couplers
        if item.source_id == keyboards[2].object_id
        and item.destination_id == keyboards[4].object_id
        and item.octave_shift == -12
    ) == stable_id
    with pytest.raises(ValueError, match="at most 6 keyboards"):
        service.add_keyboard("Seventh", "Manual", "seventh")

    restored = OrganService(path)
    restored_coupler = next(
        item
        for item in restored.state.couplers
        if item.source_id == keyboards[2].object_id
        and item.destination_id == keyboards[4].object_id
        and item.octave_shift == -12
    )
    assert restored_coupler.midi_note == stable_id
    assert next(
        item.coupler_slot
        for item in restored.state.keyboards
        if item.object_id == replacement.object_id
    ) == removed_slot


def test_keyboard_coupler_slots_migrate_from_existing_configuration():
    state = OrganState.from_dict(
        {
            "keyboards": [
                {
                    "id": "a",
                    "name": "A",
                    "type": "Manual",
                    "device_id": "a-device",
                    "channel": 1,
                },
                {
                    "id": "b",
                    "name": "B",
                    "type": "Manual",
                    "device_id": "b-device",
                    "channel": 2,
                },
            ]
        }
    )

    assert [item.coupler_slot for item in state.keyboards] == [0, 1]


def test_singleton_controllers_and_general_swell_state_persist(tmp_path):
    path = tmp_path / "organizer.json"
    service = OrganService(path)
    service.add_controller("Crescendo", "Crescendo", "device-a", 11)
    swell = service.add_controller("Swell", "Swell 1", "device-b", 7)
    general = service.add_general_swell("General", "device-c")
    service.assign_general_swell(general.object_id, swell.object_id, True)
    service.set_value("General Swell", general.object_id, 80)

    service.flush()
    restored = OrganService(path)

    assert restored.state.crescendo is not None
    assert restored.state.swells[0].value == 80
    assert restored.state.general_swells[0].swell_ids == [swell.object_id]
    assert restored.state.general_swells[0].value == 80


def test_cc_controllers_can_share_combination_endpoint_but_not_keyboards(
    tmp_path,
):
    service = OrganService(tmp_path / "organizer.json")
    service.add_controller("Combinations", "Combinations", "device")
    service.add_controller("Crescendo", "Crescendo", "device")
    service.add_controller("Swell", "Swell", "device")
    service.add_general_swell("General Swell", "device")

    with pytest.raises(ValueError, match="cannot share a MIDI endpoint"):
        service.add_keyboard("Great", "Manual", "device")


def test_only_one_pedal_keyboard_can_be_added(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    service.add_keyboard("Pedal", "Pedal", "pedal")

    try:
        service.add_keyboard("Second Pedal", "Pedal", "other")
    except ValueError as exc:
        assert "Only one Pedal" in str(exc)
    else:
        raise AssertionError("Expected the second Pedal keyboard to be rejected")


def test_general_swell_stays_in_sync_with_assigned_swells(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    swell = service.add_controller("Swell", "Swell 1", "device-b", 7)
    general = service.add_general_swell("General", "device-c")
    service.assign_general_swell(general.object_id, swell.object_id, True)

    service.set_value("Swell", swell.object_id, 80)
    assert general.value == 80

    service.set_value("General Swell", general.object_id, 42)
    assert swell.value == 42

    changed = service.update_from_midi("device-b", [0xB0, 7, 99])
    assert {item.object_id for item in changed} == {swell.object_id, general.object_id}
    assert swell.value == 99
    assert general.value == 99


def test_inverted_controllers_read_midi_and_persist_output_options(tmp_path):
    path = tmp_path / "organizer.json"
    service = OrganService(path)
    crescendo = service.add_controller("Crescendo", "Crescendo", "device-a", 11)
    service.update_controller(
        "Crescendo", crescendo.object_id, active=False, inverted=True
    )

    changed = service.update_from_midi("device-a", [0xB0, 11, 0])

    assert changed == [crescendo]
    assert crescendo.value == 127
    assert not crescendo.active
    assert crescendo.inverted
    service.flush()
    restored = OrganService(path).state.crescendo
    assert restored is not None
    assert not restored.active
    assert restored.inverted
    assert restored.value == 127


def test_combinations_ignore_legacy_midi_note_fields(tmp_path):
    path = tmp_path / "organizer.json"
    service = OrganService(path)
    combination = service.add_controller("Combinations", "Combinations", "device-a")

    restored = OrganService(path).state.combinations
    assert restored is not None
    assert "note" not in service.state.to_dict()["combinations"]
    assert "cc" not in service.state.to_dict()["combinations"]
    legacy = OrganState.from_dict(
        {
            "combinations": {
                "id": "legacy",
                "name": "Legacy",
                "device_id": "device-a",
                "note": 65,
                "cc": 65,
                "value": 0,
            }
        }
    )
    assert legacy.combinations is not None
    assert legacy.combinations.cc == 11
    assert service.update_from_midi("device-a", [0xB0, 64, 127]) == []
    assert service.update_from_midi("device-a", [0x90, 64, 100]) == []
    assert service.update_from_midi("device-a", [0x80, 64, 0]) == []
    assert combination is service.state.combinations


def test_inactive_controller_does_not_send_and_inverted_output_is_reversed(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    crescendo = service.add_controller("Crescendo", "Crescendo", "device-a", 11)
    crescendo.inverted = True
    sent = []
    window = SimpleNamespace(
        organ_service=service,
        midi_service=SimpleNamespace(send_cc=lambda *message: sent.append(message)),
        _sync_controller_values=lambda _controllers: None,
        _crescendo_state_snapshot=lambda: ({}, {}),
        _sync_crescendo_outputs=lambda _before: None,
    )

    MainWindow._set_controller_value(window, "Crescendo", crescendo, 127)
    assert sent == [("device-a", 11, 0)]

    crescendo.active = False
    MainWindow._set_controller_value(window, "Crescendo", crescendo, 40)
    assert crescendo.value == 40
    assert sent == [("device-a", 11, 0)]


def test_voice_ids_are_global_stable_reusable_and_assignable(tmp_path):
    path = tmp_path / "organizer.json"
    service = OrganService(path)
    first_section = service.add_keyboard("Great", "Manual", "great")
    second_section = service.add_keyboard("Pedal", "Pedal", "pedal")

    first = service.add_voice(first_section.object_id, "Principal")
    second = service.add_voice(second_section.object_id, "Flute")
    assert (first.voice_id, second.voice_id) == (0, 1)
    with ThreadPoolExecutor(max_workers=4) as executor:
        additional = list(
            executor.map(
                lambda index: service.add_voice(
                    first_section.object_id, f"Extra {index}"
                ),
                range(8),
            )
        )
    assert {voice.voice_id for voice in additional} == set(range(2, 10))

    service.assign_voice(second_section.object_id, first.voice_id)
    service.remove_voice(first_section.object_id, first.voice_id)
    assert service.state.voices[first.voice_id] is first
    assert service.voices_for_keyboard(second_section.object_id) == [second, first]

    service.remove_voice(second_section.object_id, second.voice_id)
    restored = OrganService(path)
    assert restored.state.voices[first.voice_id].name == "Principal"
    replacement = restored.add_voice(first_section.object_id, "Oboe")
    assert replacement.voice_id == second.voice_id


def test_legacy_voice_records_migrate_to_global_ids_and_retain_raw_bytes():
    state = OrganState.from_dict(
        {
            "keyboards": [
                {
                    "id": "manual",
                    "name": "Great",
                    "type": "Manual",
                    "device_id": "great",
                    "channel": 1,
                    "voices": [
                        {
                            "id": "legacy-id",
                            "name": "Principal",
                            "enabled": True,
                            "midi_message": [0x92, 60, 100],
                        }
                    ],
                }
            ]
        }
    )

    voice = state.voices[0]
    assert state.keyboards[0].voice_ids == [0]
    assert voice.name == "Principal"
    assert voice.enabled
    assert voice.legacy_midi_message == [0x92, 60, 100]
    assert (voice.midi_channel, voice.midi_note) == (14, 0)
    restored = OrganState.from_dict(state.to_dict())
    assert restored.keyboards[0].voice_ids == [0]
    assert restored.voices[0].legacy_midi_message == [0x92, 60, 100]


def test_voice_limit_and_reserved_logical_channels_are_enforced(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    keyboard = service.add_keyboard("Great", "Manual", "great")
    service.state.voices = {
        voice_id: Voice(voice_id, f"Voice {voice_id}")
        for voice_id in range(256)
    }

    try:
        service.add_voice(keyboard.object_id, "Overflow")
    except ValueError as exc:
        assert "All 256" in str(exc)
    else:
        raise AssertionError("Expected the global voice limit to be enforced")

    for channel in (12, 13, 14, 15):
        with pytest.raises(ValueError, match="reserved"):
            service.add_keyboard(
                "Reserved", "Manual", f"reserved-{channel}", channel=channel
            )

    channel_sixteen = service.add_keyboard(
        "Auxiliary", "Manual", "auxiliary", channel=16
    )
    assert channel_sixteen.channel == 16


def test_crescendo_stages_persist_routing_and_initialize_without_changes(tmp_path):
    path = tmp_path / "organizer.json"
    service = OrganService(path)
    manual = service.add_keyboard("Great", "Manual", "great")
    voice = service.add_voice(manual.object_id, "Principal")
    stage = service.add_crescendo_stage()

    assert stage.voice_actions == {voice.voice_id: False}
    assert all(value is False for value in stage.coupler_actions.values())
    service.set_crescendo_route(stage.stage_id, "voice", voice.voice_id, True)
    service.set_crescendo_route(
        stage.stage_id,
        "coupler",
        next(iter(stage.coupler_actions)),
        False,
    )
    next_stage = service.add_crescendo_stage()
    assert next_stage.voice_actions == {voice.voice_id: True}
    assert all(value is False for value in next_stage.coupler_actions.values())
    assert stage.voice_actions[voice.voice_id] is True
    assert next(iter(stage.coupler_actions.values())) is False

    restored = OrganService(path)
    restored_stage = restored.state.crescendo_stages[0]
    assert restored_stage.stage_id == stage.stage_id
    assert restored_stage.voice_actions[voice.voice_id] is True
    assert restored_stage.coupler_actions[next(iter(stage.coupler_actions))] is False


def test_crescendo_routes_synchronize_by_stable_ids_and_remove_orphans(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    first = service.add_keyboard("Great", "Manual", "great")
    second = service.add_keyboard("Pedal", "Pedal", "pedal")
    voice = service.add_voice(first.object_id, "Principal")
    stage = service.add_crescendo_stage()
    retained_coupler_key = next(
        item.key
        for item in service.state.couplers
        if item.source_id == first.object_id
        and item.destination_id == second.object_id
    )
    service.set_crescendo_route(stage.stage_id, "voice", voice.voice_id, True)
    service.set_crescendo_route(
        stage.stage_id, "coupler", retained_coupler_key, False
    )

    service.add_keyboard("Swell", "Manual", "swell")
    stage = service.state.crescendo_stages[0]
    assert stage.voice_actions[voice.voice_id] is True
    assert stage.coupler_actions[retained_coupler_key] is False
    assert all(
        value is False
        for key, value in stage.coupler_actions.items()
        if key not in {retained_coupler_key}
    )
    new_voice = service.add_voice(first.object_id, "New voice")
    stage = service.state.crescendo_stages[0]
    assert stage.voice_actions[new_voice.voice_id] is False

    service.remove_keyboard(second.object_id)
    stage = service.state.crescendo_stages[0]
    assert stage.voice_actions[voice.voice_id] is True
    assert retained_coupler_key not in stage.coupler_actions
    service.remove_voice(first.object_id, new_voice.voice_id)
    stage = service.state.crescendo_stages[0]
    assert new_voice.voice_id not in stage.voice_actions
    assert OrganService(service.config_path).state.crescendo_stages[0] == stage


def test_crescendo_stage_limit_and_removal(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    stages = [service.add_crescendo_stage() for _ in range(128)]

    assert [stage.stage_id for stage in stages] == [
        stage.stage_id for stage in service.state.crescendo_stages
    ]
    try:
        service.add_crescendo_stage()
    except ValueError as exc:
        assert "maximum of 128" in str(exc)
    else:
        raise AssertionError("Expected the Crescendo stage limit to be enforced")

    service.remove_crescendo_stage(stages[0].stage_id)
    next_stage = service.add_crescendo_stage()
    assert next_stage.stage_id != stages[-1].stage_id
    assert len(service.state.crescendo_stages) == 128


def test_crescendo_value_applies_crossed_actions_and_persists(tmp_path):
    path = tmp_path / "organizer.json"
    service = OrganService(path)
    manual = service.add_keyboard("Great", "Manual", "great")
    pedal = service.add_keyboard("Pedal", "Pedal", "pedal")
    voice = service.add_voice(manual.object_id, "Principal")
    crescendo = service.add_controller("Crescendo", "Crescendo", "control")
    stages = [service.add_crescendo_stage() for _ in range(3)]
    coupler_key = next(
        item.key
        for item in service.state.couplers
        if item.source_id == manual.object_id
        and item.destination_id == pedal.object_id
    )
    service.set_crescendo_route(stages[1].stage_id, "voice", voice.voice_id, False)
    service.set_crescendo_route(stages[2].stage_id, "voice", voice.voice_id, True)
    service.set_crescendo_route(
        stages[1].stage_id, "coupler", coupler_key, False
    )
    service.set_crescendo_route(
        stages[2].stage_id, "coupler", coupler_key, True
    )

    # Task 10: crescendo-driven voice changes are requested through the
    # engine as derived changes (no direct send path).
    engine = _attach_fake_engine(service)
    coupler_syncs = []
    window = SimpleNamespace(
        organ_service=service,
        midi_service=SimpleNamespace(
            sync_couplers=lambda: coupler_syncs.append(True),
        ),
        _perform=lambda operation: (operation(), True)[1],
        _sync_controller_values=lambda _controllers: None,
        _crescendo_state_snapshot=lambda: MainWindow._crescendo_state_snapshot(
            window
        ),
        _sync_crescendo_outputs=lambda before: MainWindow._sync_crescendo_outputs(
            window, before
        ),
        _sync_voice_toggles=lambda _voice_id: None,
        _coupler_toggles={},
        _sync_coupler_toggles=lambda coupler: MainWindow._sync_coupler_toggles(
            window, coupler
        ),
    )

    MainWindow._midi_message_received(window, "control", [0xB0, 11, 86])  # stage 2 of 3
    assert voice.crescendo_enabled
    assert voice.is_enabled
    assert _voice_requests(engine) == [(voice.voice_id, True)]
    assert [
        item.crescendo_enabled
        for item in service.state.couplers
        if item.key == coupler_key
    ] == [True]
    assert len(coupler_syncs) == 1

    service.flush()
    crescendo_active = OrganService(path)
    assert crescendo_active.state.voices[voice.voice_id].crescendo_enabled
    assert next(
        item
        for item in crescendo_active.state.couplers
        if item.key == coupler_key
    ).crescendo_enabled

    MainWindow._midi_message_received(window, "control", [0xB0, 11, 43])  # stage 1 of 3
    assert not voice.crescendo_enabled
    assert not voice.is_enabled
    assert _voice_requests(engine) == [
        (voice.voice_id, True),
        (voice.voice_id, False),
    ]
    assert [
        item.crescendo_enabled
        for item in service.state.couplers
        if item.key == coupler_key
    ] == [False]
    assert len(coupler_syncs) == 2

    service.flush()
    restored = OrganService(path)
    assert not restored.state.voices[voice.voice_id].crescendo_enabled
    assert not next(
        item for item in restored.state.couplers if item.key == coupler_key
    ).crescendo_enabled


def test_inactive_crescendo_does_not_apply_voice_or_coupler_routes(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    manual = service.add_keyboard("Great", "Manual", "great")
    pedal = service.add_keyboard("Pedal", "Pedal", "pedal")
    voice = service.add_voice(manual.object_id, "Principal")
    crescendo = service.add_controller("Crescendo", "Crescendo", "control")
    stages = [service.add_crescendo_stage() for _ in range(2)]
    coupler = next(
        item
        for item in service.state.couplers
        if item.source_id == manual.object_id
        and item.destination_id == pedal.object_id
    )
    service.set_crescendo_route(stages[1].stage_id, "voice", voice.voice_id, True)
    service.set_crescendo_route(stages[1].stage_id, "coupler", coupler.key, True)
    service.update_controller(
        "Crescendo", crescendo.object_id, active=False
    )

    changed = service.update_from_midi("control", [0xB0, 11, 1])

    assert changed == [crescendo]
    assert crescendo.value == 1
    assert not voice.crescendo_enabled
    assert not coupler.crescendo_enabled


def test_crescendo_preserves_user_enabled_voices_and_couplers(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    manual = service.add_keyboard("Great", "Manual", "great")
    pedal = service.add_keyboard("Pedal", "Pedal", "pedal")
    voice = service.add_voice(manual.object_id, "Principal")
    service.set_voice_enabled(voice.voice_id, True)
    crescendo = service.add_controller("Crescendo", "Crescendo", "control")
    stages = [service.add_crescendo_stage() for _ in range(2)]
    coupler = next(
        item
        for item in service.state.couplers
        if item.source_id == manual.object_id
        and item.destination_id == pedal.object_id
    )
    service.set_coupler(
        coupler.source_id, coupler.destination_id, coupler.octave_shift, True
    )
    service.set_crescendo_route(stages[1].stage_id, "voice", voice.voice_id, False)
    service.set_crescendo_route(
        stages[1].stage_id, "coupler", coupler.key, False
    )
    # Task 10: crescendo-driven voice changes are requested through the
    # engine as derived changes (no direct send path).
    engine = _attach_fake_engine(service)
    coupler_syncs = []
    window = SimpleNamespace(
        organ_service=service,
        midi_service=SimpleNamespace(
            sync_couplers=lambda: coupler_syncs.append(True),
        ),
        _perform=lambda operation: (operation(), True)[1],
        _sync_controller_values=lambda _controllers: None,
        _crescendo_state_snapshot=lambda: MainWindow._crescendo_state_snapshot(
            window
        ),
        _sync_crescendo_outputs=lambda before: MainWindow._sync_crescendo_outputs(
            window, before
        ),
        _sync_voice_toggles=lambda _voice_id: None,
        _coupler_toggles={},
        _sync_coupler_toggles=lambda coupler: MainWindow._sync_coupler_toggles(
            window, coupler
        ),
    )

    MainWindow._midi_message_received(window, "control", [0xB0, 11, 1])

    assert voice.enabled
    assert not voice.crescendo_enabled
    assert voice.is_enabled
    assert coupler.enabled
    assert not coupler.crescendo_enabled
    assert coupler.is_enabled
    assert _voice_requests(engine) == []
    assert coupler_syncs == []
    restored = OrganService(service.config_path)
    assert restored.state.voices[voice.voice_id].enabled
    assert not restored.state.voices[voice.voice_id].crescendo_enabled
    restored_coupler = next(
        item for item in restored.state.couplers if item.key == coupler.key
    )
    assert restored_coupler.enabled
    assert not restored_coupler.crescendo_enabled


def _attach_fake_engine(service):
    from organizer.services.midi_components.engine_adapter import EngineAdapter
    from tests.fakes import FakeEngine

    from tests.fakes import qt_app

    qt_app()
    engine = FakeEngine()
    engine.adapter = EngineAdapter(engine, service)
    return engine


def _voice_requests(engine):
    return [
        ((key.channel - 14) * 128 + key.number, bool(value))
        for key, value, _previous in engine.requests
        if key.channel in (14, 15)
    ]


def test_duplicate_note_on_overlapping_devices_is_rejected(tmp_path):
    from organizer.models import MidiControlAssignment, midi_control_id

    service = OrganService(tmp_path / "organizer.json")
    keyboard = service.add_keyboard("Great", "Manual", "great")
    first = midi_control_id(
        "voice", service.add_voice(keyboard.object_id, "Principal").voice_id
    )
    second = midi_control_id(
        "voice", service.add_voice(keyboard.object_id, "Flute").voice_id
    )

    service.set_midi_assignment(first, MidiControlAssignment(1, 60, None))
    with pytest.raises(ValueError, match="already assigned"):
        service.set_midi_assignment(
            second, MidiControlAssignment(1, 60, ["x"])
        )
    service.set_midi_assignment(first, MidiControlAssignment(1, 60, ["x"]))
    service.set_midi_assignment(second, MidiControlAssignment(1, 60, ["y"]))
    service.set_midi_assignment(second, MidiControlAssignment(1, 60, ["y"]))
    assert second in service.state.midi_assignments


def test_removing_controls_prunes_their_assignments(tmp_path):
    from organizer.models import MidiControlAssignment, midi_control_id

    service = OrganService(tmp_path / "organizer.json")
    keyboard = service.add_keyboard("Great", "Manual", "great")
    other = service.add_keyboard("Swell", "Manual", "swell")
    voice = service.add_voice(keyboard.object_id, "Principal")
    kept = service.add_voice(other.object_id, "Flute")
    general = service.create_general("Full")
    swell = service.add_controller("Swell", "Expr", "swell", 11)
    coupler = next(
        item for item in service.state.couplers
        if item.source_id == keyboard.object_id
    )
    ids = {
        "voice": midi_control_id("voice", voice.voice_id),
        "general": midi_control_id("general", general.general_id),
        "swell": midi_control_id(
            "controller-active", "Swell", swell.object_id
        ),
        "coupler": midi_control_id("coupler", *coupler.key),
        "kept": midi_control_id("voice", kept.voice_id),
    }
    for note, control_id in enumerate(ids.values()):
        service.set_midi_assignment(
            control_id, MidiControlAssignment(1, note, None)
        )

    service.remove_voice(keyboard.object_id, voice.voice_id)
    service.delete_general(general.general_id)
    service.remove_controller("Swell", swell.object_id)
    service.remove_keyboard(keyboard.object_id)

    assert set(service.state.midi_assignments) == {ids["kept"]}


def test_stale_assignment_does_not_block_new_assignment(tmp_path):
    from organizer.models import MidiControlAssignment, midi_control_id

    service = OrganService(tmp_path / "organizer.json")
    keyboard = service.add_keyboard("Great", "Manual", "great")
    voice = service.add_voice(keyboard.object_id, "Principal")
    service.state.midi_assignments["voice:[999]"] = MidiControlAssignment(
        1, 60, None
    )
    service.set_midi_assignment(
        midi_control_id("voice", voice.voice_id),
        MidiControlAssignment(1, 60, None),
    )


def test_combination_controls_are_unique_and_complete():
    from organizer.models import (
        COMBINATION_SET_CONTROL_ID,
        combination_controls,
        midi_control_id,
    )

    controls = combination_controls()
    assert len(controls) == 36
    assert len(set(controls)) == 36
    assert midi_control_id("combination", "digit", 3) in controls
    assert controls[midi_control_id("combination", "trigger-digit", 3)] == (
        "Combinations: T3"
    )
    assert COMBINATION_SET_CONTROL_ID in controls
    assert all(name.startswith("Combinations: ") for name in controls.values())


def test_combination_assignment_is_accepted_and_survives_save_prune(tmp_path):
    from organizer.models import MidiControlAssignment, midi_control_id

    service = OrganService(tmp_path / "organizer.json")
    trigger = midi_control_id("combination", "trigger")
    reset = midi_control_id("combination", "reset")
    service.set_midi_assignment(trigger, MidiControlAssignment(1, 60, None))
    service.save()
    assert trigger in service.state.midi_assignments
    with pytest.raises(ValueError, match="already assigned"):
        service.set_midi_assignment(reset, MidiControlAssignment(1, 60, None))


def test_midi_control_states_reflects_voice_coupler_general_and_controller(
    tmp_path,
):
    from organizer.models import midi_control_id

    service = OrganService(tmp_path / "organizer.json")
    keyboard = service.add_keyboard("Great", "Manual", "great")
    for item in list(service.state.couplers):  # unisons default ON
        service.set_coupler(
            item.source_id, item.destination_id, item.octave_shift, False
        )
    voice = service.add_voice(keyboard.object_id, "Principal")
    coupler = next(
        item for item in service.state.couplers
        if item.source_id == keyboard.object_id
    )
    general = service.create_general("Full")
    swell = service.add_controller("Swell", "Expr", "swell", 11)
    ids = {
        "voice": midi_control_id("voice", voice.voice_id),
        "coupler": midi_control_id("coupler", *coupler.key),
        "general": midi_control_id("general", general.general_id),
        "swell": midi_control_id("controller-active", "Swell", swell.object_id),
    }

    states = service.midi_control_states()
    assert {ids[key]: states[ids[key]] for key in ids} == {
        ids["voice"]: False,
        ids["coupler"]: False,
        ids["general"]: False,
        ids["swell"]: swell.active,
    }
    assert not any(key.startswith("combination:") for key in states)

    service.set_voice_enabled(voice.voice_id, True)
    service.set_coupler(*coupler.key, True)
    service.set_general_active(general.general_id, True)
    service.update_controller("Swell", swell.object_id, active=not swell.active)
    states = service.midi_control_states()
    assert states[ids["voice"]] and states[ids["coupler"]]
    assert states[ids["general"]]
    assert states[ids["swell"]] == swell.active


def _engine_organ(tmp_path, voice_count=2):
    from organizer.services.midi_components.engine_adapter import EngineAdapter
    from tests.fakes import FakeEngine, qt_app

    qt_app()
    organ = OrganService(tmp_path / "organizer.json")
    keyboard = organ.add_keyboard("Great", "Manual", "great-device")
    voices = [
        organ.add_voice(keyboard.object_id, f"Voice {index}")
        for index in range(voice_count)
    ]
    engine = FakeEngine()
    adapter = EngineAdapter(engine, organ)
    return organ, voices, engine, adapter


def test_confirmed_recall_changes_write_once_on_flush(tmp_path):
    from midi.messages import ControlKey

    organ, voices, engine, _adapter = _engine_organ(tmp_path, voice_count=20)
    organ.set_combination_states({v.voice_id: True for v in voices}, {})
    saves = []
    original = organ.save
    organ.save = lambda: (saves.append(1), original())[1]

    for voice in voices:
        engine.on_apply(ControlKey("note", 14, voice.voice_id), 1)
    assert saves == []
    organ.flush()
    organ.flush()
    assert saves == [1]


def test_combination_recall_creates_independent_requests_and_partial_failure_keeps_confirmed_ones(
    tmp_path,
):
    from midi.messages import ControlKey

    organ, (first, second), engine, _adapter = _engine_organ(tmp_path)
    coupler = organ.state.couplers[1]
    organ.state.voices[first.voice_id].crescendo_enabled = False

    organ.set_combination_states(
        {first.voice_id: True, second.voice_id: True}, {coupler.key: True}
    )

    first_key = ControlKey("note", 14, first.voice_id)
    second_key = ControlKey("note", 14, second.voice_id)
    coupler_key = ControlKey("note", 12, coupler.midi_note)
    assert sorted(engine.requests, key=repr) == sorted(
        [(first_key, 1, 0), (second_key, 1, 0), (coupler_key, 1, 0)], key=repr
    )
    assert not any(
        organ.state.voices[item.voice_id].enabled for item in (first, second)
    )

    engine.on_apply(first_key, 1)
    engine.on_timeout(second_key, 1)
    engine.on_apply(coupler_key, 1)

    assert organ.state.voices[first.voice_id].enabled is True
    assert organ.state.voices[second.voice_id].enabled is False
    assert coupler.enabled is True


def test_silent_update_sends_nothing_and_flush_sends_difference_through_confirmation(
    tmp_path,
):
    from midi.messages import ControlKey

    organ, (first, second), engine, _adapter = _engine_organ(tmp_path)
    first_key = ControlKey("note", 14, first.voice_id)
    second_key = ControlKey("note", 14, second.voice_id)

    organ.set_voice_enabled_silently(first.voice_id, True)
    organ.set_voice_enabled_silently(second.voice_id, True)
    organ.set_voice_enabled_silently(second.voice_id, False)

    assert engine.requests == []
    assert organ.state.voices[first.voice_id].enabled is True

    assert organ.flush_suppressed("voices") == [
        midi_control_id("voice", first.voice_id)
    ]
    assert engine.requests == [(first_key, 1, 0)]
    engine.on_apply(first_key, 1)
    assert organ.state.voices[first.voice_id].enabled is True
    assert organ.flush_suppressed("voices") == []

    # A whole group can be suppressed; its normal setters become silent.
    organ.suppress("voices")
    assert organ.set_voice_enabled(second.voice_id, True) is True
    assert len(engine.requests) == 1
    organ.flush_suppressed("voices")
    assert engine.requests[-1] == (second_key, 1, 0)
    # A flushed change that is not confirmed restores the confirmed state.
    engine.on_timeout(second_key, 1)
    assert organ.state.voices[second.voice_id].enabled is False
    organ.set_voice_enabled(second.voice_id, True)
    assert engine.requests[-1] == (second_key, 1, 0)
    assert organ.state.voices[second.voice_id].enabled is False


def test_manual_voice_while_general_active_is_model_only(tmp_path):
    from midi.messages import ControlKey

    organ, (first, _second), engine, _adapter = _engine_organ(tmp_path)
    general = organ.create_general("Empty")
    assert organ.set_general_active(general.general_id, True) is True
    engine.requests.clear()

    assert organ.set_voice_enabled(first.voice_id, True) is True

    assert engine.requests == []
    voice = organ.state.voices[first.voice_id]
    assert voice.enabled is True and voice.is_enabled is False

    # Leaving the General sends the then-current difference.
    organ.set_general_active(general.general_id, False)
    assert engine.requests == [(ControlKey("note", 14, first.voice_id), 1, 0)]


def test_silent_coupler_update_is_flushed_per_group(tmp_path):
    from midi.messages import ControlKey

    organ, _voices, engine, _adapter = _engine_organ(tmp_path)
    coupler = organ.state.couplers[1]

    organ.set_coupler_silently(*coupler.key, True)

    assert coupler.enabled is True and engine.requests == []
    assert organ.flush_suppressed("voices") == []
    assert organ.flush_suppressed("couplers") == [
        midi_control_id("coupler", *coupler.key)
    ]
    assert engine.requests == [(ControlKey("note", 12, coupler.midi_note), 1, 0)]
    # Not suppressed any more: the next change is a normal request.
    organ.set_coupler(*coupler.key, False)
    assert engine.requests[-1] == (ControlKey("note", 12, coupler.midi_note), 0, 1)
    assert coupler.enabled is True


def test_flush_timeout_restores_user_field_not_effective_state(tmp_path):
    from midi.messages import ControlKey

    organ, (first, _second), engine, _adapter = _engine_organ(tmp_path)
    voice = organ.state.voices[first.voice_id]
    voice.crescendo_enabled = True  # on only via Crescendo
    organ.suppress("voices")
    organ.set_voice_enabled(first.voice_id, True)
    organ.set_voice_enabled_silently(first.voice_id, False)
    voice.crescendo_enabled = False  # Crescendo leaves; effective now off
    organ.flush_suppressed("voices")
    key = ControlKey("note", 14, first.voice_id)
    assert engine.requests == [(key, 0, 1)]

    engine.on_timeout(key, 0)

    assert voice.enabled is False  # prior user value, not the effective 1
    assert voice.crescendo_enabled is False


def test_host_switch_of_general_notifies_replaced_general_off(tmp_path):
    from midi.messages import ControlKey
    from organizer.models import MidiControlAssignment, midi_control_id

    service = OrganService(tmp_path / "organizer.json")
    first = service.create_general("One")
    second = service.create_general("Two")
    for general, note in ((first, 60), (second, 61)):
        service.set_midi_assignment(
            midi_control_id("general", general.general_id),
            MidiControlAssignment(2, note, ["panel"], True),
        )
    engine = _attach_fake_engine(service)
    service.set_general_active(first.general_id, True)
    engine.on_apply(ControlKey("note", 2, 60), 1)
    assert service.active_general_id == first.general_id
    assert engine.unconfirmed == []

    engine.on_external(ControlKey("note", 2, 61), 1)  # Hauptwerk switched

    assert service.active_general_id == second.general_id
    assert engine.unconfirmed == [
        (ControlKey("note", 2, 60), 0, {"panel", "host"})
    ]


def test_crescendo_derived_voice_timeout_restores_previous_effective_state(
    tmp_path,
):
    from midi.messages import ControlKey

    service = OrganService(tmp_path / "organizer.json")
    keyboard = service.add_keyboard("Great", "Manual", "great")
    voice = service.add_voice(keyboard.object_id, "Principal")
    crescendo = service.add_controller("Crescendo", "Crescendo", "control", 11)
    stages = [service.add_crescendo_stage() for _ in range(2)]
    service.set_crescendo_route(stages[1].stage_id, "voice", voice.voice_id, True)
    engine = _attach_fake_engine(service)

    previous = service.effective_state_snapshot()
    service.set_value("Crescendo", crescendo.object_id, service.crescendo_cc_for_stage(1))
    assert voice.is_enabled  # the stage turned it on in the model
    service.flush_effective_changes(previous)
    key = ControlKey("note", 14, voice.voice_id)
    assert engine.requests == [(key, 1, 0)]

    engine.on_timeout(key, 1)  # Hauptwerk never confirmed

    assert not voice.is_enabled
    assert not service.state.voices[voice.voice_id].enabled


def _crescendo_service(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    keyboard = service.add_keyboard("Great", "Manual", "great")
    crescendo_voice = service.add_voice(keyboard.object_id, "Principal")
    hand_voice = service.add_voice(keyboard.object_id, "Flute")
    crescendo = service.add_controller("Crescendo", "Crescendo", "control", 11)
    stages = [service.add_crescendo_stage() for _ in range(3)]
    for voice in (crescendo_voice, hand_voice):
        service.set_crescendo_route(stages[1].stage_id, "voice", voice.voice_id, True)
    return service, crescendo, crescendo_voice, hand_voice


def test_crescendo_activation_applies_the_current_stage(tmp_path):
    service, crescendo, voice, _ = _crescendo_service(tmp_path)
    service.update_controller("Crescendo", crescendo.object_id, active=False)
    service.set_value("Crescendo", crescendo.object_id, service.crescendo_cc_for_stage(1))
    assert not voice.is_enabled  # inactive: the value alone triggers nothing

    service.update_controller("Crescendo", crescendo.object_id, active=True)

    assert voice.is_enabled


def test_crescendo_deactivation_releases_only_its_own_contributions(tmp_path):
    service, crescendo, voice, hand_voice = _crescendo_service(tmp_path)
    service.update_controller("Crescendo", crescendo.object_id, active=True)
    service.set_value("Crescendo", crescendo.object_id, service.crescendo_cc_for_stage(1))
    hand_voice.enabled = True  # the player also drew this register by hand
    assert voice.is_enabled and hand_voice.is_enabled

    service.update_controller("Crescendo", crescendo.object_id, active=False)

    assert not voice.is_enabled
    assert hand_voice.is_enabled


def test_crescendo_outranks_an_active_general(tmp_path):
    service, crescendo, voice, _ = _crescendo_service(tmp_path)
    voice.general_enabled = False  # an active General has this one off
    service.update_controller("Crescendo", crescendo.object_id, active=False)
    service.set_value("Crescendo", crescendo.object_id, service.crescendo_cc_for_stage(1))

    service.update_controller("Crescendo", crescendo.object_id, active=True)

    assert voice.crescendo_enabled
    assert voice.is_enabled

    service.update_controller("Crescendo", crescendo.object_id, active=False)

    assert not voice.is_enabled


def test_hand_presses_under_a_general_return_with_the_hand_mode(tmp_path):
    organ, voices, engine, _adapter = _engine_organ(tmp_path, voice_count=5)
    a, b, c, d, e = (organ.state.voices[item.voice_id] for item in voices)
    for voice in (a, c, d):
        voice.enabled = True
    general = organ.create_general("G")
    for voice in (b, c, e):
        organ.set_general_voice_state(general.general_id, voice.voice_id, True)
    organ.set_general_active(general.general_id, True)
    assert [v.is_enabled for v in (a, b, c, d, e)] == [False, True, True, False, True]
    engine.requests.clear()

    organ.set_midi_control_state(midi_control_id("voice", a.voice_id), False)

    assert engine.requests == []
    assert [v.is_enabled for v in (a, b, c, d, e)] == [False, True, True, False, True]
    organ.set_general_active(general.general_id, False)
    assert [v.is_enabled for v in (a, b, c, d, e)] == [False, False, True, True, False]


def test_crescendo_toggle_requests_only_the_effective_differences(tmp_path):
    from midi.messages import ControlKey

    service, crescendo, voice, hand_voice = _crescendo_service(tmp_path)
    service.update_controller("Crescendo", crescendo.object_id, active=False)
    service.set_value("Crescendo", crescendo.object_id, service.crescendo_cc_for_stage(1))
    hand_voice.enabled = True
    engine = _attach_fake_engine(service)

    service.update_controller("Crescendo", crescendo.object_id, active=True)

    assert engine.requests == [(ControlKey("note", 14, voice.voice_id), 1, 0)]


def test_device_press_under_a_general_edits_hand_registers_only(tmp_path):
    from PySide6.QtCore import QCoreApplication

    from midi.messages import ControlKey

    organ, (first, _second), engine, _adapter = _engine_organ(tmp_path)
    voice = organ.state.voices[first.voice_id]
    voice.enabled = True
    general = organ.create_general("G")
    organ.set_general_voice_state(general.general_id, first.voice_id, True)
    organ.set_general_active(general.general_id, True)
    engine.requests.clear()
    key = ControlKey("note", 14, first.voice_id)

    assert engine.press_interceptor(key, 0, "keys") is True
    QCoreApplication.processEvents()

    assert voice.enabled is False and voice.is_enabled is True
    assert engine.requests == []
    assert engine.unconfirmed == [(key, 1, {"keys"})]  # the real state
    # Without a General the press is left to the engine as a normal request.
    organ.set_general_active(general.general_id, False)
    assert engine.press_interceptor(key, 1, "keys") is False


def test_crescendo_cc_maps_to_stages(tmp_path):
    from organizer.services.organ_components.crescendo import cc_to_stage, stage_to_cc

    assert [cc_to_stage(cc, 16) for cc in (0, 7, 8, 15, 16, 127)] == [0, 0, 1, 1, 2, 15]
    for count in (1, 5, 16, 100):
        for stage in range(count):
            assert cc_to_stage(stage_to_cc(stage, count), count) == stage
    assert cc_to_stage(100, 0) == 0


def test_crescendo_cc_within_one_stage_applies_nothing(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    keyboard = service.add_keyboard("Great", "Manual", "great")
    voice = service.add_voice(keyboard.object_id, "Principal")
    crescendo = service.add_controller("Crescendo", "Crescendo", "device-a", 11)
    stages = [service.add_crescendo_stage() for _ in range(16)]
    service.set_crescendo_route(stages[1].stage_id, "voice", voice.voice_id, True)
    crescendo.active = True
    service.set_value("Crescendo", crescendo.object_id, 3)
    service.set_value("Crescendo", crescendo.object_id, 7)
    assert crescendo.value == 7
    assert not voice.crescendo_enabled
    service.set_value("Crescendo", crescendo.object_id, 8)
    assert voice.crescendo_enabled
    assert service.crescendo_cc_for_stage(1) == 8


def test_controller_value_is_saved_on_flush_not_on_every_change(tmp_path):
    path = tmp_path / "organizer.json"
    service = OrganService(path)
    swell = service.add_controller("Swell", "Swell", "device-a", 11)
    saves = []
    original = service.save
    service.save = lambda: (saves.append(1), original())[1]
    for value in range(1, 20):
        service.set_value("Swell", swell.object_id, value)
    assert saves == []
    service.flush()
    assert saves == [1]
    service.flush()
    assert saves == [1]
    assert OrganService(path).state.swells[0].value == 19


def test_new_keyboards_get_default_unison_couplers(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    a = service.add_keyboard("Great", "Manual", "d1")
    b = service.add_keyboard("Swell", "Manual", "d2")
    assert len(service.state.couplers) == 12 + 8
    for item in service.state.couplers:
        unison = (
            item.source_id == item.destination_id and item.octave_shift == 0
            and item.mode == "all"
        )
        assert item.enabled is unison
        if unison:
            assert item.source_id in (a.object_id, b.object_id)


def test_existing_coupler_state_is_kept_on_regenerate(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    a = service.add_keyboard("Great", "Manual", "d1")
    service.set_coupler(a.object_id, a.object_id, 0, False)
    service.add_keyboard("Swell", "Manual", "d2")
    item = next(
        c
        for c in service.state.couplers
        if c.source_id == a.object_id
        and c.destination_id == a.object_id
        and c.octave_shift == 0
    )
    assert item.enabled is False


def _row(service, kind, route_id):
    key = "voice_actions" if kind == "voice" else "coupler_actions"
    return [
        [i + 1 for i, s in enumerate(service.state.crescendo_stages)
         if getattr(s, key)[route_id]]
    ][0]


def _cascade_service(tmp_path, stages=5):
    service = OrganService(tmp_path / "organizer.json")
    manual = service.add_keyboard("Great", "Manual", "great")
    voice = service.add_voice(manual.object_id, "Principal")
    service.add_keyboard("Swell", "Manual", "swell")
    ids = [service.add_crescendo_stage().stage_id for _ in range(stages)]
    return service, voice.voice_id, ids


def test_crescendo_cascade_and_duplication_for_voice(tmp_path):
    service, vid, ids = _cascade_service(tmp_path)
    set_route = service.set_crescendo_route

    def row():
        return _row(service, "voice", vid)

    set_route(ids[0], "voice", vid, True)
    assert row() == [1, 2, 3, 4, 5]
    set_route(ids[2], "voice", vid, False)
    assert row() == [1, 2, 4, 5]
    set_route(ids[1], "voice", vid, False)
    assert row() == [1, 4, 5]
    set_route(ids[1], "voice", vid, True)
    assert row() == [1, 2, 3, 4, 5]
    ids.append(service.add_crescendo_stage().stage_id)
    assert row() == [1, 2, 3, 4, 5, 6]
    set_route(ids[5], "voice", vid, False)
    ids.append(service.add_crescendo_stage().stage_id)
    assert row() == [1, 2, 3, 4, 5]
    set_route(ids[5], "voice", vid, True)
    assert row() == [1, 2, 3, 4, 5, 6, 7]


def test_crescendo_cascade_for_coupler_and_last_stage(tmp_path):
    service, vid, ids = _cascade_service(tmp_path, stages=3)
    key = next(iter(service.state.crescendo_stages[0].coupler_actions))
    service.set_crescendo_route(ids[1], "coupler", key, True)
    assert _row(service, "coupler", key) == [2, 3]
    service.set_crescendo_route(ids[2], "coupler", key, True)
    assert _row(service, "coupler", key) == [2, 3]
    assert _row(service, "voice", vid) == []
    service.set_crescendo_route(ids[0], "coupler", key, True)
    assert _row(service, "coupler", key) == [1, 2, 3]


def test_new_stage_copies_dicts_not_references(tmp_path):
    service, vid, ids = _cascade_service(tmp_path, stages=1)
    service.set_crescendo_route(ids[0], "voice", vid, True)
    second = service.add_crescendo_stage()
    assert second.voice_actions == {vid: True}
    second.voice_actions[vid] = False
    assert service.state.crescendo_stages[0].voice_actions[vid] is True


# -- Task 7: per-keyboard Tremolo ------------------------------------------


def test_keyboard_add_creates_tremolo_and_remove_deletes_it(tmp_path):
    from organizer.models import Tremolo

    service = OrganService(tmp_path / "organizer.json")
    great = service.add_keyboard("Great", "Manual", "great")
    swell = service.add_keyboard("Swell", "Manual", "swell")
    assert set(service.state.tremolos) == {great.object_id, swell.object_id}
    tremolo = service.state.tremolos[great.object_id]
    assert isinstance(tremolo, Tremolo)
    assert tremolo.keyboard_id == great.object_id
    assert not tremolo.enabled and not tremolo.crescendo_enabled
    assert tremolo.general_enabled is None
    assert not tremolo.drawn and not tremolo.is_enabled

    service.remove_keyboard(great.object_id)
    assert set(service.state.tremolos) == {swell.object_id}


def test_tremolo_drawn_mirrors_voice_rules():
    from organizer.models import Tremolo

    tremolo = Tremolo("kb")
    tremolo.enabled = True
    assert tremolo.is_enabled
    tremolo.general_enabled = False
    assert not tremolo.is_enabled  # a General stands in for the hand register
    tremolo.crescendo_enabled = True
    assert tremolo.drawn and tremolo.is_enabled  # Crescendo outranks it


def test_set_tremolo_enabled_toggles_and_round_trips(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    great = service.add_keyboard("Great", "Manual", "great")
    assert service.tremolo_enabled(great.object_id) is False
    assert service.set_tremolo_enabled(great.object_id, True) is True
    assert service.set_tremolo_enabled(great.object_id, True) is False
    assert service.tremolo_enabled(great.object_id) is True

    data = service.state.to_dict()
    assert data["tremolos"] == [
        {"keyboard_id": great.object_id, "enabled": True, "crescendo_enabled": False}
    ]
    restored = OrganState.from_dict(data)
    assert restored.tremolos[great.object_id].enabled is True
    assert OrganState.from_dict(restored.to_dict()).to_dict() == restored.to_dict()

    reloaded = OrganService(tmp_path / "organizer.json")
    assert reloaded.tremolo_enabled(great.object_id) is True
    with pytest.raises(ValueError):
        service.set_tremolo_enabled("missing", True)


def test_old_state_without_tremolos_gets_one_per_keyboard():
    state = OrganState.from_dict(
        {
            "keyboards": [
                {"id": "a", "name": "A", "type": "Manual", "device_id": "d", "channel": 1},
                {"id": "b", "name": "B", "type": "Pedal", "device_id": "e", "channel": 2},
            ]
        }
    )
    assert set(state.tremolos) == {"a", "b"}
    assert not any(item.enabled for item in state.tremolos.values())


def test_tremolo_is_an_assignable_midi_control(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    great = service.add_keyboard("Great", "Manual", "great")
    control_id = midi_control_id("tremolo", great.object_id)
    assert control_id in service.midi_control_ids()
    assert service.midi_control_states()[control_id] is False
    assert service.set_midi_control_state(control_id, True) is True
    assert service.tremolo_enabled(great.object_id)
    assert service.set_midi_control_state(control_id, True) is False
    assert service.midi_control_states()[control_id] is True


def test_tremolo_click_is_model_only(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    great = service.add_keyboard("Great", "Manual", "great")
    requests = []
    requester = SimpleNamespace(
        request=lambda *args: requests.append(args) or True,
        flush=lambda items: [],
    )
    service.set_change_requester(requester)
    notified = []
    remove = service.add_tremolo_listener(notified.append)
    assert service.set_tremolo_enabled(great.object_id, True)
    assert service.tremolo_enabled(great.object_id)
    assert requests == []
    assert notified == [midi_control_id("tremolo", great.object_id)]
    remove()
    remove()  # idempotent
    service.set_tremolo_enabled(great.object_id, False)
    assert len(notified) == 1


# -- Task 8: Tremolo in Crescendo, Generals and combinations --------------


def _tremolo_row(service, keyboard_id):
    return [
        i + 1
        for i, stage in enumerate(service.state.crescendo_stages)
        if stage.tremolo_actions.get(keyboard_id)
    ]


def test_crescendo_cascade_and_copy_for_tremolo(tmp_path):
    service, _vid, ids = _cascade_service(tmp_path)
    great = service.state.keyboards[0].object_id
    swell = service.state.keyboards[1].object_id
    assert all(
        stage.tremolo_actions == {great: False, swell: False}
        for stage in service.state.crescendo_stages
    )
    set_route = service.set_crescendo_route
    set_route(ids[1], "tremolo", great, True)
    assert _tremolo_row(service, great) == [2, 3, 4, 5]
    assert _tremolo_row(service, swell) == []
    set_route(ids[3], "tremolo", great, False)
    assert _tremolo_row(service, great) == [2, 3, 5]
    ids.append(service.add_crescendo_stage().stage_id)
    assert _tremolo_row(service, great) == [2, 3, 5, 6]
    stages = service.state.crescendo_stages
    assert stages[-1].tremolo_actions is not stages[-2].tremolo_actions
    with pytest.raises(ValueError):
        set_route(ids[0], "tremolo", "missing", True)
    with pytest.raises(ValueError):
        set_route(ids[0], "tremolo", 3, True)


def test_crescendo_stage_actions_drive_tremolo(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    great = service.add_keyboard("Great", "Manual", "great")
    crescendo = service.add_controller("Crescendo", "Crescendo", "great", 11)
    first = service.add_crescendo_stage()
    second = service.add_crescendo_stage()
    service.set_crescendo_route(second.stage_id, "tremolo", great.object_id, True)
    del first
    notified = []
    service.add_tremolo_listener(notified.append)
    control_id = midi_control_id("tremolo", great.object_id)
    tremolo = service.state.tremolos[great.object_id]

    def move(stage):
        before = service.effective_state_snapshot()
        service.set_value(
            "Crescendo", crescendo.object_id, service.crescendo_cc_for_stage(stage)
        )
        # The window sends the differences (as for voices), twice in
        # practice: feedback goes out once per effective change.
        service.flush_effective_changes(before)
        service.flush_effective_changes(before)

    move(1)
    assert tremolo.crescendo_enabled and tremolo.is_enabled
    assert not tremolo.enabled  # the hand register is unchanged
    assert notified == [control_id]

    move(0)
    assert not tremolo.crescendo_enabled and not tremolo.is_enabled
    assert notified == [control_id, control_id]


def test_effective_snapshot_includes_tremolos(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    great = service.add_keyboard("Great", "Manual", "great")
    service.set_tremolo_enabled(great.object_id, True)
    voices, couplers, tremolos, aux = service.effective_state_snapshot()
    assert aux and not any(aux.values())
    assert tremolos == {great.object_id: True}
    assert MainWindow._crescendo_state_snapshot(
        SimpleNamespace(organ_service=service)
    )[2] == {great.object_id: True}


def test_removing_a_keyboard_drops_its_tremolo_entries(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    great = service.add_keyboard("Great", "Manual", "great")
    swell = service.add_keyboard("Swell", "Manual", "swell")
    stage = service.add_crescendo_stage()
    service.set_crescendo_route(stage.stage_id, "tremolo", great.object_id, True)
    general = service.create_general("Tutti")
    service.set_general_tremolo_state(general.general_id, great.object_id, True)
    service.set_tremolo_enabled(great.object_id, True)
    service.save_combination(3)
    assert service.state.combination_presets[3].tremolo_states == {
        great.object_id: True,
        swell.object_id: False,
    }

    service.remove_keyboard(great.object_id)
    assert stage.tremolo_actions == {swell.object_id: False}
    assert general.tremolo_states == {swell.object_id: False}
    assert service.state.combination_presets[3].tremolo_states == {
        swell.object_id: False
    }
    assert service.combination_states(3).tremolo_states == {swell.object_id: False}
