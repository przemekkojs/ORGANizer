import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from organizer.ui.widgets.centered_status_bar import CenteredStatusBar


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _label(bar):
    return bar.findChild(QLabel, "status-message")


def test_message_is_centred_and_reverts_to_the_idle_text(app):
    bar = CenteredStatusBar()
    bar.set_idle_text("MIDI: 1 connected; 2 available | Idle")
    assert _label(bar).text() == "MIDI: 1 connected; 2 available | Idle"
    bar.showMessage("x", 50)
    label = _label(bar)
    assert label.text() == "x"
    assert bar.currentMessage() == "x"
    assert label.alignment() & Qt.AlignmentFlag.AlignHCenter
    QTest.qWait(120)
    assert label.text() == "MIDI: 1 connected; 2 available | Idle"
    assert bar.currentMessage() == ""


def test_message_without_timeout_stays_until_cleared(app):
    bar = CenteredStatusBar()
    bar.set_idle_text("idle")
    bar.showMessage("kept")
    QTest.qWait(60)
    assert _label(bar).text() == "kept"
    bar.clearMessage()
    assert _label(bar).text() == "idle"
    assert bar.currentMessage() == ""


def test_idle_text_change_does_not_hide_a_shown_message(app):
    bar = CenteredStatusBar()
    bar.showMessage("shown")
    bar.set_idle_text("new idle")
    assert _label(bar).text() == "shown"
    bar.clearMessage()
    assert _label(bar).text() == "new idle"


def test_bar_is_one_thin_line_without_a_size_grip(app):
    bar = CenteredStatusBar()
    assert not bar.isSizeGripEnabled()
    assert bar.height() <= 28 and bar.maximumHeight() <= 28
