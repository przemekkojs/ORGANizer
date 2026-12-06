from types import SimpleNamespace

from organizer.models import MidiControlAssignment, midi_control_id
from organizer.services.midi_service import MidiService
from organizer.services.organ_service import OrganService
from organizer.ui.main_window import MainWindow
from tests.fakes import FakeRtMidi, wait_until


def test_combination_presets_persist_with_stable_object_ids(tmp_path):
    path = tmp_path / "organizer.json"
    service = OrganService(path)
    keyboard = service.add_keyboard("Great", "Manual", "great")
    voice = service.add_voice(keyboard.object_id, "Principal")
    coupler = next(
        item
        for item in service.state.couplers
        if item.source_id == keyboard.object_id
        and item.destination_id == keyboard.object_id
        and item.octave_shift == 0
    )
    service.set_voice_enabled(voice.voice_id, True)
    service.set_coupler(*coupler.key, True)
    service.save_combination(5)
    service.set_selected_combination(2345)
    service.flush()  # the selection is persisted deferred

    restored = OrganService(path)
    preset = restored.combination_states(5)

    assert restored.state.selected_combination == 2345
    assert preset.voice_states == {voice.voice_id: True}
    assert preset.coupler_states[coupler.key] is True
    assert restored.combination_states(9999).voice_states == {
        voice.voice_id: False
    }


def _combination_setup(tmp_path, ports):
    from tests.fakes import qt_app

    qt_app()
    organ_service = OrganService(tmp_path / "organizer.json")
    keyboard = organ_service.add_keyboard("Great", "Manual", "great")
    voice = organ_service.add_voice(keyboard.object_id, "Principal")
    coupler = next(
        item
        for item in organ_service.state.couplers
        if item.source_id == keyboard.object_id
        and item.destination_id == keyboard.object_id
        and item.octave_shift == 0
    )
    organ_service.set_voice_enabled(voice.voice_id, True)
    organ_service.set_coupler(*coupler.key, True)
    # Opt in to waiting for the host's mirror.
    organ_service.set_midi_assignment(
        midi_control_id("voice", voice.voice_id),
        MidiControlAssignment(14, voice.voice_id, None, host_confirms=True),
    )
    organ_service.set_midi_assignment(
        midi_control_id("coupler", *coupler.key),
        MidiControlAssignment(12, coupler.midi_note, None, host_confirms=True),
    )
    rtmidi = FakeRtMidi(ports)
    midi_service = MidiService(organ_service, rtmidi_module=rtmidi)
    window = SimpleNamespace(
        organ_service=organ_service,
        midi_service=midi_service,
        _sync_combination_toggles=lambda _voices, _couplers: None,
    )
    return organ_service, voice, coupler, rtmidi, midi_service, window


def test_combination_trigger_sends_only_changed_note_states(tmp_path):
    # Task 10: recall goes through the engine. Only differing controls are
    # requested, and each is applied when the host mirrors it.
    organ_service, voice, coupler, rtmidi, midi_service, window = (
        _combination_setup(tmp_path, ["ORGANizer-Input", "ORGANizer-Output"])
    )
    try:
        midi_service.driver.start()
        MainWindow._apply_combination_states(
            window,
            {voice.voice_id: False},
            {coupler.key: False},
        )
        output = midi_service.driver._virtual_output
        assert wait_until(lambda: len(output.sent) == 2)
        assert output.sent == [
            [0x8D, voice.voice_id, 0],
            [0x8B, coupler.midi_note, 0],
        ]
        assert voice.is_enabled and coupler.is_enabled  # not confirmed yet

        for message in output.sent:
            rtmidi.fire_port("ORGANizer-Input", message)
        assert wait_until(
            lambda: not voice.is_enabled and not coupler.is_enabled
        )

        MainWindow._apply_combination_states(
            window, {voice.voice_id: False}, {coupler.key: False}
        )
        wait_until(lambda: False, timeout=0.05)
        assert len(output.sent) == 2  # nothing differs: nothing is sent
    finally:
        midi_service.shutdown()


def test_failed_combination_output_does_not_change_voice_state(tmp_path):
    # Task 10: a missing Output port fails fast through the engine's error
    # callback; the model keeps its state.
    organ_service, voice, coupler, rtmidi, midi_service, window = (
        _combination_setup(tmp_path, ["ORGANizer-Input"])
    )
    errors = []
    midi_service.error_occurred.connect(errors.append)
    try:
        midi_service.driver.start()
        MainWindow._apply_combination_states(window, {voice.voice_id: False}, {})
        assert wait_until(lambda: errors)
        assert "ORGANizer-Output" in errors[0]
        assert voice.is_enabled
    finally:
        midi_service.shutdown()


# -- Task 8: Tremolo in combinations ---------------------------------------


def test_combination_saves_and_recalls_tremolo_overriding_crescendo(tmp_path):
    from organizer.services.combination_controller import CombinationController

    path = tmp_path / "organizer.json"
    service = OrganService(path)
    great = service.add_keyboard("Great", "Manual", "great")
    swell = service.add_keyboard("Swell", "Manual", "swell")
    service.set_tremolo_enabled(great.object_id, True)
    service.save_combination(7)
    assert service.combination_states(7).tremolo_states == {
        great.object_id: True,
        swell.object_id: False,
    }
    assert service.combination_states(8).tremolo_states == {
        great.object_id: False,
        swell.object_id: False,
    }

    # Crescendo turned the Swell tremolo on; the hand Great tremolo is off.
    service.set_tremolo_enabled(great.object_id, False)
    service.state.tremolos[swell.object_id].crescendo_enabled = True
    notified = []
    service.add_tremolo_listener(notified.append)
    hooks = []
    controller = CombinationController(service, lambda v, c: hooks.append((v, c)))
    controller.adjust(7, trigger=True)
    great_tremolo = service.state.tremolos[great.object_id]
    swell_tremolo = service.state.tremolos[swell.object_id]
    assert great_tremolo.enabled and great_tremolo.is_enabled
    # Recall applies the stored state exactly: Crescendo's part is cleared.
    assert not swell_tremolo.crescendo_enabled and not swell_tremolo.is_enabled
    assert sorted(notified) == sorted(
        [midi_control_id("tremolo", great.object_id),
         midi_control_id("tremolo", swell.object_id)]
    )
    assert len(hooks) == 1

    controller.reset()
    assert not great_tremolo.is_enabled

    restored = OrganService(path)
    assert restored.combination_states(7).tremolo_states[great.object_id] is True
