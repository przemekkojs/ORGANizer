"""Static About tab: application title, description and the GitHub link."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from organizer import __version__

APP_TITLE = "ORGANizer"
GITHUB_URL = "https://github.com/przemekkojs/ORGANizer"
DESCRIPTION = (
    "Lorem ipsum dolor sit amet, consectetur adipiscing elit, sed do eiusmod "
    "tempor incididunt ut labore et dolore magna aliqua. Ut enim ad minim "
    "veniam, quis nostrud exercitation ullamco laboris nisi ut aliquip ex ea "
    "commodo consequat."
)  # placeholder


class AboutPage(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("about-page")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(12)

        self.title_label = QLabel(APP_TITLE)
        self.title_label.setObjectName("about-title")
        font = self.title_label.font()
        font.setPointSize(24)
        font.setBold(True)
        self.title_label.setFont(font)
        layout.addWidget(self.title_label)

        self.version_label = QLabel(f"Version {__version__}")
        self.version_label.setObjectName("about-version")
        layout.addWidget(self.version_label)

        self.description_label = QLabel(DESCRIPTION)
        self.description_label.setObjectName("about-description")
        self.description_label.setWordWrap(True)
        self.description_label.setMaximumWidth(640)
        layout.addWidget(self.description_label)

        self.link_label = QLabel(f'<a href="{GITHUB_URL}">{GITHUB_URL}</a>')
        self.link_label.setObjectName("about-link")
        self.link_label.setTextFormat(Qt.TextFormat.RichText)
        self.link_label.setOpenExternalLinks(True)
        layout.addWidget(self.link_label)
        layout.addStretch(1)
