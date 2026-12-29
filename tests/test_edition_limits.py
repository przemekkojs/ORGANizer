"""An edition with fewer voices or less polyphony than the profile was made with."""
import json
import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication, QCheckBox, QPushButton, QLabel  # noqa: E402

import edition  # noqa: E402
from organizer.services import import_rules, instrument_builder  # noqa: E402
from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.services.sound_service import SoundService  # noqa: E402
from organizer.ui.main_window import MainWindow  # noqa: E402
from organizer.ui.panels.generals_panel import unavailable_register_ids  # noqa: E402
from sound.section import FIXED_VOICE_BASE  # noqa: E402
from sound.settings import SoundSettings, SoundSettingsStore  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402
from tests.qt_support import dispose_window  # noqa: E402


@pytest.fixture
def full_profile(tmp_path):
    """Four voices, all drawn, stored in a combination and a Crescendo stage."""
    path = tmp_path / "organizer.json"
    service = OrganService(path)
    service.create_empty_profile("Big")
    keyboard = service.add_keyboard("Great", "Manual", "great")
    voices = [service.add_voice(keyboard.object_id, f"Voice {n}") for n in range(4)]
    for voice in voices:
        service.set_voice_enabled(voice.voice_id, True)
    service.save_combination(1)
    stage = service.add_crescendo_stage()
    for voice in voices:
        service.set_crescendo_route(stage.stage_id, "voice", voice.voice_id, True)
    general = service.create_general("Tutti")
    for voice in voices:
        service.set_general_voice_state(general.general_id, voice.voice_id, True)
    service.save_profile()
    return SimpleNamespace(path=path, keyboard_id=keyboard.object_id,
                           ids=[v.voice_id for v in voices],
                           general_id=general.general_id, stage_id=stage.stage_id)


def _stored(service):
    data = service.profile_store.load_profile(service.active_profile_id)
    state = data["state"]
    return json.dumps({
        "voices": state["voices"],
        "generals": state["generals"],
        "slots": data["slots"],
        "combination_configs": data["combination_configs"],
        "crescendo_configs": data["crescendo_configs"],
    }, sort_keys=True)


def _resaved(profile):
    """What the full edition writes after loading and saving the profile."""
    service = OrganService(profile.path)
    service.save_profile()
    return _stored(service)


def _limited(monkeypatch, profile, limit=2):
    monkeypatch.setattr(edition, "MAX_VOICES", limit)
    service = OrganService(profile.path)
    voices = [service.state.voices[i] for i in profile.ids]
    return service, voices


def test_voices_past_the_limit_are_locked_and_kept(monkeypatch, full_profile):
    before = _resaved(full_profile)
    service, voices = _limited(monkeypatch, full_profile)
    assert [v.locked for v in voices] == [False, False, True, True]
    assert [v.is_enabled for v in voices] == [True, True, False, False]
    assert [v.enabled for v in voices] == [True] * 4
    service.save_profile()
    assert _stored(service) == before


def test_locked_voice_ignores_every_source(monkeypatch, full_profile):
    before = _resaved(full_profile)
    service, voices = _limited(monkeypatch, full_profile)
    locked = voices[3]
    control = f'voice:[{locked.voice_id}]'

    assert service.set_voice_enabled(locked.voice_id, False) is False
    assert service.set_voice_enabled_silently(locked.voice_id, False) is False
    service.set_midi_control_state(control, False)
    service.apply_midi_change(control, 0, external=True)
    service.apply_midi_change(control, 1, external=True)
    service.midi_change_timed_out(control, 1)
    service.trigger_general(full_profile.general_id)
    service.trigger_general(full_profile.general_id)
    preset = service.combination_states(1)
    service.set_combination_states(preset.voice_states, preset.coupler_states,
                                   preset.tremolo_states)
    service.panic_reset_registers()
    assert not locked.is_enabled
    assert locked.enabled is True and locked.crescendo_enabled is False
    service.save_profile()
    stored, original = json.loads(_stored(service)), json.loads(before)
    assert stored["voices"][2:] == original["voices"][2:]
    assert stored["generals"] == original["generals"]
    assert stored["slots"] == original["slots"]


def test_saving_a_combination_keeps_the_stored_state_of_a_locked_voice(
        monkeypatch, full_profile):
    service, voices = _limited(monkeypatch, full_profile)
    for voice in voices[:2]:
        service.set_voice_enabled(voice.voice_id, False)
    service.save_combination(1)
    states = service.combination_states(1).voice_states
    assert [states[i] for i in full_profile.ids] == [False, False, True, True]
    service.save_divisional(1, full_profile.keyboard_id, 0)
    service.save_combination(2)
    preset = service.state.combination_presets[2]
    assert not preset.voice_states.get(full_profile.ids[3], False)


def test_adding_a_voice_is_blocked(monkeypatch, full_profile):
    service, _ = _limited(monkeypatch, full_profile)
    with pytest.raises(ValueError, match="at most 2 voices"):
        service.add_voice(full_profile.keyboard_id, "Fifth")
    assert len(service.state.voices) == 4


def test_removing_a_voice_unlocks_the_next_one(monkeypatch, full_profile):
    service, voices = _limited(monkeypatch, full_profile)
    service.remove_voice(full_profile.keyboard_id, full_profile.ids[0])
    assert [v.locked for v in voices[1:]] == [False, False, True]


