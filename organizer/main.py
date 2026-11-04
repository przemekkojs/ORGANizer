import logging
import sys

from PySide6.QtWidgets import QApplication

from organizer.ui.main_window import MainWindow
from organizer.ui.theming.bootstrap import install_theme
from organizer.ui.theming.settings import UiSettings


def configure_logging() -> None:
    """Send log records, including the MIDI traffic log, to the terminal."""
    if logging.getLogger().handlers:
        return
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s.%(msecs)03d %(levelname)s %(name)s %(message)s",
        datefmt="%H:%M:%S",
    )


def main() -> int:
    configure_logging()
    application = QApplication(sys.argv)
    application.setApplicationName("ORGANizer")
    application.setOrganizationName("ORGANizer")
    settings = UiSettings()
    install_theme(application, settings)  # before any widget is created
    window = MainWindow(ui_settings=settings)
    window.show()
    return application.exec()


if __name__ == "__main__":
    raise SystemExit(main())
