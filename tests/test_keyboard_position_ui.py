"""The three position pickers on the Keyboards cards."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QComboBox, QLabel

from tests.test_cancelers_ui import _build, _close

AXES = {"lr": ("Left-right", ["Left", "Center", "Right"], "Center"),
        "height": ("Height", ["Bottom", "Middle", "Top"], "Middle"),
        "depth": ("Depth", ["Near", "Middle", "Far", "Positiv"], "Middle")}


def _combos(window, axis):
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    return window.findChildren(QComboBox, f"keyboard-position-{axis}")


def _items(combo):
    return [combo.itemText(i) for i in range(combo.count())]


@pytest.mark.parametrize("axis", AXES)
def test_each_card_shows_the_position(tmp_path, axis):
    _app, organ, midi, window, *_ = _build(tmp_path)
    try:
        organ.add_keyboard("Pedal", "Pedal", "pedal")
        window._render_all()
        label, items, default = AXES[axis]
        combos = _combos(window, axis)
        assert [_items(c) for c in combos] == [items] * 3
        pedal_default = "Bottom" if axis == "height" else default
        assert [c.currentText() for c in combos] == [default, default, pedal_default]
        assert label in {l.text() for l in combos[0].parent().findChildren(QLabel)}
    finally:
        _close(window, midi)


def test_choosing_an_item_moves_the_keyboard(tmp_path, monkeypatch):
    _app, organ, midi, window, great, *_ = _build(tmp_path)
    try:
        synced = []
        monkeypatch.setattr(window.sound_service, "sync", lambda: synced.append(True))
        window.reset_render_stats()
        _combos(window, "depth")[0].setCurrentIndex(2)
        assert great.placement().depth == "far" and synced
        assert not window.render_stats
    finally:
        _close(window, midi)


def test_positiv_disables_the_other_pickers_and_keeps_their_values(tmp_path):
    _app, organ, midi, window, great, *_ = _build(tmp_path)
    try:
        _combos(window, "lr")[0].setCurrentIndex(2)
        _combos(window, "height")[0].setCurrentIndex(2)
        depth = _combos(window, "depth")[0]
        depth.setCurrentIndex(depth.findData("positiv"))
        lr, height = _combos(window, "lr")[0], _combos(window, "height")[0]
        assert (lr.currentText(), height.currentText()) == ("Center", "Bottom")
        assert not lr.isEnabled() and not height.isEnabled()
        assert (great.position_lr, great.position_height) == ("right", "top")
        depth.setCurrentIndex(depth.findData("far"))
        assert lr.isEnabled() and height.isEnabled()
        assert (lr.currentText(), height.currentText()) == ("Right", "Top")
    finally:
        _close(window, midi)
