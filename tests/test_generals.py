import pytest

from midi.device import MidiDeviceInfo
from organizer.services.midi_service import MidiService
from organizer.services.organ_service import OrganService
from tests.fakes import FakeRtMidi, wait_until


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
    # Same-keyboard unisons are seeded ON (else the keyboard falls silent),
    # every other coupler OFF.
    assert all(
        enabled is (len(key) == 3 and key[0] == key[1] and key[2] == 0)
        for key, enabled in general.coupler_states.items()
    )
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
    # The unison coupler defaults ON and a General seeds it ON too, so
    # activating a General sends no coupler difference; voices only.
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
        organ_service, rtmidi_module=FakeRtMidi(["Great", "ORGANizer-Input", "ORGANizer-Output"])
    )
    try:
        service.driver.start()
        before = organ_service.effective_state_snapshot()
        # Task 10: the service requests effective differences itself (as
        # derived engine changes); there is no sync_effective_state.
        sent = service.driver._virtual_output.sent
        organ_service.trigger_general(first.general_id)
        assert wait_until(lambda: len(sent) >= 1)
        assert sent == [[0x9D, 1, 100]]
        organ_service.set_voice_enabled(voices["C"].voice_id, True)
        wait_until(lambda: False, timeout=0.05)
        assert sent == [[0x9D, 1, 100]]
        assert voices["C"].enabled
        assert not voices["C"].is_enabled

        organ_service.trigger_general(second.general_id)
        assert wait_until(lambda: len(sent) >= 3)
        assert service.driver._virtual_output.sent[-2:] == [
            [0x8D, 0, 0],
            [0x9D, 2, 100],
        ]

        organ_service.trigger_general(second.general_id)
        assert wait_until(lambda: len(sent) >= 5)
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
        and item.mode == "all"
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

    # Task 10: host mirrors and host-side changes go through the engine.
    rtmidi = FakeRtMidi(["ORGANizer-Input", "ORGANizer-Output"])
    service = MidiService(organ_service, rtmidi_module=rtmidi)
    try:
        service.driver.start()
        sent = service.driver._virtual_output.sent
        organ_service.trigger_general(general.general_id)
        assert wait_until(lambda: len(sent) >= 4)

        assert voices["B"].enabled
        assert not voices["A"].enabled
        assert not voices["C"].enabled
        assert couplers[0].enabled
        assert not couplers[12].enabled

        for message in sent.copy():
            rtmidi.fire_port("ORGANizer-Input", message)
        wait_until(lambda: False, timeout=0.1)

        assert voices["B"].enabled
        assert not voices["A"].enabled
        assert not voices["C"].enabled
        assert couplers[0].enabled
        assert not couplers[12].enabled

        rtmidi.fire_port("ORGANizer-Input", [0x9D, voices["A"].midi_note, 100])
        assert wait_until(lambda: voices["A"].enabled)
        assert voices["A"].is_enabled

        organ_service.trigger_general(general.general_id)
        assert voices["A"].enabled
        assert voices["A"].is_enabled
        assert voices["B"].enabled
        assert not voices["C"].is_enabled
        assert couplers[0].is_enabled
        assert not couplers[12].is_enabled
    finally:
        service.shutdown()


# -- Task 8: Tremolo in Generals ---------------------------------------------


def test_general_stores_and_applies_tremolo_states_exclusively(tmp_path):
    from organizer.models import midi_control_id

    path = tmp_path / "organizer.json"
    service = OrganService(path)
    great = service.add_keyboard("Great", "Manual", "great")
    swell = service.add_keyboard("Swell", "Manual", "swell")
    first = service.create_general("First")
    second = service.create_general("Second")
    assert first.tremolo_states == {great.object_id: False, swell.object_id: False}
    service.set_general_tremolo_state(first.general_id, great.object_id, True)
    service.set_general_tremolo_state(second.general_id, swell.object_id, True)
    with pytest.raises(ValueError):
        service.set_general_tremolo_state(first.general_id, "missing", True)
    service.set_tremolo_enabled(swell.object_id, True)  # hand register
    notified = []
    service.add_tremolo_listener(notified.append)
    tremolos = service.state.tremolos

    def effective():
        return {k for k, t in tremolos.items() if t.is_enabled}

    service.trigger_general(first.general_id)
    assert effective() == {great.object_id}
    assert sorted(notified) == sorted(
        [midi_control_id("tremolo", great.object_id),
         midi_control_id("tremolo", swell.object_id)]
    )
    # A hand toggle under a General is model-only: nothing is sent.
    notified.clear()
    service.set_tremolo_enabled(great.object_id, True)
    assert notified == []
    assert service.tremolo_enabled(great.object_id)

    service.trigger_general(second.general_id)  # replaces the first
    assert effective() == {swell.object_id}
    service.trigger_general(second.general_id)  # off: hand registers again
    assert effective() == {great.object_id, swell.object_id}
    assert all(t.general_enabled is None for t in tremolos.values())

    restored = OrganService(path)
    restored_first = next(
        g for g in restored.state.generals if g.general_id == first.general_id
    )
    assert restored_first.tremolo_states == {
        great.object_id: True,
        swell.object_id: False,
    }


def test_generals_matrix_has_a_tremolo_row_per_keyboard(tmp_path):
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QLabel

    from organizer.ui.widgets.generals_matrix import GeneralsMatrix

    QApplication.instance() or QApplication([])
    service = OrganService(tmp_path / "organizer.json")
    great = service.add_keyboard("Great", "Manual", "great")
    swell = service.add_keyboard("Swell", "Manual", "swell")
    general = service.create_general("Tutti")
    service.set_general_tremolo_state(general.general_id, swell.object_id, True)
    matrix = GeneralsMatrix()
    matrix.render(
        [], [], [], [general], set(), set(), None,
        tremolos=[(great.object_id, "Great"), (swell.object_id, "Swell")],
    )
    texts = [label.text() for label in matrix.findChildren(QLabel)]
    assert "Tremolo" in texts
    assert not matrix.cell(general.general_id, "tremolo", great.object_id).isChecked()
    cell = matrix.cell(general.general_id, "tremolo", swell.object_id)
    assert cell.isChecked()
    emitted = []
    matrix.route_state_changed.connect(lambda *args: emitted.append(args))
    cell.setChecked(False)
    assert emitted == [(general.general_id, "tremolo", swell.object_id, False)]


def test_generals_matrix_route_rows_alternate_stripes(tmp_path):
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QLabel

    from organizer.models import Voice
    from organizer.ui.widgets.generals_matrix import GeneralsMatrix

    QApplication.instance() or QApplication([])
    service = OrganService(tmp_path / "organizer.json")
    general = service.create_general("Tutti")
    matrix = GeneralsMatrix()
    voices = [Voice(1, "One"), Voice(2, "Two"), Voice(3, "Three")]
    matrix.render([("Great", voices)], [], [], [general], set(), set(), None)
    cells = [matrix.cell(general.general_id, "voice", v.voice_id).parentWidget()
             for v in voices]
    assert [c.property("stripe") for c in cells] == ["odd", "even", "odd"]
    labels = [l for l in matrix.findChildren(QLabel) if l.property("stripe")]
    assert [l.property("stripe") for l in labels] == ["odd", "even", "odd"]
