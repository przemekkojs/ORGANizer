"""The second Console window, mixed into MainWindow."""

from __future__ import annotations

from PySide6.QtCore import QTimer

from organizer.ui.console_window import ConsoleWindow
from organizer.ui.widgets.console_view import ConsoleView


class SecondConsole:
    second_console: ConsoleWindow | None = None
    _console_refresh_pending = False

    def restore_second_console(self) -> None:
        """At start: open the window again if it was open at exit."""
        if self._ui_settings_or_default().second_console.get("open"):
            self.second_console_action.setChecked(True)

    def _set_second_console(self, enabled: bool) -> None:
        if enabled == (self.second_console is not None):
            return
        if enabled:
            window = ConsoleWindow(ConsoleView(self, side=1))
            window.setWindowIcon(self.windowIcon())
            window.closed.connect(self._second_console_closed)
            self.second_console = window
            window.view.rebuild()
            window.show_as(self._ui_settings_or_default().second_console)
            self._save_second_console(True)
            self._console_refresh()  # the main window gives up its other half
        else:
            self.second_console.close()

    def _second_console_closed(self) -> None:
        """Closed by the user or the menu: the whole console comes back."""
        if self.second_console is None:
            return
        self._save_second_console(False)
        self._drop_second_console()
        self.second_console_action.setChecked(False)
        self._console_refresh()

    def _shutdown_second_console(self) -> None:
        """The application closes: it stays open for the next start."""
        if self.second_console is None:
            return
        self._save_second_console(True)
        window = self.second_console
        self._drop_second_console()
        window.close()

    def _drop_second_console(self) -> None:
        self.second_console.deleteLater()
        self.second_console = None

    def _save_second_console(self, is_open: bool) -> None:
        self._ui_settings_or_default().save_second_console(
            {**self.second_console.state(), "open": is_open})

    def _schedule_console_refresh(self) -> None:
        """A register changed without a Console refresh (another tab): update
        both windows once, after the current action."""
        if self.second_console is None or self._console_refresh_pending:
            return
        self._console_refresh_pending = True
        QTimer.singleShot(0, self, self._run_console_refresh)

    def _run_console_refresh(self) -> None:
        self._console_refresh_pending = False
        self._console_refresh()
