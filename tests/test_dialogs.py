"""Custom dialogs: structure, semantics, silence, rounded corners."""
import os
import re
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QMainWindow  # noqa: E402

import organizer  # noqa: E402
from organizer.ui.dialogs import messages  # noqa: E402
from organizer.ui.dialogs.base_dialog import BaseDialog  # noqa: E402
from organizer.ui.dialogs.message_dialogs import (  # noqa: E402
    ConfirmationDialog,
    ErrorDialog,
    InputDialog,
    MessageDialog,
)
from organizer.ui.theming.manager import ThemeManager  # noqa: E402

PACKAGE = Path(organizer.__file__).parent


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def themed(app):
    manager = ThemeManager()
    manager.apply(app)
    yield manager
    app.setStyleSheet("")


def _exec_with(monkeypatch, action):
    """Replace the modal event loop: run ``action(dialog)`` then report result."""

    def fake_exec(self):
        action(self)
        return self.result()

    monkeypatch.setattr(BaseDialog, "exec", fake_exec)


# ---- BaseDialog -----------------------------------------------------------

def test_base_dialog_is_frameless_translucent_and_modal(app, themed):
    dialog = BaseDialog("Title")
    flags = dialog.windowFlags()
    assert flags & Qt.WindowType.FramelessWindowHint
    assert dialog.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    assert dialog.isModal()
    assert dialog.title_label.text() == "Title"
    assert dialog.windowTitle() == "Title"
    assert dialog.findChild(type(dialog.surface), "dialog-surface") is dialog.surface


def test_base_dialog_can_be_non_modal(app, themed):
    dialog = BaseDialog("Title", modal=False)
    dialog.show()
    assert not dialog.isModal()
    dialog.close()


def test_close_button_rejects_and_is_accessible(app, themed):
    dialog = BaseDialog("Title")
    assert dialog.close_button.accessibleName() == "Close"
    assert not dialog.close_button.icon().isNull()
    dialog.show()
    dialog.close_button.click()
    assert dialog.result() == QDialog.DialogCode.Rejected


def test_escape_rejects(app, themed):
    dialog = BaseDialog("Title")
    dialog.show()
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    assert dialog.result() == QDialog.DialogCode.Rejected


