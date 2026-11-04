from PySide6.QtWidgets import QWidget

from organizer.ui.dialogs.messages import confirm


def confirm_delete(parent: QWidget, object_name: str, object_type: str) -> bool:
    return confirm(
        parent,
        "Confirm removal",
        f'Remove {object_type} "{object_name}"?',
        destructive=True,
    )
