"""Settings > Preferences: theme (live preview), button size and sample library."""

from __future__ import annotations

import edition
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QWidget,
)

from organizer.services.host_default import uses_external_host
from organizer.ui.console_sizes import ButtonSize
from organizer.ui.dialogs.base_dialog import BaseDialog
from organizer.ui.dialogs.busy_dialog import busy
from organizer.ui.theming.manager import ThemeManager
from organizer.ui.theming.settings import (
    MAX_MEMORY_LIMIT,
    MIN_MEMORY_LIMIT,
    UiSettings,
)
from organizer.ui.widgets.safe_inputs import SafeComboBox, SafeSpinBox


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
        self.theme_combo = SafeComboBox(self.surface)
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
        self.size_combo = SafeComboBox(self.surface)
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

        self.memory_limit_spin = None
        if edition.SAMPLER:
            limit_label = QLabel("Stop loading samples above this RAM usage", self.surface)
            limit_label.setObjectName("dialog-message")
            self.memory_limit_spin = SafeSpinBox(self.surface)
            self.memory_limit_spin.setObjectName("preferences-memory-limit")
            self.memory_limit_spin.setAccessibleName("RAM usage limit")
            self.memory_limit_spin.setRange(MIN_MEMORY_LIMIT, MAX_MEMORY_LIMIT)
            self.memory_limit_spin.setSuffix(" %")
            self.memory_limit_spin.setValue(settings.memory_limit_percent)
            limit_label.setBuddy(self.memory_limit_spin)
            self.content_layout.addWidget(limit_label)
            self.content_layout.addWidget(self.memory_limit_spin)

        library_label = QLabel("Sample library folder", self.surface)
        library_label.setObjectName("dialog-message")
        self.library_edit = QLineEdit(settings.library_path or "", self.surface)
        self.library_edit.setObjectName("preferences-library")
        self.library_edit.setAccessibleName("Sample library folder")
        self.library_edit.setPlaceholderText(str(settings.library_directory))
        self.library_browse = QPushButton("Browse...", self.surface)
        self.library_browse.setObjectName("preferences-library-browse")
        self.library_browse.clicked.connect(self._browse_library)
        library_label.setBuddy(self.library_edit)
        library_row = QHBoxLayout()
        library_row.addWidget(self.library_edit, 1)
        library_row.addWidget(self.library_browse)
        self.content_layout.addWidget(library_label)
        self.content_layout.addLayout(library_row)

        self.external_host_check = QCheckBox(
            "Use an external organ program (Hauptwerk, GrandOrgue)", self.surface)
        self.external_host_check.setObjectName("preferences-external-host")
        self.external_host_check.setChecked(uses_external_host(settings))
        self.external_host_check.setEnabled(edition.sound())
        self.content_layout.addWidget(self.external_host_check)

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
            with busy(self, "Changing theme..."):
                self._manager.set_theme(name)

    def _browse_library(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, "Sample library folder", self.library_edit.text())
        if chosen:
            self.library_edit.setText(chosen)

    def accept(self) -> None:
        # Save what is actually active (a broken theme falls back to Graphite).
        self._settings.save_theme(self._manager.theme_name)
        self._settings.save_register_button_size(self.size_combo.currentData())
        if edition.sound():
            self._settings.save_external_host(self.external_host_check.isChecked())
        limit = (self._settings.memory_limit_percent if self.memory_limit_spin is None
                 else self.memory_limit_spin.value())
        self._settings.save_sampler_preferences(
            limit, self.library_edit.text().strip())
        super().accept()

    def reject(self) -> None:
        if self._manager.theme_name != self._original:
            with busy(self, "Restoring theme..."):
                self._manager.set_theme(self._original)
        super().reject()
