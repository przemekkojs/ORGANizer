from midi.device import MidiDeviceInfo
from organizer.services.midi_service import MidiService
from organizer.services.organ_service import OrganService
from tests.fakes import FakeRtMidi


def test_generals_override_manual_state_and_persist_without_active_selection(
    tmp_path,
):
    path = tmp_path / "organizer.json"
    service = OrganService(path)
    keyboard = service.add_keyboard("Great", "Manual", "great")
    voices = {
        name: service.add_voice(keyboard.object_id, name)
        for name in "ABCDEF"
    }
    service.set_voice_enabled(voices["A"].voice_id, True)
    service.set_voice_enabled(voices["D"].voice_id, True)

    first = service.create_general("First")
    second = service.create_general("Second")
    for name in "BCDE":
        service.set_general_voice_state(first.general_id, voices[name].voice_id, True)
    for name in "BEF":
        service.set_general_voice_state(second.general_id, voices[name].voice_id, True)

    service.trigger_general(first.general_id)
    assert {
        name for name, voice in voices.items() if voice.is_enabled
    } == set("BCDE")
    assert {name for name, voice in voices.items() if voice.enabled} == set("AD")

    service.set_voice_enabled(voices["F"].voice_id, True)
    assert {name for name, voice in voices.items() if voice.is_enabled} == set("BCDE")
    assert {name for name, voice in voices.items() if voice.enabled} == set("ADF")

    service.trigger_general(second.general_id)
    assert {name for name, voice in voices.items() if voice.is_enabled} == set("BEF")
    service.trigger_general(second.general_id)
    assert {name for name, voice in voices.items() if voice.is_enabled} == set("ADF")

    restored = OrganService(path)
    assert restored.active_general_id is None
    assert len(restored.state.generals) == 2
    assert [
        voice.voice_id
        for voice in restored.state.voices.values()
        if voice.enabled
    ] == [
        voices[name].voice_id for name in "ADF"
    ]
    assert next(
        item
        for item in restored.state.generals
        if item.general_id == first.general_id
    ).voice_states[voices["B"].voice_id]


