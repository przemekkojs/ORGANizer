"""Console tab: the performance screen, hosted by MainWindow.

The widgets live in ``ui/widgets/console_view.py`` (``ConsoleView``).
"""

from __future__ import annotations

from PySide6.QtWidgets import QVBoxLayout

from organizer.ui.console_sizes import ButtonSize
from organizer.ui.widgets.console_view import ConsoleView


class _ViewAttribute:
    """A name of the main ``ConsoleView``, readable on the window."""

    def __set_name__(self, owner, name: str) -> None:
        self._name = name

    def __get__(self, window, owner=None):
        if window is None:
            return self
        return getattr(window._console_view, self._name)


class ConsolePanel:
    console_profile_label = _ViewAttribute()
    console_concert_button = _ViewAttribute()
    console_comb_number = _ViewAttribute()
    console_comb_active = _ViewAttribute()
    console_comb_set = _ViewAttribute()
    _console_scroll = _ViewAttribute()
    _console_built = _ViewAttribute()
    _console_plan = _ViewAttribute()
    _console_fingerprint_value = _ViewAttribute()
    _console_voice_toggles = _ViewAttribute()
    _console_coupler_toggles = _ViewAttribute()
    _console_canceler_toggles = _ViewAttribute()
    _console_tremolo_toggles = _ViewAttribute()
    _console_aux_toggles = _ViewAttribute()
    _console_voice_grids = _ViewAttribute()
    _console_coupler_blocks = _ViewAttribute()
    _console_group_counts = _ViewAttribute()
    _console_coupler_counts = _ViewAttribute()
    _console_general_count = _ViewAttribute()
    _console_general_buttons = _ViewAttribute()
    _console_hr_button = _ViewAttribute()
    _console_header_sliders = _ViewAttribute()
    _console_controller_views = _ViewAttribute()
    _console_crescendo_title_label = _ViewAttribute()
    _console_fixed_height = _ViewAttribute()
    _console_extra_rows = _ViewAttribute()
    # Actions and layout steps, run by the view.
    _console_build = _ViewAttribute()
    _console_fingerprint = _ViewAttribute()
    _console_update_states = _ViewAttribute()
    _console_apply_scale = _ViewAttribute()
    _console_update_combination_display = _ViewAttribute()
    _console_move_group = _ViewAttribute()
    _console_toggle_voice = _ViewAttribute()
    _console_toggle_tremolo = _ViewAttribute()
    _console_toggle_canceler = _ViewAttribute()
    _console_toggle_coupler = _ViewAttribute()
    _console_toggle_controller_active = _ViewAttribute()
    _console_hand_registration = _ViewAttribute()
    _console_trigger_general = _ViewAttribute()

    # ------------------------------------------------------------------ setup
    def _console_prepare(self) -> None:
        """Create the Console inside ``console_page``."""
        layout = QVBoxLayout(self.console_page)
        layout.setContentsMargins(0, 0, 0, 0)
        self._console_view = ConsoleView(self)
        layout.addWidget(self._console_view)

    def _console_show(self) -> None:
        self._console_build()

    def _console_size(self) -> ButtonSize:
        """Register button size from Preferences (Medium before any is saved)."""
        settings = getattr(self, "_ui_settings", None)
        return settings.register_button_size if settings else ButtonSize.MEDIUM

    def _apply_register_button_size(self) -> None:
        """Rebuild the Console after the size changed (the fingerprint carries it)."""
        self._console_refresh()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._console_active() and getattr(self, "_console_built", False):
            self._console_apply_scale()

    # --------------------------------------------------------------- refresh
    def _console_refresh(self, *_args) -> None:
        """Incremental update; structural changes rebuild the layout."""
        if self._console_active() and getattr(self, "_console_built", False):
            self._console_view.refresh_states()
        if self.second_console is not None:
            self.second_console.view.refresh_states()

    def _console_rebuild_all(self) -> None:
        self._console_view.rebuild()
        if self.second_console is not None:
            self.second_console.view.rebuild()
