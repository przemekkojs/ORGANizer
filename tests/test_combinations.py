from types import SimpleNamespace

import pytest

from organizer.services.midi_service import MidiService
from organizer.services.organ_service import OrganService
from organizer.ui.main_window import MainWindow
from tests.fakes import FakeRtMidi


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

    restored = OrganService(path)
    preset = restored.combination_states(5)

    assert restored.state.selected_combination == 2345
    assert preset.voice_states == {voice.voice_id: True}
    assert preset.coupler_states[coupler.key] is True
    assert restored.combination_states(9999).voice_states == {
        voice.voice_id: False
    }


def test_combination_trigger_sends_only_changed_note_states(tmp_path):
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
    midi_service = MidiService(
        organ_service, rtmidi_module=FakeRtMidi(["ORGANizer"])
    )
    window = SimpleNamespace(
        organ_service=organ_service,
        midi_service=midi_service,
        _sync_combination_toggles=lambda _voices, _couplers: None,
    )

    try:
        midi_service.driver.start()
        for _ in range(2):
            MainWindow._apply_combination_states(
                window,
                {voice.voice_id: False},
                {coupler.key: False},
            )

        assert midi_service.driver._virtual_output.sent == [
            [0x8D, voice.voice_id, 0],
            [0x8B, coupler.midi_note, 0],
        ]
        assert not voice.is_enabled
        assert not coupler.is_enabled
    finally:
        midi_service.shutdown()


def test_failed_combination_output_does_not_change_voice_state(tmp_path):
    organ_service = OrganService(tmp_path / "organizer.json")
    keyboard = organ_service.add_keyboard("Great", "Manual", "great")
    voice = organ_service.add_voice(keyboard.object_id, "Principal")
    organ_service.set_voice_enabled(voice.voice_id, True)

    def fail_send(_voice_id, _enabled):
        raise RuntimeError("MIDI output failed")

    window = SimpleNamespace(
        organ_service=organ_service,
        midi_service=SimpleNamespace(
            send_voice_state_and_wait=fail_send
        ),
        _sync_combination_toggles=lambda _voices, _couplers: None,
    )

    with pytest.raises(RuntimeError, match="MIDI output failed"):
        MainWindow._apply_combination_states(
            window, {voice.voice_id: False}, {}
        )

    assert voice.is_enabled
