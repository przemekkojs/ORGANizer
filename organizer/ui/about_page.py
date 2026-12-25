"""Static About tab: application title, description and the GitHub link."""

from __future__ import annotations

import sys

import edition
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from organizer import __version__

APP_TITLE = "ORGANizer"
GITHUB_URL = "https://github.com/przemekkojs/ORGANizer"
DESCRIPTION = (
    "ORGANizer is a virtual organ console for Windows. It manages keyboards, "
    "registers, couplers, Generals, combinations and Crescendo over MIDI, "
    "works together with Hauptwerk, and has its own sound engine that can "
    "synthesize pipes or play imported sample sets."
)

CREDIT = (
    "Designed and developed by Przemysław Kojs, with the assistance of "
    "Claude Code, ChatGPT and Google Gemini."
)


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

        # A package says which edition it is; a run from the sources has all.
        built = f", {edition.NAME} edition" if getattr(sys, "frozen", False) else ""
        self.version_label = QLabel(f"Version {__version__}{built}")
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
        self.credit_label = QLabel(CREDIT)
        self.credit_label.setObjectName("about-credit")
        self.credit_label.setWordWrap(True)
        self.credit_label.setMaximumWidth(640)
        layout.addWidget(self.credit_label)
        layout.addStretch(1)
