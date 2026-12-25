"""The single entry point for user-facing prompts.

All application code shows messages, confirmations and text prompts through
these helpers (never through native OS message boxes), so dialogs are themed
and silent. Return values mirror the Qt helpers they replace.
"""

from __future__ import annotations

from typing import Callable, Collection, Sequence

from PySide6.QtWidgets import QDialog, QWidget

from organizer.ui.dialogs.message_dialogs import (
    ConfirmationDialog,
    ErrorDialog,
    InputDialog,
    MessageDialog,
)

APP_TITLE = "ORGANizer"


def show_message(
    parent: QWidget | None,
    title: str,
    text: str,
    kind: str = "info",
    *,
    description: str | None = None,
) -> None:
    MessageDialog(kind, title, text, parent, description=description).exec()


def show_warning(parent: QWidget | None, title: str, text: str) -> None:
    show_message(parent, title, text, "warning")


def show_success(parent: QWidget | None, title: str, text: str) -> None:
    show_message(parent, title, text, "success")


def show_error(
    parent: QWidget | None,
    title: str,
    text: str,
    *,
    details: str | None = None,
) -> None:
    ErrorDialog(title, text, parent, details=details).exec()


def confirm(
    parent: QWidget | None,
    title: str,
    text: str,
    *,
    description: str | None = None,
    destructive: bool = False,
    confirm_text: str | None = None,
    cancel_text: str = "Cancel",
    default_cancel: bool | None = None,
) -> bool:
    """True only when the user confirms (Cancel/close/Esc -> False)."""
    dialog = ConfirmationDialog(
        title, text, parent,
        description=description, destructive=destructive,
        confirm_text=confirm_text, cancel_text=cancel_text,
        default_cancel=default_cancel,
    )
    return dialog.exec() == QDialog.DialogCode.Accepted


def ask_text(
    parent: QWidget | None,
    title: str,
    label: str,
    text: str = "",
    *,
    validator: Callable[[str], str | None] | None = None,
) -> tuple[str, bool]:
    """``(text, accepted)`` like the native text prompt (text kept on cancel)."""
    dialog = InputDialog(title, label, parent, text=text, validator=validator)
    accepted = dialog.exec() == QDialog.DialogCode.Accepted
    return dialog.value(), accepted


def ask_item(
    parent: QWidget | None,
    title: str,
    label: str,
    items: Sequence[str],
    current: int = 0,
    disabled: Collection[int] = (),
) -> tuple[str, bool]:
    """``(selected item, accepted)`` like the native item prompt."""
    dialog = InputDialog(title, label, parent, items=items, current=current,
                         disabled=disabled)
    accepted = dialog.exec() == QDialog.DialogCode.Accepted
    return dialog.value(), accepted