def test_general_routes_follow_register_and_coupler_lifecycle(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    first_keyboard = service.add_keyboard("Great", "Manual", "great")
    general = service.create_general("All off")
    second_keyboard = service.add_keyboard("Pedal", "Pedal", "pedal")

    assert set(general.coupler_states) == {
        item.key for item in service.state.couplers
    }
    assert all(not enabled for enabled in general.coupler_states.values())
    coupler = next(
        item
        for item in service.state.couplers
        if item.source_id == first_keyboard.object_id
        and item.destination_id == second_keyboard.object_id
        and item.octave_shift == 0
    )
    service.set_coupler(
        coupler.source_id,
        coupler.destination_id,
        coupler.octave_shift,
        True,
    )
    service.trigger_general(general.general_id)
    assert not coupler.is_enabled
    service.set_general_coupler_state(general.general_id, coupler.key, True)
    assert not coupler.is_enabled
    service.set_coupler(
        coupler.source_id,
        coupler.destination_id,
        coupler.octave_shift,
        False,
    )
    service.trigger_general(general.general_id)
    assert not coupler.is_enabled
    service.trigger_general(general.general_id)
    assert coupler.is_enabled
    service.set_coupler(
        coupler.source_id,
        coupler.destination_id,
        coupler.octave_shift,
        True,
    )
    assert coupler.is_enabled
    service.trigger_general(general.general_id)
    assert coupler.enabled and coupler.is_enabled

    added_voice = service.add_voice(second_keyboard.object_id, "Subbass")
    assert general.voice_states[added_voice.voice_id] is False

    removed_keys = {
        item.key
        for item in service.state.couplers
        if first_keyboard.object_id in (item.source_id, item.destination_id)
    }
    service.remove_keyboard(first_keyboard.object_id)

    assert not removed_keys.intersection(general.coupler_states)
    assert set(general.coupler_states) == {
        item.key for item in service.state.couplers
    }


def test_generals_persist_inside_the_active_instrument_profile(tmp_path):
    path = tmp_path / "organizer.json"
    service = OrganService(path)
    keyboard = service.add_keyboard("Great", "Manual", "great")
    voice = service.add_voice(keyboard.object_id, "Principal")
    service.create_profile("House")

    general = service.create_general("Full")
    service.set_general_voice_state(general.general_id, voice.voice_id, True)

    restored = OrganService(path)
    assert restored.active_profile_name == "House"
    assert restored.active_general_id is None
    assert len(restored.state.generals) == 1
    assert restored.state.generals[0].voice_states[voice.voice_id]


def test_midi_sync_sends_only_effective_register_differences(tmp_path):
    organ_service = OrganService(tmp_path / "organizer.json")
    keyboard = organ_service.add_keyboard("Great", "Manual", "great")
    voices = {
        name: organ_service.add_voice(keyboard.object_id, name)
        for name in "ABC"
    }
    organ_service.set_voice_enabled(voices["A"].voice_id, True)
    first = organ_service.create_general("First")
    second = organ_service.create_general("Second")
    organ_service.set_general_voice_state(
        first.general_id, voices["A"].voice_id, True
    )
    organ_service.set_general_voice_state(
        first.general_id, voices["B"].voice_id, True
    )
    organ_service.set_general_voice_state(
        second.general_id, voices["B"].voice_id, True
    )
    organ_service.set_general_voice_state(
        second.general_id, voices["C"].voice_id, True
    )
    organ_service.set_device_infos(
        [
            MidiDeviceInfo(
                "great", "Great", "Great", "Great", 0, 0
            )
        ]
    )
    service = MidiService(
        organ_service, rtmidi_module=FakeRtMidi(["Great", "ORGANizer"])
    )
    try:
        service.driver.start()
        before = organ_service.effective_state_snapshot()
        organ_service.trigger_general(first.general_id)
        service.sync_effective_state(before)
        assert service.driver._virtual_output.sent == [[0x9D, 1, 100]]
        before = organ_service.effective_state_snapshot()
        organ_service.set_voice_enabled(voices["C"].voice_id, True)
        service.sync_effective_state(before)
        assert service.driver._virtual_output.sent == [[0x9D, 1, 100]]
        assert voices["C"].enabled
        assert not voices["C"].is_enabled

        before = organ_service.effective_state_snapshot()
        organ_service.trigger_general(second.general_id)
        service.sync_effective_state(before)
        assert service.driver._virtual_output.sent[-2:] == [
            [0x8D, 0, 0],
            [0x9D, 2, 100],
        ]

        before = organ_service.effective_state_snapshot()
        organ_service.trigger_general(second.general_id)
        service.sync_effective_state(before)
        assert service.driver._virtual_output.sent[-2:] == [
            [0x9D, 0, 100],
            [0x8D, 1, 0],
        ]
    finally:
        service.shutdown()


def test_general_midi_feedback_does_not_change_manual_controls(tmp_path):
    organ_service = OrganService(tmp_path / "organizer.json")
    keyboard = organ_service.add_keyboard("Great", "Manual", "great")
    voices = {
        name: organ_service.add_voice(keyboard.object_id, name)
        for name in "ABC"
    }
    organ_service.set_voice_enabled(voices["B"].voice_id, True)
    couplers = {
        item.octave_shift: item
        for item in organ_service.state.couplers
        if item.source_id == keyboard.object_id
        and item.destination_id == keyboard.object_id
    }
    organ_service.set_coupler(
        couplers[0].source_id,
        couplers[0].destination_id,
        couplers[0].octave_shift,
        True,
    )
    general = organ_service.create_general("Override")
    for name in "AC":
        organ_service.set_general_voice_state(
            general.general_id, voices[name].voice_id, True
        )
    organ_service.set_general_coupler_state(
        general.general_id, couplers[12].key, True
    )

    service = MidiService(
        organ_service, rtmidi_module=FakeRtMidi(["ORGANizer"])
    )

    def update_manual_voice(voice_id, enabled):
        organ_service.set_voice_enabled(voice_id, enabled)

    def update_manual_coupler(note, enabled):
        item = next(
            item
            for item in organ_service.state.couplers
            if item.midi_note == note
        )
        organ_service.set_coupler(
            item.source_id,
            item.destination_id,
            item.octave_shift,
            enabled,
        )

    service.voice_state_received.connect(update_manual_voice)
    service.coupler_state_received.connect(update_manual_coupler)
    try:
        service.driver.start()
        previous = organ_service.effective_state_snapshot()
        organ_service.trigger_general(general.general_id)
        service.sync_effective_state(previous)

        assert voices["B"].enabled
        assert not voices["A"].enabled
        assert not voices["C"].enabled
        assert couplers[0].enabled
        assert not couplers[12].enabled

        for message in service.driver._virtual_output.sent.copy():
            service._host_message_received(message)

        assert voices["B"].enabled
        assert not voices["A"].enabled
        assert not voices["C"].enabled
        assert couplers[0].enabled
        assert not couplers[12].enabled

        service._host_message_received(
            [0x9D, voices["A"].midi_note, 100]
        )
        assert voices["A"].enabled
        assert voices["A"].is_enabled

        previous = organ_service.effective_state_snapshot()
        organ_service.trigger_general(general.general_id)
        service.sync_effective_state(previous)
        assert voices["A"].enabled
        assert voices["A"].is_enabled
        assert voices["B"].enabled
        assert not voices["C"].is_enabled
        assert couplers[0].is_enabled
        assert not couplers[12].is_enabled
    finally:
        service.shutdown()
