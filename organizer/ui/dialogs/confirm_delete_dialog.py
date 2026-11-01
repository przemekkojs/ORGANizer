from PySide6.QtWidgets import QMessageBox, QWidget


def confirm_delete(parent: QWidget, object_name: str, object_type: str) -> bool:
    answer = QMessageBox.question(
        parent,
        "Confirm removal",
        f'Remove {object_type} "{object_name}"?',
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
        QMessageBox.StandardButton.Cancel,
    )
    return answer == QMessageBox.StandardButton.Yes
