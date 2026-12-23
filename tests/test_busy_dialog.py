"""The "working..." popup around long UI-thread work, and the splash hand-off."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication, QProgressBar, QWidget  # noqa: E402

from organizer.main import dismiss_splash_on_engine_start  # noqa: E402
from organizer.ui.dialogs.busy_dialog import BusyDialog, busy  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def parent(app):
    widget = QWidget()
    widget.show()
    yield widget
    widget.close()


def _visible(parent):
    return [d for d in parent.findChildren(BusyDialog) if d.isVisible()]


def test_popup_is_shown_only_while_the_work_runs(parent):
    with busy(parent, "Changing theme..."):
        (dialog,) = _visible(parent)
        bar = dialog.findChild(QProgressBar, "busy-progress")
        assert (bar.minimum(), bar.maximum()) == (0, 0)  # endless bar
        dialog.reject()  # Esc does not dismiss it
        assert dialog.isVisible()
    assert not _visible(parent)


def test_popup_closes_when_the_work_raises(parent):
    with pytest.raises(RuntimeError):
        with busy(parent, "Working..."):
            raise RuntimeError("boom")
    assert not _visible(parent)


def test_nested_work_shows_one_popup(parent):
    with busy(parent, "Loading profile..."):
        with busy(parent, "Working..."):
            assert len(_visible(parent)) == 1
        assert len(_visible(parent)) == 1
    assert not _visible(parent)


def test_no_popup_for_a_hidden_window(app):
    widget = QWidget()
    with busy(widget, "Working..."):
        assert not widget.findChildren(BusyDialog)


class _Sound(QObject):
    status_changed = Signal(str)


class _Splash:
    dismissed = 0

    def dismiss(self):
        self.dismissed += 1


def test_splash_leaves_when_the_engine_starts(app):
    sound, splash = _Sound(), _Splash()
    dismiss_splash_on_engine_start(sound, splash)
    sound.status_changed.emit("stopped")
    assert splash.dismissed == 0
    sound.status_changed.emit("starting")
    assert splash.dismissed == 1
