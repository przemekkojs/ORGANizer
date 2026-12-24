"""Sample voice dialog: release limit, per-key voicing, key selection from MIDI."""
import os
import threading
from dataclasses import replace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QCheckBox, QDialog, QDoubleSpinBox, QSlider, QTableWidget,
)

from organizer.models.sample_ref import SampleVoiceRef  # noqa: E402
from organizer.ui.dialogs.sample_voice_dialog import SampleVoiceDialog  # noqa: E402
from tests.qt_support import dispose_window  # noqa: E402
from tests.sound.conftest import mini_library  # noqa: E402,F401
from tests.test_engine_panel import _make  # noqa: E402


@pytest.fixture(autouse=True)
def app():
    return QApplication.instance() or QApplication([])


class Notes:
    """Stands in for ``MidiDriver.add_virtual_note_listener``."""

    def __init__(self):
        self.listeners = []

    def add(self, listener):
        self.listeners.append(listener)

        def remove():
            if listener in self.listeners:
                self.listeners.remove(listener)

        return remove

    def play(self, note, on=True):
        """From another thread, like the MIDI input thread."""
        def run():
            for listener in list(self.listeners):
                listener(1, note, on)

        thread = threading.Thread(target=run)
        thread.start()
        thread.join()


def _refs(library):
    return sorted(library.library.voices()[0], key=lambda r: r.name.lower())


def _current(voice, **kw):
    return SampleVoiceRef(voice.voice_id, voice.rel_path, **kw)


def _dialog(library, current=None, notes=None):
    return SampleVoiceDialog(library.library.root, current,
                             note_listener=notes.add if notes else None)


def _keys(dialog):
    return dialog.findChild(QTableWidget, "sample-voice-keys")


def _limited(dialog):
    return dialog.findChild(QCheckBox, "sample-release-limited")


def _slider(dialog):
    return dialog.findChild(QSlider, "sample-release-ms")


def _spins(dialog, note):
    table, row = _keys(dialog), dialog.key_notes().index(note)
    volume, cents = table.cellWidget(row, 1), table.cellWidget(row, 2)
    assert isinstance(volume, QDoubleSpinBox) and isinstance(cents, QDoubleSpinBox)
    return volume, cents


def _pick(dialog, voice):
    for row in range(dialog.voice_list.count()):
        data = dialog.voice_list.item(row).data(0x0100)  # UserRole
        if data is not None and data.rel_path == voice.rel_path:
            dialog.voice_list.setCurrentRow(row)
            return
    raise AssertionError(voice.rel_path)


def _selected(dialog):
    rows = _keys(dialog).selectionModel().selectedRows()
    return [dialog.key_notes()[index.row()] for index in rows]


def test_values_round_trip(mini_library):
    voice = _refs(mini_library)[0]
    current = _current(voice, volume_db=-3.0, cents=4.0, release_ms=400,
                       notes=((48, -2.5, 7.0), (60, 1.25, 0.0)))
    dialog = _dialog(mini_library, current)
    assert _limited(dialog).isChecked() and _slider(dialog).value() == 400
    assert [s.value() for s in _spins(dialog, 48)] == [-2.5, 7.0]
    assert dialog.result_ref() == current


def test_edits_reach_the_result(mini_library):
    voice = _refs(mini_library)[0]
    dialog = _dialog(mini_library, _current(voice))
    _limited(dialog).setChecked(True)
    _slider(dialog).setValue(120)
    note = dialog.key_notes()[2]
    volume, cents = _spins(dialog, note)
    volume.setValue(3.5)
    cents.setValue(-12.0)
    ref = dialog.result_ref()
    assert ref.release_ms == 120
    assert ref.notes == ((note, 3.5, -12.0),)


def test_full_release_is_none(mini_library):
    voice = _refs(mini_library)[0]
    dialog = _dialog(mini_library, _current(voice))
    assert not _limited(dialog).isChecked() and not _slider(dialog).isEnabled()
    assert dialog.release_value.text() == "Full"
    assert dialog.result_ref().release_ms is None
    _limited(dialog).setChecked(True)
    assert _slider(dialog).isEnabled()
    assert dialog.release_value.text() == f"{_slider(dialog).value()} ms"
    _limited(dialog).setChecked(False)
    assert dialog.result_ref().release_ms is None


def test_limits(mini_library):
    dialog = _dialog(mini_library, _current(_refs(mini_library)[0]))
    assert (_slider(dialog).minimum(), _slider(dialog).maximum()) == (50, 3000)
    volume, cents = _spins(dialog, dialog.key_notes()[0])
    assert (volume.minimum(), volume.maximum()) == (-20.0, 10.0)
    assert (cents.minimum(), cents.maximum()) == (-50.0, 50.0)