def test_dialog_has_rounded_translucent_corners(app, themed):
    dialog = BaseDialog("Title")
    dialog.content_layout.addWidget(__import__("PySide6.QtWidgets", fromlist=["QLabel"]).QLabel("x"))
    dialog.resize(320, 160)
    dialog.show()
    app.processEvents()
    image = dialog.grab().toImage()
    assert image.pixelColor(0, 0).alpha() == 0  # outside the 12px radius
    centre = image.pixelColor(image.width() // 2, image.height() // 2)
    assert centre.alpha() == 255
    assert "radius" in themed.stylesheet() and "12px" in themed.stylesheet()
    dialog.close()


def test_dialog_centres_on_parent(app, themed):
    parent = QMainWindow()
    parent.resize(800, 600)
    parent.move(100, 100)
    parent.show()
    dialog = MessageDialog("info", "T", "Message", parent)
    dialog.show()
    app.processEvents()
    assert abs(dialog.geometry().center().x() - parent.geometry().center().x()) <= 2
    assert abs(dialog.geometry().center().y() - parent.geometry().center().y()) <= 2
    dialog.close()
    parent.close()


def test_dialog_restyles_on_theme_change(app, themed):
    dialog = MessageDialog("info", "T", "Message")
    before = dialog.icon_label.pixmap().toImage()
    themed.set_theme("light")
    after = dialog.icon_label.pixmap().toImage()
    assert before != after


# ---- MessageDialog --------------------------------------------------------

@pytest.mark.parametrize(
    "kind,icon",
    [
        ("info", "dialog-info"),
        ("warning", "dialog-warning"),
        ("error", "dialog-error"),
        ("success", "dialog-success"),
    ],
)
def test_message_dialog_kinds_use_own_icon(app, themed, kind, icon):
    dialog = MessageDialog(kind, "Title", "Body text", description="More")
    assert dialog.icon_name == icon
    assert not dialog.icon_label.pixmap().isNull()
    assert dialog.message_label.text() == "Body text"
    assert dialog.description_label.text() == "More"
    assert dialog.ok_button.property("role") == "confirm"
    assert dialog.ok_button.isDefault()
    dialog.ok_button.click()
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_message_dialog_accepts_information_alias(app, themed):
    assert MessageDialog("information", "T", "m").kind == "info"


def test_message_dialog_unknown_kind_falls_back_to_info(app, themed):
    assert MessageDialog("weird", "T", "m").kind == "info"


def test_error_dialog_shows_details(app, themed):
    dialog = ErrorDialog("Title", "Failed", details="Traceback...")
    assert dialog.kind == "error"
    assert dialog.details_label.text() == "Traceback..."
    assert ErrorDialog("T", "m").details_label is None


# ---- ConfirmationDialog ---------------------------------------------------

def test_confirmation_confirm_and_cancel(app, themed):
    confirm = ConfirmationDialog("Sure?", "Do it?", description="It is final")
    assert confirm.confirm_button.property("role") == "confirm"
    assert confirm.description_label.text() == "It is final"
    assert confirm.confirm_button.isDefault()
    confirm.confirm_button.click()
    assert confirm.result() == QDialog.DialogCode.Accepted
    cancel = ConfirmationDialog("Sure?", "Do it?")
    cancel.cancel_button.click()
    assert cancel.result() == QDialog.DialogCode.Rejected


def test_destructive_confirmation_defaults_to_cancel(app, themed):
    dialog = ConfirmationDialog("Remove", "Remove x?", destructive=True)
    assert dialog.confirm_button.property("role") == "destructive"
    assert dialog.cancel_button.isDefault()
    assert not dialog.confirm_button.isDefault()
    assert dialog.confirm_button.text() == "Remove"
    dialog.cancel_button.click()
    assert dialog.result() == QDialog.DialogCode.Rejected


def test_confirmation_without_description_has_no_description_label(app, themed):
    assert ConfirmationDialog("T", "m").description_label is None


def test_confirmation_buttons_have_icons(app, themed):
    dialog = ConfirmationDialog("T", "m")
    assert not dialog.confirm_button.icon().isNull()
    assert not dialog.cancel_button.icon().isNull()


def test_enter_triggers_default_button(app, themed):
    dialog = ConfirmationDialog("T", "m")
    dialog.show()
    QTest.keyClick(dialog, Qt.Key.Key_Return)
    assert dialog.result() == QDialog.DialogCode.Accepted


# ---- InputDialog ----------------------------------------------------------

def test_input_dialog_text_mode(app, themed):
    dialog = InputDialog("Rename", "Name:", text="Old")
    assert dialog.input.text() == "Old"
    dialog.input.setText("New")
    dialog.ok_button.click()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.value() == "New"


def test_input_dialog_allows_empty_like_qinputdialog(app, themed):
    dialog = InputDialog("Rename", "Name:")
    dialog.ok_button.click()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.value() == ""


def test_input_dialog_item_mode(app, themed):
    dialog = InputDialog("Pick", "Voice:", items=["A", "B", "C"], current=1)
    assert dialog.input.currentText() == "B"
    dialog.input.setCurrentIndex(2)
    dialog.ok_button.click()
    assert dialog.value() == "C"


def test_input_dialog_validator_blocks_accept(app, themed):
    dialog = InputDialog(
        "Name", "Name:", validator=lambda text: None if text else "Required"
    )
    dialog.ok_button.click()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.error_label.text() == "Required"
    dialog.input.setText("x")
    dialog.ok_button.click()
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_input_dialog_cancel(app, themed):
    dialog = InputDialog("Name", "Name:", text="x")
    dialog.cancel_button.click()
    assert dialog.result() == QDialog.DialogCode.Rejected


# ---- facade preserves old semantics --------------------------------------

def test_facade_confirm_returns_bool(app, themed, monkeypatch):
    _exec_with(monkeypatch, lambda d: d.confirm_button.click())
    assert messages.confirm(None, "T", "m") is True
    _exec_with(monkeypatch, lambda d: d.cancel_button.click())
    assert messages.confirm(None, "T", "m") is False
    _exec_with(monkeypatch, lambda d: d.close_button.click())
    assert messages.confirm(None, "T", "m", destructive=True) is False


def test_facade_ask_text_returns_text_and_flag(app, themed, monkeypatch):
    def accept(dialog):
        dialog.input.setText("Hello")
        dialog.ok_button.click()

    _exec_with(monkeypatch, accept)
    assert messages.ask_text(None, "T", "Label:") == ("Hello", True)
    _exec_with(monkeypatch, lambda d: d.cancel_button.click())
    text, accepted = messages.ask_text(None, "T", "Label:", "keep")
    assert accepted is False


def test_facade_ask_item(app, themed, monkeypatch):
    def accept(dialog):
        dialog.input.setCurrentIndex(1)
        dialog.ok_button.click()

    _exec_with(monkeypatch, accept)
    assert messages.ask_item(None, "T", "L", ["a", "b"]) == ("b", True)


def test_facade_show_helpers_run_dialog(app, themed, monkeypatch):
    seen = []
    _exec_with(monkeypatch, lambda d: seen.append((type(d).__name__, d.kind)))
    messages.show_message(None, "T", "m", "success")
    messages.show_warning(None, "T", "m")
    messages.show_error(None, "T", "m", details="d")
    assert seen == [
        ("MessageDialog", "success"),
        ("MessageDialog", "warning"),
        ("ErrorDialog", "error"),
    ]


def test_confirm_delete_wrapper_keeps_signature(app, themed, monkeypatch):
    from organizer.ui.dialogs.confirm_delete_dialog import confirm_delete

    _exec_with(monkeypatch, lambda d: d.confirm_button.click())
    assert confirm_delete(None, "Great", "keyboard") is True
    _exec_with(monkeypatch, lambda d: d.cancel_button.click())
    assert confirm_delete(None, "Great", "keyboard") is False


# ---- silence --------------------------------------------------------------

def test_dialogs_never_beep(app, themed, monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("system sound requested")

    monkeypatch.setattr(QApplication, "beep", boom)
    for dialog in (
        MessageDialog("error", "T", "m"),
        MessageDialog("warning", "T", "m"),
        ErrorDialog("T", "m"),
        ConfirmationDialog("T", "m", destructive=True),
        InputDialog("T", "L", validator=lambda t: "bad"),
    ):
        dialog.show()
        app.processEvents()
        dialog.close()
    dialog = InputDialog("T", "L", validator=lambda t: "bad")
    dialog.ok_button.click()


FORBIDDEN = re.compile(
    r"QMessageBox|QInputDialog|\.beep\(|winsound|MessageBeep|QSoundEffect|"
    r"QMediaPlayer|QtMultimedia|QSound\b"
)


def test_source_has_no_native_message_boxes_or_sound_apis():
    offenders = []
    for path in PACKAGE.rglob("*.py"):
        for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
            if FORBIDDEN.search(line):
                offenders.append(f"{path.relative_to(PACKAGE)}:{number}: {line.strip()}")
    assert not offenders, "\n".join(offenders)
