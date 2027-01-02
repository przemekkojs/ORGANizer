"""Instrument tab: the read-only summary of the loaded instrument."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date  # noqa: E402

from PySide6.QtCore import Qt  # noqa: E402

from organizer.models.organ_objects import OrganState  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.ui.widgets.instrument_summary import InstrumentSummary  # noqa: E402
from tests.fakes import qt_app  # noqa: E402


def _organ(tmp_path):
    organ = OrganService(tmp_path / "organizer.json")
    organ.create_profile("Chapel")
    great = organ.add_keyboard("Great", "Manual", "great", 1)
    pedal = organ.add_keyboard("Pedal", "Pedal", "pedal", 2)
    organ.add_voice(great.object_id, "Principal")
    organ.add_voice(pedal.object_id, "Subbass")
    organ.save_profile()
    return organ


def test_the_creation_date_survives_later_saves(tmp_path):
    organ = _organ(tmp_path)
    assert organ.active_profile_created() == date.today().isoformat()


def test_summary_describes_the_instrument(tmp_path):
    qt_app()
    organ = _organ(tmp_path)
    view = InstrumentSummary()
    view.show_instrument(organ.state, "Chapel", "2027-01-02", {"great": "Keys"})
    assert view.name_label.text() == "Chapel"
    facts = view.facts_label.text()
    assert "Created: 02.01.2027" in facts
    assert "Stops: 2" in facts and "Keyboards: 1+P" in facts
    assert view.table.horizontalHeaderItem(0).text().startswith("Pedal")
    assert view.table.horizontalHeaderItem(1).text() == "Great\nKeys"
    assert view.table.item(0, 1).text().startswith("Principal")
    assert "Not configured" in view.swells_label.text()
    assert view.floating_check.checkState() == Qt.CheckState.Checked
    assert view.floating_check.testAttribute(
        Qt.WidgetAttribute.WA_TransparentForMouseEvents)


def test_summary_of_an_empty_state():
    qt_app()
    view = InstrumentSummary()
    view.show_instrument(OrganState(), None, None, {})
    assert view.name_label.text() == "No profile loaded"
    assert "Created: —" in view.facts_label.text()
    assert view.table.columnCount() == 0
