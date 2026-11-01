import sys

from PySide6.QtWidgets import QApplication

from organizer.ui.main_window import MainWindow


def main() -> int:
    application = QApplication(sys.argv)
    application.setApplicationName("ORGANizer")
    application.setOrganizationName("ORGANizer")
    window = MainWindow()
    window.show()
    return application.exec()


if __name__ == "__main__":
    raise SystemExit(main())
