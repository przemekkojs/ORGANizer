from pathlib import Path

import pytest
from PySide6.QtCore import QObject, Qt, Signal

from organizer.ui.dialogs import import_preview_dialog as module
from organizer.ui.dialogs.import_preview_dialog import ImportPreviewDialog
from tests.fakes import qt_app
from tests.test_import_rules import TUNING, row, summary
from voicelib import features
from voicelib.worker_protocol import TotalsReady, PreviewReady

GIB = 2 ** 30


class FakeSession(QObject):
    preview_ready = Signal(object)
    totals_ready = Signal(object)

    def __init__(self):
        super().__init__()
        self.recomputed = []
        self.previews = []

    def recompute(self, selected, extend=frozenset(), multiple_releases=True, tremmed=True):
        self.multiple = multiple_releases
        self.tremmed = tremmed
        self.recomputed.append(selected)
        self.extended = extend
        return len(self.recomputed)

    def build_preview(self, definition, perspective, root):
        self.previews.append(perspective)
        return 100 + len(self.previews)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    qt_app()
    monkeypatch.setattr(module, "disk_free_bytes", lambda _p: 500 * GIB)
    monkeypatch.setattr(module, "ram_total_bytes", lambda: 32 * GIB)


def rows():
    return [row(1, "Principal"), row(2, "Celeste", partial=True),
            row(3, "Blower", selected=False, noise=True), row(4, "Orphan", keyboard_id=None)]


def make(tmp_path, purpose="create", summ=None, **kwargs):
    session = FakeSession()
    dialog = ImportPreviewDialog(session, summ or summary(rows(), perspectives=("front", "rear")),
                                 purpose, tmp_path, 16, **kwargs)
    return dialog, session


def check(dialog, row_index, state):
    dialog.table.item(row_index, 0).setCheckState(
        Qt.CheckState.Checked if state else Qt.CheckState.Unchecked)


def test_rows_and_defaults_are_shown(tmp_path):
    dialog, _ = make(tmp_path)
    assert dialog.table.rowCount() == 4
    assert [dialog.table.item(i, 0).checkState() == Qt.CheckState.Checked
            for i in range(4)] == [True, True, False, True]
    assert dialog.table.item(3, 5).text() == "-"
    assert dialog.table.item(3, 5).toolTip().startswith("No keyboard plays")
    assert dialog.table.item(0, 6).text() == "2 (36-60)"
    assert "A = 440.00 Hz" in dialog.tuning_label.text()
    assert dialog.action_button.text() == "Create profile"
    assert dialog.action_button.isEnabled()
    dialog.deleteLater()


def test_unchecking_recomputes_totals(tmp_path):
    dialog, session = make(tmp_path)
    check(dialog, 0, False)
    assert session.recomputed[-1] == frozenset({2, 4})
    session.totals_ready.emit(TotalsReady(1, 2 * GIB, 3 * GIB, 4 * GIB))
    assert "Disk: 2.0 GB" in dialog.totals_label.text()
    assert "RAM at 16 bit: 3.0 GB" in dialog.totals_label.text()
    dialog.deleteLater()


def test_multiple_releases_is_on_and_can_be_turned_off(tmp_path):
    voices = [row(1, "Principal", bytes_16=300 * 2 ** 20, single_bytes_16=100 * 2 ** 20)]
    dialog, session = make(tmp_path, summ=summary(voices))
    box = dialog.releases_check
    assert box.objectName() == "import-multiple-releases" and box.isChecked()
    assert box.text() == "Import multiple releases"
    assert dialog.table.item(0, 8).text() == "300 MB"
    assert dialog.result_choices()[0].multiple_releases
    box.setChecked(False)
    assert session.multiple is False and session.recomputed
    assert dialog.table.item(0, 8).text() == "100 MB"
    assert not dialog.result_choices()[0].multiple_releases
    dialog.deleteLater()


def test_perspective_change_requests_a_new_preview_and_keeps_edits(tmp_path):
    dialog, session = make(tmp_path)
    dialog.table.item(0, 1).setText("Renamed")
    dialog.perspective_combo.setCurrentIndex(1)
    assert session.previews == ["rear"]
    assert dialog.error_label.text().startswith("Reading the set...")
    new = summary([row(1, "Principal"), row(5, "Other")], perspectives=("front", "rear"),
                  perspective="rear")
    session.preview_ready.emit(PreviewReady(101, new))
    assert dialog.table.rowCount() == 2
    assert dialog.table.item(0, 1).text() == "Renamed"
    assert dialog.perspective_combo.currentText() == "rear"
    dialog.deleteLater()


