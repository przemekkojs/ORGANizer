"""Message, error, confirmation and input dialogs built on :class:`BaseDialog`."""

from __future__ import annotations

from typing import Callable, Collection, Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from organizer.ui.dialogs.base_dialog import BaseDialog
from organizer.ui.theming.manager import current_theme_manager
from organizer.ui.widgets.safe_inputs import SafeComboBox, disable_item

# kind -> (icon file stem, theme color role of the icon)
_KINDS = {
    "info": ("dialog-info", "info"),
    "warning": ("dialog-warning", "warning"),
    "error": ("dialog-error", "error"),
    "success": ("dialog-success", "success"),
}
_ALIASES = {"information": "info", "warn": "warning", "critical": "error"}
_ICON_SIZE = 32


def _label(text: str, name: str, parent: QWidget | None = None) -> QLabel:
    label = QLabel(text, parent)
    label.setObjectName(name)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    label.setMaximumWidth(480)
    return label


class MessageDialog(BaseDialog):
    """Information / warning / error / success message with an OK button."""

    def __init__(
        self,
        kind: str,
        title: str,
        message: str,
        parent: QWidget | None = None,
        *,
        description: str | None = None,
        details: str | None = None,
        modal: bool = True,
    ) -> None:
        super().__init__(title, parent, modal=modal)
        kind = _ALIASES.get(kind, kind)
        self.kind = kind if kind in _KINDS else "info"
        self.icon_name = _KINDS[self.kind][0]

        row = QHBoxLayout()
        row.setSpacing(16)
        self.icon_label = QLabel(self.surface)
        self.icon_label.setObjectName("dialog-icon")
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.icon_label.setAccessibleName(f"{self.kind} icon")
        row.addWidget(self.icon_label)
        text = QVBoxLayout()
        text.setSpacing(6)
        self.message_label = _label(message, "dialog-message", self.surface)
        text.addWidget(self.message_label)
        self.description_label = None
        if description:
            self.description_label = _label(description, "dialog-description", self.surface)
            text.addWidget(self.description_label)
        self.details_label = None
        if details:
            self.details_label = _label(details, "dialog-details", self.surface)
            text.addWidget(self.details_label)
        row.addLayout(text, 1)
        self.content_layout.addLayout(row)

        self.ok_button = self.add_button(
            "OK", "confirm", "action-confirm", QDialog.DialogCode.Accepted, default=True
        )
        self.ok_button.setFocus()
        self._refresh_icon()

    def _refresh_icon(self) -> None:
        manager = current_theme_manager()
        self.icon_label.setPixmap(manager.pixmap(self.icon_name, _KINDS[self.kind][1], _ICON_SIZE))

    def _on_theme_changed(self, _name: str = "") -> None:
        super()._on_theme_changed(_name)
        if hasattr(self, "icon_label"):
            self._refresh_icon()


class ErrorDialog(MessageDialog):
    """Error message with optional technical details."""

    def __init__(
        self,
        title: str,
        message: str,
        parent: QWidget | None = None,
        *,
        description: str | None = None,
        details: str | None = None,
        modal: bool = True,
    ) -> None:
        super().__init__(
            "error", title, message, parent,
            description=description, details=details, modal=modal,
        )


class ConfirmationDialog(BaseDialog):
    """Confirm / cancel prompt; ``destructive`` uses the error-toned button.

    Destructive prompts (and ``default_cancel=True``) focus Cancel so a stray
    Enter never confirms.
    """

    def __init__(
        self,
        title: str,
        message: str,
        parent: QWidget | None = None,
        *,
        description: str | None = None,
        destructive: bool = False,
        confirm_text: str | None = None,
        cancel_text: str = "Cancel",
        default_cancel: bool | None = None,
        modal: bool = True,
    ) -> None:
        super().__init__(title, parent, modal=modal)
        self.destructive = destructive
        default_cancel = destructive if default_cancel is None else default_cancel
        self.message_label = _label(message, "dialog-message", self.surface)
        self.content_layout.addWidget(self.message_label)
        self.description_label = None
        if description:
            self.description_label = _label(description, "dialog-description", self.surface)
            self.content_layout.addWidget(self.description_label)
        self.cancel_button = self.add_button(
            cancel_text, "default", "action-cancel",
            QDialog.DialogCode.Rejected, default=default_cancel,
        )
        self.confirm_button = self.add_button(
            confirm_text or ("Remove" if destructive else "OK"),
            "destructive" if destructive else "confirm",
            "action-delete" if destructive else "action-confirm",
            QDialog.DialogCode.Accepted,
            default=not default_cancel,
        )
        (self.cancel_button if default_cancel else self.confirm_button).setFocus()


class InputDialog(BaseDialog):
    """Text entry, or choice from ``items`` when given.

    Like the native input dialog it accepts an empty value; pass ``validator``
    (text -> error message or None) to keep the dialog open until valid.
    """

    def __init__(
        self,
        title: str,
        label: str,
        parent: QWidget | None = None,
        *,
        text: str = "",
        items: Sequence[str] | None = None,
        current: int = 0,
        disabled: Collection[int] = (),
        validator: Callable[[str], str | None] | None = None,
        modal: bool = True,
    ) -> None:
        super().__init__(title, parent, modal=modal)
        self._validator = validator
        self.prompt_label = _label(label, "dialog-message", self.surface)
        self.content_layout.addWidget(self.prompt_label)
        if items is not None:
            combo = SafeComboBox(self.surface)
            combo.addItems(list(items))
            if 0 <= current < len(items):
                combo.setCurrentIndex(current)
            for index in disabled:
                disable_item(combo, index)
            self.input: QLineEdit | QComboBox = combo
        else:
            edit = QLineEdit(text, self.surface)
            edit.selectAll()
            self.input = edit
        self.input.setObjectName("dialog-input")
        self.input.setAccessibleName(label)
        self.prompt_label.setBuddy(self.input)
        self.content_layout.addWidget(self.input)
        self.error_label = _label("", "dialog-error", self.surface)
        self.error_label.setVisible(False)
        self.content_layout.addWidget(self.error_label)

        self.cancel_button = self.add_button(
            "Cancel", "default", "action-cancel", QDialog.DialogCode.Rejected
        )
        self.ok_button = self.add_button("OK", "confirm", "action-confirm", None, default=True)
        self.ok_button.clicked.connect(self._try_accept)
        self.input.setFocus()

    def value(self) -> str:
        return self.input.currentText() if isinstance(self.input, QComboBox) else self.input.text()

    def _try_accept(self) -> None:
        if self._validator is not None:
            problem = self._validator(self.value())
            if problem:
                self.error_label.setText(problem)
                self.error_label.setVisible(True)
                self.input.setProperty("invalid", True)
                self.input.style().unpolish(self.input)
                self.input.style().polish(self.input)
                return
        self.accept()
