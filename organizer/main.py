# LOG: import logging
import sys
import time
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from organizer.services.host_default import resolve_external_host
from organizer.ui.main_window import MainWindow
from organizer.ui.theming.bootstrap import install_theme
from organizer.ui.splash import SplashWindow
from organizer.ui.theming.settings import UiSettings

SPLASH_MIN_SECONDS = 2.0


# LOG: def configure_logging() -> None:
# LOG:     """Send log records, including the MIDI traffic log, to the terminal."""
# LOG:     if logging.getLogger().handlers:
# LOG:         return
# LOG:     logging.basicConfig(
# LOG:         level=logging.INFO,
# LOG:         format="%(asctime)s.%(msecs)03d %(levelname)s %(name)s %(message)s",
# LOG:         datefmt="%H:%M:%S",
# LOG:     )


def dismiss_splash_on_engine_start(sound_service, splash) -> None:
    """The engine's progress popup takes over from the splash."""
    sound_service.status_changed.connect(
        lambda status: splash.dismiss() if status == "starting" else None
    )


def main() -> int:
    # LOG: configure_logging()
    application = QApplication(sys.argv)
    application.setApplicationName("ORGANizer")
    application.setOrganizationName("ORGANizer")
    settings = UiSettings()
    # Before anything writes to the configuration folder.
    resolve_external_host(settings, Path.home() / ".organizer")
    install_theme(application, settings)  # before any widget is created
    splash = SplashWindow()
    splash.show_centered()
    started = time.monotonic()
    window = MainWindow(ui_settings=settings)
    window.show()
    window.restore_second_console()
    dismiss_splash_on_engine_start(window.sound_service, splash)
    remaining_ms = max(0, int((SPLASH_MIN_SECONDS - (time.monotonic() - started)) * 1000))
    QTimer.singleShot(remaining_ms, splash.dismiss)
    QTimer.singleShot(remaining_ms + 200, window.offer_setup_wizard)
    return application.exec()


if __name__ == "__main__":
    raise SystemExit(main())
