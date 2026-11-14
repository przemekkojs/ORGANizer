"""Settings > Preferences: theme (live preview) and register button size."""

from __future__ import annotations

from PySide6.QtWidgets import QComboBox, QDialog, QLabel, QWidget

from organizer.ui.console_sizes import ButtonSize
from organizer.ui.dialogs.base_dialog import BaseDialog
from organizer.ui.theming.manager import ThemeManager
from organizer.ui.theming.settings import UiSettings


class PreferencesDialog(BaseDialog):
    """Pick the theme; it previews immediately and is saved only on OK.

    Cancel, the close button and Esc restore the theme that was active when
    the dialog opened.
    """

    def __init__(
        self,
        manager: ThemeManager,
        settings: UiSettings,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("Preferences", parent)
        self._manager = manager
        self._settings = settings
        self._original = manager.theme_name

        label = QLabel("Theme", self.surface)
        label.setObjectName("dialog-message")
        self.theme_combo = QComboBox(self.surface)
        self.theme_combo.setObjectName("preferences-theme")
        self.theme_combo.setAccessibleName("Theme")
        label.setBuddy(self.theme_combo)
        for name in manager.available_themes():
            self.theme_combo.addItem(name.replace("-", " ").replace("_", " ").title(), name)
        index = self.theme_combo.findData(self._original)
        if index >= 0:
            self.theme_combo.setCurrentIndex(index)
        self.theme_combo.currentIndexChanged.connect(self._preview)
        self.content_layout.addWidget(label)
        self.content_layout.addWidget(self.theme_combo)

        size_label = QLabel("Register button size", self.surface)
        size_label.setObjectName("dialog-message")
        self.size_combo = QComboBox(self.surface)
        self.size_combo.setObjectName("preferences-button-size")
        self.size_combo.setAccessibleName("Register button size")
        size_label.setBuddy(self.size_combo)
        for size in ButtonSize:
            self.size_combo.addItem(size.value.title(), size)
        self.size_combo.setCurrentIndex(
            max(self.size_combo.findData(settings.register_button_size), 0)
        )
        self.content_layout.addWidget(size_label)
        self.content_layout.addWidget(self.size_combo)

        self.cancel_button = self.add_button(
            "Cancel", "default", "action-cancel", QDialog.DialogCode.Rejected
        )
        self.ok_button = self.add_button(
            "OK", "confirm", "action-confirm", QDialog.DialogCode.Accepted, default=True
        )
        self.theme_combo.setFocus()

    def _preview(self, _index: int) -> None:
        name = self.theme_combo.currentData()
        if name:
            self._manager.set_theme(name)

    def accept(self) -> None:
        # Save what is actually active (a broken theme falls back to Graphite).
        self._settings.save_theme(self._manager.theme_name)
        self._settings.save_register_button_size(self.size_combo.currentData())
        super().accept()

    def reject(self) -> None:
        if self._manager.theme_name != self._original:
            self._manager.set_theme(self._original)
        super().reject()
