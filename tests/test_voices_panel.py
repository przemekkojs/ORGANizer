from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QLabel, QPushButton, QSlider, QWidget

from organizer.models import VoiceType
from organizer.ui.widgets.console_toggle import GroupSwitchTile
from tests.test_cancelers_ui import _build, _close


def _rows(window):
    return [window._voice_row(k, v) for k in window.organ_service.state.keyboards
            for v in window.organ_service.voices_for_keyboard(k.object_id)]


def test_voice_row_has_only_toggle_edit_remove(tmp_path):
    _app, organ, midi, window, great, *_ = _build(tmp_path)
    try:
        for vt in VoiceType:
            organ.add_voice(great.object_id, f"V-{vt.name}", vt, "8")
        for row in _rows(window):
            assert len(row.findChildren(QCheckBox)) == 1
            assert {b.text() for b in row.findChildren(QPushButton)} == {"Edit", "Remove"}
            texts = {c.text() for c in row.findChildren(QCheckBox)}
            assert not texts & {"Crescendo", "General", "Reed cancelled", "Mixture cancelled"}
    finally:
        _close(window, midi)


def test_cancellation_still_silences_voice_in_model_and_console(tmp_path):
    _app, organ, midi, window, great, _s, reed, *_ = _build(tmp_path)
    try:
        reed.enabled = True
        organ.set_canceler("reed", great.object_id, True)
        assert reed.cancelled and not reed.is_enabled
        window._render_all()
        assert reed.cancelled and not reed.is_enabled
        # The Registers row no longer shows it, but the Console does: the
        # drawn toggle stays on and its Reed lamp is lit.
        window.tab_widget.setCurrentWidget(window.console_page)
        toggle = window._console_voice_toggles[reed.voice_id][0]
        assert toggle.isChecked()
        assert toggle.indicators.reed.isChecked()
        assert not toggle.indicators.mixture.isChecked()
        organ.set_canceler("reed", great.object_id, False)
        window._console_refresh()
        assert reed.is_enabled
        assert not toggle.indicators.reed.isChecked()
    finally:
        window.tab_widget.setCurrentIndex(0)
        _close(window, midi)


def test_registers_group_voices_into_fonds_and_anches_sections(tmp_path):
    _app, organ, midi, window, great, *_ = _build(tmp_path)
    try:
        organ.add_voice(great.object_id, "Oboe", VoiceType.REED, "8", anches=True)
        window._render_all()
        from PySide6.QtCore import QCoreApplication, QEvent

        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        group = window.findChild(QWidget, f"voices-group-{great.object_id}")
        assert group is not None
        fonds = group.findChild(QWidget, "voices-section-fonds")
        anches = group.findChild(QWidget, "voices-section-anches")
        assert fonds is not None and anches is not None
        assert fonds.findChild(QLabel, "voices-section-title").text() == "Fonds"
        assert anches.findChild(QLabel, "voices-section-title").text() == "Anches"
        fonds_texts = {c.text() for c in fonds.findChildren(QCheckBox)}
        anches_texts = {c.text() for c in anches.findChildren(QCheckBox)}
        assert any("Flöte" in t for t in fonds_texts)
        assert any("Trompete" in t for t in fonds_texts)
        assert len(anches_texts) == 1 and "Oboe" in next(iter(anches_texts))
    finally:
        _close(window, midi)


def test_switch_tiles_are_30x30_letters_and_four_fit_two_voice_columns(tmp_path):
    _app, organ, midi, window, great, *_ = _build(tmp_path)
    try:
        row = window._canceler_row(great.object_id, "Great")
        tiles = row.findChildren(GroupSwitchTile)
        assert [t.text() for t in tiles] == ["R", "M", "A", "F"]
        assert all(t.width() == 30 and t.height() == 30 for t in tiles)
        assert all(t.minimumSize() == t.maximumSize() for t in tiles)
        two_columns = 2 * 90 + 4  # two minimum voice tiles and the Console gap
        assert row.sizeHint().width() <= two_columns
    finally:
        _close(window, midi)


def test_coupler_blocks_follow_console_keyboard_order(tmp_path):
    _app, organ, midi, window, great, *_ = _build(tmp_path)
    try:
        ids = [k.object_id for k in organ.state.keyboards]
        organ.move_console_keyboard(ids[-1], -len(ids))
        window._render_all()
        from PySide6.QtCore import QCoreApplication, QEvent
        from PySide6.QtWidgets import QGroupBox

        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        names = [
            g.objectName() for g in window.coupler_body.parentWidget()
            .findChildren(QGroupBox) if g.objectName().startswith("coupler-group-")
        ]
        assert names == [f"coupler-group-{i}" for i in organ.console_keyboard_order()]
        assert names[0] == f"coupler-group-{ids[-1]}"
    finally:
        _close(window, midi)


