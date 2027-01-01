"""The window buttons and meters live in the menu bar, so it must be in the
window: macOS (and some Linux desktops) would move it to the system's bar."""
from PySide6.QtWidgets import QApplication, QMenuBar

from organizer.ui.main_window import MainWindow


def test_the_menu_bar_stays_in_the_window(monkeypatch):
    QApplication.instance() or QApplication([])
    asked = []
    monkeypatch.setattr(QMenuBar, "setNativeMenuBar",
                        lambda self, native: asked.append(native))
    window = MainWindow()
    try:
        assert asked == [False]
    finally:
        window.close()
