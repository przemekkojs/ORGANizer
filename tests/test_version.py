import organizer
from organizer.ui.about_page import AboutPage
from tests.fakes import qt_app


def test_about_shows_the_application_version():
    qt_app()
    assert organizer.__version__ == "0.1.0"
    assert AboutPage().version_label.text() == "Version 0.1.0"
