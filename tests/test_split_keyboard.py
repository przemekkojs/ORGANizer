"""Split keyboard: rules, profile storage, engine message and the controls."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QCoreApplication, QEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QCheckBox, QComboBox  # noqa: E402

from organizer.models import OrganState  # noqa: E402
from organizer.models.voice_types import VoiceType  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from sound.protocol import KeyboardsChanged  # noqa: E402
from tests.fakes import wait_until  # noqa: E402
from tests.test_cancelers_ui import _build, _close  # noqa: E402
from tests.test_sound_service import Setup, wait_for  # noqa: E402


@pytest.fixture
def organ(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    keyboard = service.add_keyboard("Great", "Manual", "a")
    voice = service.add_voice(keyboard.object_id, "Principal")
    return service, keyboard, voice


def test_enabling_picks_the_default_key(organ):
    service, keyboard, _voice = organ
    service.set_keyboard_split(keyboard.object_id, enabled=True)
    assert (keyboard.split_enabled, keyboard.split_key) == (True, 61)


def test_split_key_stays_inside_the_compass(organ):
    service, keyboard, _voice = organ
    service.set_keyboard_options(keyboard.object_id, key_low=36, key_high=96)
    service.set_keyboard_split(keyboard.object_id, enabled=True, key=20)
    assert keyboard.split_key == 36
    service.set_keyboard_split(keyboard.object_id, key=120)
    assert keyboard.split_key == 96
    service.set_keyboard_options(keyboard.object_id, key_high=72)
    assert keyboard.split_key == 72


def test_voice_range_values(organ):
    service, keyboard, voice = organ
    service.set_voice_range(keyboard.object_id, voice.voice_id, "bass")
    assert keyboard.voice_ranges == {voice.voice_id: "bass"}
    with pytest.raises(ValueError):
        service.set_voice_range(keyboard.object_id, voice.voice_id, "tenor")
    service.set_voice_range(keyboard.object_id, voice.voice_id, "all")
    assert keyboard.voice_ranges == {}


def test_removing_a_voice_drops_its_range(organ):
    service, keyboard, voice = organ
    service.set_voice_range(keyboard.object_id, voice.voice_id, "discant")
    service.remove_voice(keyboard.object_id, voice.voice_id)
    assert keyboard.voice_ranges == {}


def test_storage(organ):
    service, keyboard, voice = organ
    plain = service.state.to_dict()["keyboards"][0]
    assert not {"split_enabled", "split_key", "voice_ranges"} & set(plain)
    service.set_keyboard_split(keyboard.object_id, enabled=True, key=55)
    service.set_voice_range(keyboard.object_id, voice.voice_id, "discant")
    data = service.state.to_dict()
    loaded = OrganState.from_dict(data).keyboards[0]
    assert (loaded.split_enabled, loaded.split_key, loaded.voice_ranges) == (
        True, 55, {voice.voice_id: "discant"})
    data["keyboards"][0].update(
        split_key="x", voice_ranges={str(voice.voice_id): "tenor"})
    loaded = OrganState.from_dict(data).keyboards[0]
    assert (loaded.split_key, loaded.voice_ranges) == (61, {})


def test_engine_gets_only_split_keyboards(tmp_path):
    setup = Setup(tmp_path)
    try:
        setup.run()
        kid = setup.great.object_id
        setup.organ.set_voice_range(kid, setup.v1.voice_id, "bass")
        setup.service.sync()
        setup.organ.set_keyboard_split(kid, enabled=True)
        setup.service.sync()
        assert wait_for(lambda: setup.process.messages(KeyboardsChanged))
        assert [m.splits for m in setup.process.messages(KeyboardsChanged)] == [
            ((kid, 61, ((setup.v1.voice_id, "bass"),)),)]
    finally:
        setup.service.shutdown()


def _all(window, cls, name):
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    return window.findChildren(cls, name)


def test_voice_picker_follows_the_split(tmp_path):
    _app, organ, midi, window, great, _swell, reed, *_ = _build(tmp_path)
    try:
        name = f"voice-range-{great.object_id}-{reed.voice_id}"
        show = window.tab_widget.setCurrentIndex
        show(2)
        assert window._current_tab_key() == "Registers"
        picker = _all(window, QComboBox, name)[0]
        assert picker.currentText() == "A" and not picker.isEnabled()

        show(1)
        _all(window, QCheckBox, "keyboard-split")[0].setChecked(True)
        show(2)
        picker = _all(window, QComboBox, name)[0]
        assert picker.isEnabled()
        picker.setCurrentIndex(picker.findText("B"))
        assert great.voice_ranges == {reed.voice_id: "bass"}

        show(1)
        _all(window, QCheckBox, "keyboard-split")[0].setChecked(False)
        show(2)
        picker = _all(window, QComboBox, name)[0]
        assert picker.currentText() == "A" and not picker.isEnabled()

        organ.set_keyboard_split(great.object_id, enabled=True)
        window._render_all()
        assert _all(window, QComboBox, name)[0].currentText() == "B"
    finally:
        _close(window, midi)


def test_split_key_scan(tmp_path, monkeypatch):
    _app, organ, midi, window, great, *_ = _build(tmp_path)
    try:
        # The startup rescan must end: no scan starts while it runs.
        assert wait_until(lambda: (QTest.qWait(10), not midi.scanning)[1])
        monkeypatch.setattr(midi, "scan_for_note", lambda: True)
        organ.set_keyboard_options(great.object_id, key_low=36, key_high=96)
        organ.set_keyboard_split(great.object_id, enabled=True)
        info = type("Info", (), {"device_id": great.device_id})()
        window._scan_split_key(great)
        midi.scan_result.emit("note scan", info, [0x90, 20, 100])  # outside
        assert great.split_key == 61
        window._scan_split_key(great)
        midi.scan_result.emit("note scan", info, [0x90, 55, 100])
        assert great.split_key == 55
    finally:
        _close(window, midi)