def test_rows_are_the_compass_plus_stored_notes(mini_library):
    voice = _refs(mini_library)[0]
    stored = mini_library.library.load_voice(voice.rel_path)
    low, high = stored.compass
    keys = {key.key for key in stored.keys}
    expected = sorted(keys | set(range(low, high + 1)) | {3, 120})
    dialog = _dialog(mini_library, _current(voice, notes=((3, 1.0, 0.0), (120, 0.0, 2.0))))
    assert dialog.key_notes() == expected
    assert dialog.result_ref().notes == ((3, 1.0, 0.0), (120, 0.0, 2.0))


def test_unknown_compass_gives_the_default_rows(tmp_path):
    dialog = SampleVoiceDialog(tmp_path / "nope", SampleVoiceRef("x", "imp/x.voice"))
    assert dialog.key_notes() == list(range(36, 97))
    assert _keys(dialog).isEnabled()


def test_no_voice_disables_the_keys(mini_library):
    dialog = _dialog(mini_library)
    assert not _keys(dialog).isEnabled()
    dialog.voice_list.setCurrentRow(1)
    assert _keys(dialog).isEnabled()


def test_zeroed_row_is_not_stored(mini_library):
    voice = _refs(mini_library)[0]
    dialog = _dialog(mini_library, _current(voice, notes=((48, -2.0, 7.0),)))
    volume, cents = _spins(dialog, 48)
    volume.setValue(0.0)
    assert dialog.result_ref().notes == ((48, 0.0, 7.0),)
    cents.setValue(0.0)
    assert dialog.result_ref().notes == ()


def test_key_offsets_follow_the_library_voice(mini_library):
    first, second = _refs(mini_library)[:2]
    dialog = _dialog(mini_library, _current(first, release_ms=200, notes=((3, -2.0, 0.0),)))
    note = dialog.key_notes()[1]
    _spins(dialog, note)[0].setValue(1.0)
    _pick(dialog, second)
    other = dialog.result_ref()
    assert other.rel_path == second.rel_path and other.notes == ()
    assert other.release_ms == 200  # a setting of the register, like volume
    there = dialog.key_notes()[0]
    assert 3 not in dialog.key_notes()
    _spins(dialog, there)[1].setValue(5.0)
    _pick(dialog, first)
    assert dialog.result_ref().notes == ((3, -2.0, 0.0), (note, 1.0, 0.0))
    assert _spins(dialog, note)[0].value() == 1.0
    _pick(dialog, second)
    assert dialog.result_ref().notes == ((there, 0.0, 5.0),)
    dialog.voice_list.setCurrentRow(0)
    assert dialog.result_ref() is None


def test_offsets_survive_a_changed_voice_id(mini_library):
    voice = _refs(mini_library)[0]
    current = replace(_current(voice, notes=((48, -2.0, 0.0),)), library_voice_id="old-id")
    ref = _dialog(mini_library, current).result_ref()
    assert ref.library_voice_id == voice.voice_id and ref.notes == current.notes


def test_select_key_selects_the_row(mini_library):
    dialog = _dialog(mini_library, _current(_refs(mini_library)[0]))
    note = dialog.key_notes()[3]
    dialog.select_key(note)
    assert _selected(dialog) == [note]
    dialog.select_key(1)  # no row: ignored
    assert _selected(dialog) == [note]


def test_a_played_note_selects_the_row_on_the_ui_thread(mini_library, app):
    notes = Notes()
    dialog = _dialog(mini_library, _current(_refs(mini_library)[0]), notes)
    assert len(notes.listeners) == 1
    first, second = dialog.key_notes()[3:5]
    notes.play(first)
    assert _selected(dialog) == []  # queued, not applied on the MIDI thread
    app.processEvents()
    assert _selected(dialog) == [first]
    notes.play(second, on=False)
    app.processEvents()
    assert _selected(dialog) == [first]


@pytest.mark.parametrize("close", ["accept", "reject", "close", "escape"])
def test_the_listener_is_removed_on_close(mini_library, app, close):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    notes = Notes()
    dialog = _dialog(mini_library, _current(_refs(mini_library)[0]), notes)
    dialog.show()
    notes.play(dialog.key_notes()[3])  # still queued when the dialog closes
    if close == "escape":
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
    else:
        getattr(dialog, close)()
    assert notes.listeners == []
    app.processEvents()
    assert _selected(dialog) == []


def test_focused_spin_box_follows_the_played_key(mini_library, app):
    dialog = _dialog(mini_library, _current(_refs(mini_library)[0]))
    dialog.show()
    dialog.activateWindow()
    dialog.tabs.setCurrentIndex(1)
    app.processEvents()
    first, second = dialog.key_notes()[1:3]
    _spins(dialog, first)[1].setFocus()
    dialog.select_key(second)
    assert app.focusWidget() is _spins(dialog, second)[1]
    dialog.close()


