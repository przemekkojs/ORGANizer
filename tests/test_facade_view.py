"""The facade on the Keyboards tab: live state, click, drag, lock."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from organizer.ui.theming.settings import UiSettings
from organizer.ui.widgets.facade_view import FacadeView
from tests.test_cancelers_ui import _build, _close

LEFT = Qt.MouseButton.LeftButton
NONE = Qt.KeyboardModifier.NoModifier


def _view(window) -> FacadeView:
    window._refresh()
    view = window._facade_view
    view.resize(900, 320)
    return view


def _centre(view, keyboard):
    section = next(s for s in view.sections()
                   if s.keyboard_id == keyboard.object_id)
    # Its left part is never covered by another section.
    return QPoint(int(section.x + 5), int(section.y + section.h / 2))


def _drag(view, start, end):
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication

    QTest.mousePress(view, LEFT, NONE, start)
    QApplication.sendEvent(view, QMouseEvent(
        QEvent.Type.MouseMove, QPointF(end), QPointF(view.mapToGlobal(end)),
        Qt.MouseButton.NoButton, LEFT, NONE))
    QTest.mouseRelease(view, LEFT, NONE, end)


def test_click_reports_the_keyboard(tmp_path):
    _app, organ, midi, window, great, *_ = _build(tmp_path)
    try:
        view = _view(window)
        clicked = []
        view.keyboard_clicked.connect(clicked.append)
        QTest.mouseClick(view, LEFT, NONE, _centre(view, great))
        assert clicked == [great.object_id]
    finally:
        _close(window, midi)


def test_dragging_moves_the_keyboard(tmp_path):
    _app, organ, midi, window, great, *_ = _build(tmp_path)
    try:
        view = _view(window)
        _drag(view, _centre(view, great), QPoint(850, 60))
        assert (great.position_lr, great.position_height) == ("right", "top")
        _drag(view, _centre(view, great), QPoint(450, 310))
        assert great.placement().depth == "positiv"
    finally:
        _close(window, midi)


def test_a_locked_instrument_is_not_moved(tmp_path):
    _app, organ, midi, window, great, *_ = _build(tmp_path)
    try:
        view = _view(window)
        organ.state.locked = True
        errors = []
        window._show_error = errors.append
        _drag(view, _centre(view, great), QPoint(850, 60))
        assert (great.position_lr, great.position_height) == (None, None)
        assert not errors
    finally:
        _close(window, midi)


def test_notes_light_the_section_only_while_shown(tmp_path):
    app, organ, midi, window, great, _swell, reed, *_ = _build(tmp_path)
    try:
        view = _view(window)
        organ.state.voices[reed.voice_id].enabled = True
        tabs = window.tab_widget
        tabs.setCurrentIndex(next(
            i for i in range(tabs.count()) if tabs.tabText(i) == "Keyboards"))
        window.show()
        app.processEvents()
        assert view._removers and view._timer.isActive()
        view._queue.put((False, great.channel, 60, True))
        view.tick()
        glowing, lit, _ = view.section_state(great.object_id)
        assert glowing and lit
        view.hide()
        assert view.section_state(great.object_id)[0] is False
        assert not view._timer.isActive() and not view._removers
    finally:
        _close(window, midi)


def test_collapse_is_remembered_in_the_widget(tmp_path):
    _app, organ, midi, window, *_ = _build(tmp_path)
    try:
        view = _view(window)
        window._toggle_facade()
        assert view.isHidden()
        window._render_all()
        assert window._facade_view is view and view.isHidden()
    finally:
        _close(window, midi)


def test_empty_and_pedal_only_instruments_draw(tmp_path):
    _app, organ, midi, window, great, swell, *_ = _build(tmp_path)
    try:
        view = _view(window)
        organ.remove_keyboard(great.object_id)
        organ.remove_keyboard(swell.object_id)
        assert not view.grab().isNull()
        organ.add_keyboard("Pedal", "Pedal", "pedal")
        window._render_all()
        assert not view.grab().isNull()
    finally:
        _close(window, midi)


def test_the_collapsed_state_is_saved(tmp_path):
    settings = UiSettings(tmp_path / "ui.json")
    assert not settings.facade_collapsed
    settings.save_facade_collapsed(True)
    assert UiSettings(tmp_path / "ui.json").facade_collapsed
