"""Static About tab: what the application is, a quick start and the links."""

from __future__ import annotations

import sys

import edition
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QLabel, QScrollArea, QVBoxLayout, QWidget

from organizer import __version__

APP_TITLE = "ORGANizer"
GITHUB_URL = "https://github.com/przemekkojs/ORGANizer"
MANUAL_URL = f"{GITHUB_URL}/blob/main/docs/manual/ORGANizer-Manual.pdf"
CREDIT = (
    "Designed and developed by Przemysław Kojs, with the assistance of "
    "Claude Code, ChatGPT and Google Gemini."
)
_TEXT_WIDTH = 640


def _description() -> str:
    sound = (", or let its own engine make the sound" if edition.sound()
             else "")
    return (
        "<b>Your organ console, on your own terms.</b> ORGANizer turns MIDI "
        "keyboards, a pedalboard, pistons and expression pedals into an organ "
        "console: stops, couplers, Generals, combinations and Crescendo, on "
        "screen and on your hardware. Use it with Hauptwerk or "
        f"GrandOrgue{sound}."
    )


def _composite() -> str:
    return (
        "<b>Build your own composite organ</b><br>"
        "Every sample set you import goes into one voice library. Take a "
        "principal chorus from one instrument, a flute from another and a reed "
        "from a third, put them on your own keyboards, couple them, tune them "
        "together and place them in one room."
    )


def _highlights() -> str:
    items = [
        f"Up to six keyboards and {edition.MAX_VOICES} voices, unison, super "
        "and sub couplers",
        "Generals, a Crescendo with a stage matrix, swells and tremolo",
        "10,000 combination slots per set",
        "A touch-friendly console and a full-screen concert mode",
        "Assign physical controls by pressing them, with feedback to lamps",
    ]
    if edition.SYNTH:
        items.append("A built-in synthesizer, no samples needed")
    if edition.SAMPLER:
        items.append("A sampler for Hauptwerk sample sets")
    return "<b>Highlights</b>" + _list("ul", items)


def _quick_start() -> str:
    steps = [
        "Connect your MIDI keyboards and pedalboard.",
        "Open <b>MIDI &gt; Setup wizard...</b>, pick one of the built-in "
        "instruments and press <b>Next</b>.",
        "For each keyboard press its lowest key, then its highest. Move the "
        "swell pedal when asked. Anything you do not have can be skipped.",
        "Press <b>Create</b>, go to the <b>Console</b> tab, draw some stops "
        "and play.",
    ]
    if edition.sound():
        steps.append("No sound? Check the output device on the <b>Engine</b> "
                     "tab.")
    return "<b>Quick start</b>" + _list("ol", steps)


def _list(tag: str, items: list[str]) -> str:
    return f"<{tag}>" + "".join(f"<li>{item}</li>" for item in items) + f"</{tag}>"


class AboutPage(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("about-page")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setObjectName("about-scroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(12)
        scroll.setWidget(content)

        self.title_label = self._label(layout, "about-title", APP_TITLE)
        font = self.title_label.font()
        font.setPointSize(24)
        font.setBold(True)
        self.title_label.setFont(font)

        # A package says which edition it is; a run from the sources has all.
        built = f", {edition.NAME} edition" if getattr(sys, "frozen", False) else ""
        self.version_label = self._label(
            layout, "about-version", f"Version {__version__}{built}")

        self.description_label = self._label(
            layout, "about-description", _description())
        if edition.SAMPLER:
            self._label(layout, "about-composite", _composite())
        self.highlights_label = self._label(
            layout, "about-highlights", _highlights())
        self.quick_start_label = self._label(
            layout, "about-quick-start", _quick_start())
        self.manual_label = self._link(
            layout, "about-manual", MANUAL_URL,
            "Online documentation: the user manual (PDF)")
        self.link_label = self._link(layout, "about-link", GITHUB_URL, GITHUB_URL)
        self.credit_label = self._label(layout, "about-credit", CREDIT)
        layout.addStretch(1)

    def _label(self, layout: QVBoxLayout, name: str, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName(name)
        label.setWordWrap(True)
        label.setMaximumWidth(_TEXT_WIDTH)
        layout.addWidget(label)
        return label

    def _link(self, layout: QVBoxLayout, name: str, url: str, text: str) -> QLabel:
        label = self._label(layout, name, f'<a href="{url}">{text}</a>')
        label.setTextFormat(Qt.TextFormat.RichText)
        label.setOpenExternalLinks(True)
        return label