def test_voices_panel_listens_only_while_open(tmp_path, monkeypatch):
    window, midi, _ = _make(tmp_path)
    try:
        window.organ_service.set_engine_mode("sampler")
        window.organ_service.add_keyboard("Great", "Manual", "great")
        keyboard = window.organ_service.state.keyboards[0]
        voice = window.organ_service.add_voice(keyboard.object_id, "Principal 8")
        driver = window.midi_service.driver
        before = len(driver._virtual_note_listeners)
        during = []

        def run(dialog):
            during.append(len(driver._virtual_note_listeners))
            return QDialog.DialogCode.Rejected  # leaves without done()

        monkeypatch.setattr(SampleVoiceDialog, "exec", run)
        window._choose_sample_voice(voice)
        assert during == [before + 1]
        assert len(driver._virtual_note_listeners) == before
    finally:
        dispose_window(window, midi)


@pytest.mark.parametrize("key", ["Key_Return", "Key_Enter"])
@pytest.mark.parametrize("which", ["key-volume", "key-cents", "volume", "cents"])
def test_enter_in_a_spin_box_commits_and_keeps_the_dialog_open(
        mini_library, app, which, key):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    dialog = _dialog(mini_library, _current(_refs(mini_library)[0]))
    dialog.show()
    dialog.activateWindow()
    note = dialog.key_notes()[1]
    if which.startswith("key-"):
        dialog.tabs.setCurrentIndex(1)
        spin = _spins(dialog, note)[0 if which == "key-volume" else 1]
    else:
        spin = getattr(dialog, which)
    app.processEvents()
    spin.setKeyboardTracking(False)  # only a commit sets the value
    spin.setFocus()
    spin.selectAll()
    QTest.keyClicks(spin, "3")
    QTest.keyClick(spin, getattr(Qt.Key, key))
    assert dialog.isVisible() and dialog.result() != QDialog.DialogCode.Accepted
    assert spin.value() == 3.0
    assert spin.lineEdit().selectedText() == spin.cleanText()
    dialog.close()


@pytest.mark.parametrize("target", ["ok", "list"])
def test_enter_elsewhere_still_accepts(mini_library, app, target):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QPushButton

    dialog = _dialog(mini_library, _current(_refs(mini_library)[0]))
    dialog.show()
    dialog.activateWindow()
    app.processEvents()
    ok = next(b for b in dialog.findChildren(QPushButton) if b.text() == "OK")
    widget = ok if target == "ok" else dialog.voice_list
    widget.setFocus()
    QTest.keyClick(widget, Qt.Key.Key_Return)
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_only_the_first_note_of_a_burst_selects(mini_library, app):
    """A super coupler reports the played key first, then the shifted copy."""
    notes, now = Notes(), [100.0]
    dialog = SampleVoiceDialog(
        mini_library.library.root, _current(_refs(mini_library)[0], notes=((48, 1.0, 0.0),
                                                                          (60, 1.0, 0.0))),
        note_listener=notes.add, clock=lambda: now[0])
    notes.play(48)
    now[0] += 0.001
    notes.play(60)
    app.processEvents()
    assert _selected(dialog) == [48]
    now[0] += 0.3
    notes.play(60)
    app.processEvents()
    assert _selected(dialog) == [60]


def test_double_click_returns_the_release_to_the_default(mini_library, app):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    dialog = _dialog(mini_library, _current(_refs(mini_library)[0], release_ms=2000))
    dialog.show()
    app.processEvents()
    QTest.mouseDClick(_slider(dialog), Qt.MouseButton.LeftButton)
    assert _slider(dialog).value() == 500
    assert dialog.result_ref().release_ms == 500
    dialog.close()


@pytest.mark.parametrize("code", ["Accepted", "Rejected"])
def test_voices_panel_deletes_the_dialog(tmp_path, monkeypatch, app, code):
    import shiboken6
    from PySide6.QtCore import QEvent

    window, midi, _ = _make(tmp_path)
    try:
        window.organ_service.set_engine_mode("sampler")
        window.organ_service.add_keyboard("Great", "Manual", "great")
        keyboard = window.organ_service.state.keyboards[0]
        voice = window.organ_service.add_voice(keyboard.object_id, "Principal 8")
        dialogs = []

        def run(dialog):
            dialogs.append(dialog)
            return getattr(QDialog.DialogCode, code)

        monkeypatch.setattr(SampleVoiceDialog, "exec", run)
        window._choose_sample_voice(voice)
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        assert not shiboken6.isValid(dialogs[0])
    finally:
        dispose_window(window, midi)