def test_invalid_footage_disables_the_action(tmp_path):
    dialog, _ = make(tmp_path)
    box = dialog.table.cellWidget(0, 3)
    box.setText("abc")
    assert box.property("invalid") == "true"
    assert not dialog.action_button.isEnabled()
    box.setText("4")
    assert dialog.action_button.isEnabled()
    assert dialog._edits[1].footage == "4"
    dialog.deleteLater()


def test_replace_choice_sets_the_mode(tmp_path):
    s = summary(rows(), existing_imports=(("old-front", "2026-01-01"), ("new-front", "2026-02-01")))
    dialog, _ = make(tmp_path, summ=s)
    assert dialog.result_choices()[0].mode == "new"
    dialog.replace_radio.setChecked(True)
    picked, _extend = dialog.result_choices()
    assert picked.mode == "replace" and picked.replace_folder == "new-front"
    dialog.deleteLater()


def test_extend_column_enabled_with_missing_keys_tooltip(tmp_path, monkeypatch):
    dialog, session = make(tmp_path, summ=summary(
        [row(1, "Principal"), row(2, "Celeste", partial=True),
         row(3, "Full", keys=(36, 96)), row(4, "Top")]))
    item = dialog.table.item(0, 7)
    assert item.flags() & Qt.ItemFlag.ItemIsEnabled
    assert item.checkState() == Qt.CheckState.Checked
    assert item.toolTip() == "Adds keys 61-96 from the octave below."
    assert dialog.table.item(1, 7).checkState() == Qt.CheckState.Unchecked  # partial
    assert dialog.table.item(1, 7).flags() & Qt.ItemFlag.ItemIsEnabled
    item.setCheckState(Qt.CheckState.Unchecked)
    assert session.extended == frozenset({4})
    assert not dialog.table.item(2, 7).flags() & Qt.ItemFlag.ItemIsEnabled
    monkeypatch.setattr(features, "COMPASS_EXTENSION", False)
    off, _ = make(tmp_path)
    assert not off.table.item(0, 7).flags() & Qt.ItemFlag.ItemIsEnabled
    assert off.table.item(0, 7).toolTip() == "Arrives with compass extension."
    dialog.deleteLater()
    off.deleteLater()


def test_extension_ram_is_added_to_the_totals_text(tmp_path):
    dialog, session = make(tmp_path)
    session.totals_ready.emit(TotalsReady(1, 2 * GIB, 3 * GIB, 4 * GIB, 0, GIB // 2))
    assert "(+0.50 GB for extended compasses)" not in dialog.totals_label.text()  # 16 bit
    dialog._bits = 24
    session.totals_ready.emit(TotalsReady(2, 2 * GIB, 3 * GIB, 4 * GIB, 0, GIB // 2))
    assert "(+0.50 GB for extended compasses)" in dialog.totals_label.text()
    dialog.deleteLater()


def test_limits_block_create_but_not_library_import(tmp_path):
    many = summary([row(i, f"V{i}") for i in range(257)])
    create, _ = make(tmp_path, "create", many)
    assert not create.action_button.isEnabled()
    assert "257 voices" in create.error_label.text()
    library, _ = make(tmp_path, "library", many)
    assert library.action_button.isEnabled() and library.action_button.text() == "Import"
    create.deleteLater()
    library.deleteLater()


def test_select_none_blocks_and_hide_noise_hides_rows(tmp_path):
    dialog, _ = make(tmp_path)
    dialog.hide_noise_button.setChecked(True)
    assert dialog.table.isRowHidden(2) and not dialog.table.isRowHidden(0)
    dialog.select_none_button.click()
    assert not dialog.action_button.isEnabled()
    dialog.select_all_button.click()
    assert dialog.action_button.isEnabled()
    dialog.deleteLater()


def test_failed_perspective_change_unblocks_the_dialog(tmp_path):
    from PySide6.QtCore import QObject, Signal as Sig

    class Sess(FakeSession):
        failed = Sig(str, str)
        cancelled = Sig(int)

    session = Sess()
    dialog = ImportPreviewDialog(session, summary(rows(), perspectives=("front", "rear")),
                                 "library", tmp_path, 16)
    dialog.perspective_combo.setCurrentIndex(1)
    assert not dialog.table.isEnabled()
    session.failed.emit("error", "unreadable")
    assert dialog.table.isEnabled()
    assert "unreadable" in dialog.error_label.text()
    dialog.deleteLater()


def test_perspective_change_recomputes_totals_and_resets_untouched_rows(tmp_path):
    dialog, session = make(tmp_path)
    check(dialog, 3, False)  # user edit: Orphan off
    dialog.perspective_combo.setCurrentIndex(1)
    new = summary([row(1, "Principal"), row(4, "Orphan", keyboard_id=None)],
                  perspectives=("front", "rear"), perspective="rear")
    session.preview_ready.emit(PreviewReady(101, new))
    assert session.recomputed[-1] == frozenset({1})  # Orphan stays off, edit kept
    dialog.deleteLater()