def test_locked_voices_are_unavailable(monkeypatch, full_profile):
    service, _ = _limited(monkeypatch, full_profile)
    unavailable, _couplers = unavailable_register_ids(service.state, True)
    assert unavailable == set(full_profile.ids[2:])


def test_interface_shows_the_limit(monkeypatch, full_profile):
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(edition, "MAX_VOICES", 2)
    organ = OrganService(full_profile.path)
    midi = MidiService(organ, rtmidi_module=FakeRtMidi(
        ["ORGANizer-Input", "ORGANizer-Output"]))
    window = MainWindow(organ, midi, device_lister=lambda: [])
    window._message_timer.stop()
    try:
        window._render_all()
        labels = [label.text() for label in window.findChildren(QLabel)]
        assert any("4 / 2 total" in text for text in labels)
        adds = [b for b in window.findChildren(QPushButton) if b.text() == "Add Voice"]
        assert adds and not any(b.isEnabled() for b in adds)
        toggles = {t.text(): t for t in window.findChildren(QCheckBox)
                   if "Voice " in t.text()}
        locked = [t for text, t in toggles.items() if "(Unavailable)" in text]
        assert len(locked) == 2
        assert not any(t.isEnabled() for t in locked)
        view = window._console_view
        view.rebuild() if hasattr(view, "rebuild") else None
        for index in range(window.tab_widget.count()):
            if window.tab_widget.tabText(index) == "Console":
                window.tab_widget.setCurrentIndex(index)
        lamps = window._console_voice_toggles
        assert [lamps[i][0].isEnabled() for i in full_profile.ids] == [
            True, True, False, False]
    finally:
        dispose_window(window, midi)


def test_import_and_instrument_plan_use_the_limit(monkeypatch):
    monkeypatch.setattr(edition, "MAX_VOICES", 2)
    rows = [SimpleNamespace(stop_id=n, keyboard_id=1) for n in range(3)]
    edits = {n: SimpleNamespace(selected=True) for n in range(3)}
    blockers = import_rules.create_blockers(SimpleNamespace(voices=rows), edits)
    assert any("a profile holds at most 2" in text for text in blockers)

    voice_rows = [SimpleNamespace(stop_id=n, keyboard_id=1, noise_role=None)
                  for n in range(3)]
    imported = [SimpleNamespace(stop_id=n, name=f"V{n}", voice_type="principal",
                                footage=None, anches=False, library_voice_id=str(n),
                                rel_path=str(n)) for n in range(3)]
    summary = SimpleNamespace(
        voices=voice_rows,
        keyboards=[SimpleNamespace(keyboard_id=1, name="Great", notes=(36, 37))])
    with pytest.raises(ValueError, match="at most 2 voices"):
        instrument_builder.build_instrument_plan(summary, SimpleNamespace(voices=imported))


class _Queue:
    def __init__(self):
        self.messages = []

    def put(self, message):
        self.messages.append(message)


def test_saved_polyphony_is_capped_not_rewritten(monkeypatch, tmp_path):
    monkeypatch.setattr(edition, "MAX_POLYPHONY", 256)
    store = SoundSettingsStore(tmp_path / "sound-engine.json")
    store.save(SoundSettings(max_polyphony=2048))
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(organ, rtmidi_module=FakeRtMidi([]))
    service = SoundService(organ, midi, settings_store=store,
                           process_factory=lambda settings: None)
    queue = _Queue()
    service._session = SimpleNamespace(queue=queue)
    changed = service.settings
    changed.master_volume = 0.25
    service.apply_settings(changed)
    sent = [m for m in queue.messages if type(m).__name__ == "SettingsChanged"]
    assert sent[-1].max_polyphony == 256
    assert store.load().max_polyphony == 2048
    service._session = None


def test_engine_tab_caps_polyphony(monkeypatch, tmp_path):
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(edition, "MAX_POLYPHONY", 256)
    SoundSettingsStore(tmp_path / "sound-engine.json").save(
        SoundSettings(max_polyphony=2048))
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(organ, rtmidi_module=FakeRtMidi(
        ["ORGANizer-Input", "ORGANizer-Output"]))
    window = MainWindow(organ, midi, device_lister=lambda: [])
    window._message_timer.stop()
    try:
        window._render_all()
        window._render_engine()
        assert window.engine_polyphony.maximum() == 256
        assert window.engine_polyphony.value() == 256
        window.engine_volume.setValue(20)
        assert window.sound_service.settings.max_polyphony == 2048
    finally:
        dispose_window(window, midi)


def test_locked_voices_never_reach_the_engine(monkeypatch, full_profile):
    """The engine refuses voices beyond the limit, so they are not even sent."""
    service, _ = _limited(monkeypatch, full_profile)
    midi = MidiService(service, rtmidi_module=FakeRtMidi([]))
    sound = SoundService(service, midi, process_factory=lambda settings: None)
    voices, keyboards = sound._snapshot()
    user = sorted(i for i in voices if i < FIXED_VOICE_BASE)
    assert user == full_profile.ids[:2]
    # the section's fixed voices do not count against the limit
    assert set(voices) - set(user) == set(service.state.fixed_voices)
    assert list(keyboards.keyboards[0][2]) == full_profile.ids[:2]
