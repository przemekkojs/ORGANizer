"""Keyboard options: rules, profile storage and the Keyboards card."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QCoreApplication, QEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QCheckBox, QComboBox  # noqa: E402

from organizer.models import OrganState  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from tests.fakes import wait_until  # noqa: E402
from tests.test_cancelers_ui import _build, _close  # noqa: E402


@pytest.fixture
def organ(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    service.add_keyboard("Great", "Manual", "a")
    return service, service.state.keyboards[0].object_id


def _keyboard(service):
    return service.state.keyboards[0]


def test_short_octave_and_no_cis_exclude_each_other(organ):
    service, kid = organ
    service.set_keyboard_options(kid, short_octave=True)
    service.set_keyboard_options(kid, no_cis=True)
    assert _keyboard(service).no_cis and not _keyboard(service).short_octave
    service.set_keyboard_options(kid, short_octave=True)
    assert _keyboard(service).short_octave and not _keyboard(service).no_cis


def test_inverted_needs_a_range_and_neither_option(organ):
    service, kid = organ
    with pytest.raises(ValueError):
        service.set_keyboard_options(kid, inverted=True)
    service.set_keyboard_options(kid, key_low=36, key_high=96)
    service.set_keyboard_options(kid, inverted=True)
    assert _keyboard(service).inverted
    service.set_keyboard_options(kid, no_cis=True)
    assert not _keyboard(service).inverted
    with pytest.raises(ValueError):
        service.set_keyboard_options(kid, inverted=True)
    service.set_keyboard_options(kid, no_cis=False, inverted=True)
    service.set_keyboard_options(kid, key_high=None)
    assert not _keyboard(service).inverted


def test_lowest_above_highest_is_swapped(organ):
    service, kid = organ
    service.set_keyboard_options(kid, key_low=96, key_high=36)
    assert (_keyboard(service).key_low, _keyboard(service).key_high) == (36, 96)
    service.set_keyboard_options(kid, key_low=100)
    assert (_keyboard(service).key_low, _keyboard(service).key_high) == (96, 100)


def test_storage(organ):
    service, kid = organ
    assert "key_low" not in service.state.to_dict()["keyboards"][0]
    assert "inverted" not in service.state.to_dict()["keyboards"][0]
    service.set_keyboard_options(kid, key_low=36, key_high=96, inverted=True)
    data = service.state.to_dict()
    loaded = OrganState.from_dict(data).keyboards[0]
    assert (loaded.key_low, loaded.key_high, loaded.inverted) == (36, 96, True)
    data["keyboards"][0].update(key_low="x", short_octave=1)
    loaded = OrganState.from_dict(data).keyboards[0]
    assert (loaded.key_low, loaded.short_octave, loaded.inverted) == (None, False, False)
    data["keyboards"][0].update(key_low=100, key_high=40)
    loaded = OrganState.from_dict(data).keyboards[0]
    assert (loaded.key_low, loaded.key_high) == (40, 100)


def _last(window, cls, name):
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    return window.findChildren(cls, name)[0]


def test_card_controls(tmp_path):
    _app, _organ, midi, window, great, *_ = _build(tmp_path)
    try:
        window._render_all()
        # Cards are re-rendered only while their tab is shown.
        window.tab_widget.setCurrentIndex(1)
        assert window._current_tab_key() == "Keyboards"
        assert not _last(window, QCheckBox, "keyboard-invert").isEnabled()
        _last(window, QComboBox, "keyboard-key-low").setCurrentIndex(96 + 1)
        _last(window, QComboBox, "keyboard-key-high").setCurrentIndex(36 + 1)
        assert (great.key_low, great.key_high) == (36, 96)
        assert _last(window, QCheckBox, "keyboard-invert").isEnabled()
        _last(window, QCheckBox, "keyboard-short-octave").setChecked(True)
        assert great.short_octave
        assert not _last(window, QCheckBox, "keyboard-invert").isEnabled()
    finally:
        _close(window, midi)


def test_range_scan_in_reverse_order(tmp_path, monkeypatch):
    _app, _organ, midi, window, great, *_ = _build(tmp_path)
    try:
        # The startup rescan must end: no scan starts while it runs.
        assert wait_until(lambda: (QTest.qWait(10), not midi.scanning)[1])
        monkeypatch.setattr(midi, "scan_for_note", lambda: True)
        window._scan_key_range(great)
        info = type("Info", (), {"device_id": great.device_id})()
        for note in (96, 36):
            midi.scan_result.emit("note scan", info, [0x90, note, 100])
        assert (great.key_low, great.key_high) == (36, 96)
    finally:
        _close(window, midi)
