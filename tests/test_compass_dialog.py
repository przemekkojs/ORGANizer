from PySide6.QtCore import Qt

from organizer.ui.dialogs.compass_dialog import CompassDialog, CompassRow
from tests.fakes import qt_app


def rows():
    return [CompassRow("i/a.voice", "A", False, (90, 91)),
            CompassRow("i/b.voice", "B", True, (90,)),
            CompassRow("i/c.voice", "C", False, ()),
            CompassRow("i/d.voice", "D", True, (90, 96))]


def test_dialog_sends_only_the_differences():
    qt_app()
    dialog = CompassDialog(rows())
    assert dialog.result_items() == ()
    assert not dialog.table.item(2, 0).flags() & Qt.ItemFlag.ItemIsEnabled
    dialog.table.item(0, 0).setCheckState(Qt.CheckState.Checked)      # extend A
    dialog.table.item(1, 0).setCheckState(Qt.CheckState.Unchecked)    # remove B
    assert dialog.result_items() == (("i/a.voice", True), ("i/b.voice", False))
    dialog.table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)    # back to the start
    assert dialog.result_items() == (("i/b.voice", False),)
    dialog.deleteLater()
