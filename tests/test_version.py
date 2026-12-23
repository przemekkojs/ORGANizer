import re

import organizer
from organizer.ui.about_page import AboutPage
from tests.fakes import qt_app


def test_about_shows_the_application_version():
    qt_app()
    assert re.fullmatch(r"\d+\.\d+\.\d+", organizer.__version__)
    assert AboutPage().version_label.text() == f"Version {organizer.__version__}"


def test_about_describes_the_application():
    qt_app()
    page = AboutPage()
    text = page.description_label.text()
    assert "organ console" in text and "Lorem" not in text


def test_about_credits_the_assistants():
    qt_app()
    assert AboutPage().credit_label.text() == (
        "Designed and developed by Przemysław Kojs, with the assistance of "
        "Claude Code, ChatGPT and Google Gemini.")