def test_registers_show_accessoires_with_tremolo_for_every_keyboard(tmp_path):
    _app, organ, midi, window, great, swell, *_ = _build(tmp_path)
    try:
        empty = organ.add_keyboard("Positif", "Manual", "positif")
        window._render_all()
        from PySide6.QtCore import QCoreApplication, QEvent

        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        for keyboard in (great, swell, empty):
            group = window.findChild(QWidget, f"voices-group-{keyboard.object_id}")
            section = group.findChild(QWidget, "voices-section-accessoires")
            assert section is not None, keyboard.name
            assert section.findChild(QLabel, "voices-section-title").text() == "Accessoires"
            toggle = section.findChild(QCheckBox, f"tremolo-{keyboard.object_id}")
            assert toggle is not None and toggle.text() == "Tremolo"
            assert not toggle.isChecked()
            # It is the last section of the keyboard's Registers.
            sections = [
                w.objectName() for w in group.findChildren(QWidget)
                if w.objectName().startswith("voices-section-")
                and w.parentWidget() is group
            ]
            assert sections[-1] == "voices-section-accessoires"

        toggle = window.findChild(QCheckBox, f"tremolo-{empty.object_id}")
        toggle.click()
        assert organ.tremolo_enabled(empty.object_id)
        organ.set_tremolo_enabled(empty.object_id, False)
        window._sync_tremolo_toggles(empty.object_id)
        assert not toggle.isChecked()
        assert window._tremolo_toggles[empty.object_id] == [toggle]
    finally:
        _close(window, midi)


def test_tremolo_toggle_is_midi_assignable(tmp_path):
    from PySide6.QtCore import Qt

    from organizer.models import midi_control_id

    _app, organ, midi, window, great, *_ = _build(tmp_path)
    try:
        opened = []
        window._tremolo_menu = lambda keyboard_id, _position: opened.append(keyboard_id)
        window._render_all()
        toggle = window._tremolo_toggles[great.object_id][0]
        assert toggle.contextMenuPolicy() == Qt.ContextMenuPolicy.CustomContextMenu
        toggle.customContextMenuRequested.emit(toggle.rect().center())
        assert opened == [great.object_id]
        assert "Assign MIDI..." in window._tremolo_menu_actions(great.object_id)
        del window._tremolo_menu
        picked = []
        window._open_midi_assignment = lambda cid, name: picked.append((cid, name))
        window._run_tremolo_menu_action(great.object_id, "Assign MIDI...")
        assert picked == [
            (midi_control_id("tremolo", great.object_id), "Great: Tremolo")
        ]
    finally:
        _close(window, midi)


def _sliders(window, voice_id):
    from PySide6.QtCore import QCoreApplication, QEvent

    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    return window.findChildren(QSlider, f"voice-width-{voice_id}")


def test_voice_row_has_a_width_slider_that_sets_the_width(tmp_path, monkeypatch):
    _app, organ, midi, window, _great, _s, reed, *_ = _build(tmp_path)
    try:
        organ.set_voice_width(reed.voice_id, -20)
        window._render_all()
        slider, = _sliders(window, reed.voice_id)
        assert (slider.minimum(), slider.maximum(), slider.value()) == (-100, 100, -20)
        value = slider.parent().findChild(QLabel, "voice-width-value")
        assert value.text() == "-20"
        synced = []
        monkeypatch.setattr(window.sound_service, "sync", lambda: synced.append(True))
        window.reset_render_stats()
        slider.setValue(60)
        assert reed.width == 60 and value.text() == "60" and synced
        assert not window.render_stats
    finally:
        _close(window, midi)


def test_width_sliders_of_a_shared_voice_stay_in_step(tmp_path):
    _app, organ, midi, window, _great, swell, reed, *_ = _build(tmp_path)
    try:
        organ.assign_voice(swell.object_id, reed.voice_id)
        window._render_all()
        first, second = _sliders(window, reed.voice_id)
        first.setValue(45)
        assert second.value() == 45
        assert second.parent().findChild(QLabel, "voice-width-value").text() == "45"
        QTest.mouseDClick(second, Qt.MouseButton.LeftButton)
        assert (first.value(), second.value(), reed.width) == (0, 0, 0)
    finally:
        _close(window, midi)


def test_width_slider_ignores_the_wheel(tmp_path):
    _app, organ, midi, window, _great, _s, reed, *_ = _build(tmp_path)
    try:
        slider, = _sliders(window, reed.voice_id)
        event = QWheelEvent(
            QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, 120),
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase, False)
        slider.wheelEvent(event)
        assert slider.value() == 0 and not event.isAccepted()
    finally:
        _close(window, midi)
