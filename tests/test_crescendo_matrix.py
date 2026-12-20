"""CrescendoMatrix builds stage columns incrementally, one QCheckBox per cell."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QCoreApplication, QEvent, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QWidget  # noqa: E402
from shiboken6 import Shiboken  # noqa: E402

from organizer.models import Coupler, CrescendoStage, Voice  # noqa: E402
from organizer.ui.widgets import crescendo_matrix as module  # noqa: E402
from organizer.ui.widgets.crescendo_matrix import CrescendoMatrix  # noqa: E402

CHECKED = int(Qt.CheckState.Checked.value)


# Matrices built by the current test, kept alive until its teardown.
_LIVE: list[CrescendoMatrix] = []


@pytest.fixture(autouse=True)
def app():
    app = QApplication.instance() or QApplication([])
    yield app
    # Run the cells' pending deleteLater() while their matrix is still alive:
    # a parentless matrix garbage-collected with DeferredDelete events
    # pending for its children crashes the next event-loop spin (access
    # violation), e.g. in a later test's QTest.qWait.
    for matrix in _LIVE:
        for child in matrix.findChildren(QWidget):
            if Shiboken.isValid(child):
                QCoreApplication.sendPostedEvents(child, QEvent.Type.DeferredDelete)
    _LIVE.clear()


def _new_matrix() -> CrescendoMatrix:
    matrix = CrescendoMatrix()
    _LIVE.append(matrix)
    return matrix


@pytest.fixture
def built(monkeypatch):
    """Count QCheckBox constructions inside the matrix module."""
    counter = {"count": 0}

    class CountingCheckBox(QCheckBox):
        def __init__(self, *args, **kwargs):
            counter["count"] += 1
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(module, "QCheckBox", CountingCheckBox)
    return counter


def _rows():
    sections = [
        ("Great", [Voice(1, "Principal", footage="8"), Voice(2, "Octave")]),
        ("Swell", [Voice(3, "Gedackt")]),
    ]
    unassigned = [Voice(4, "Loose")]
    couplers = [(Coupler("great", "swell", 0), "Great / Swell")]
    return sections, unassigned, couplers


ROUTE_ROWS = 5  # 4 voices + 1 coupler


def _matrix(stages):
    matrix = _new_matrix()
    matrix.render(*_rows(), stages)
    return matrix


def test_render_builds_one_checkbox_per_cell(built):
    stages = [CrescendoStage("a"), CrescendoStage("b")]
    matrix = _matrix(stages)
    assert built["count"] == ROUTE_ROWS * 2
    cell = matrix.cell("a", "voice", 1)
    assert type(cell).__name__ == "CountingCheckBox"
    # The checkbox sits directly in the grid, not in a wrapper widget.
    assert cell.parentWidget() is matrix.cell("b", "voice", 1).parentWidget()
    assert cell.size().width() == CrescendoMatrix._STAGE_WIDTH
    assert cell.size().height() == CrescendoMatrix._ROUTE_HEIGHT


def test_render_reflects_stage_actions_and_emits_routing(built):
    stage = CrescendoStage(
        "a", voice_actions={2: True}, coupler_actions={("great", "swell", 0): True}
    )
    matrix = _matrix([stage])
    assert matrix.cell("a", "voice", 2).isChecked()
    assert not matrix.cell("a", "voice", 1).isChecked()
    assert matrix.cell("a", "coupler", ("great", "swell", 0)).isChecked()
    emitted = []
    matrix.routing_changed.connect(lambda *args: emitted.append(args))
    matrix.cell("a", "voice", 1).setChecked(True)
    assert emitted == [("a", "voice", 1, CHECKED)]


def test_append_stage_builds_one_checkbox_per_route_row(built):
    matrix = _matrix([CrescendoStage(str(index)) for index in range(4)])
    built["count"] = 0
    matrix.append_stage(CrescendoStage("new", voice_actions={3: True}))
    assert built["count"] == ROUTE_ROWS
    assert matrix.cell("new", "voice", 3).isChecked()
    assert matrix.header_texts() == ["0", "1", "2", "3", "4"]


def test_append_stage_keeps_existing_cells(built):
    matrix = _matrix([CrescendoStage("a")])
    old = matrix.cell("a", "voice", 1)
    matrix.append_stage(CrescendoStage("b"))
    assert matrix.cell("a", "voice", 1) is old
    emitted = []
    matrix.routing_changed.connect(lambda *args: emitted.append(args))
    matrix.cell("b", "coupler", ("great", "swell", 0)).setChecked(True)
    assert emitted == [("b", "coupler", ("great", "swell", 0), CHECKED)]


def test_remove_stage_drops_only_that_column_and_renumbers_headers(built):
    matrix = _matrix([CrescendoStage("a"), CrescendoStage("b"), CrescendoStage("c")])
    kept = matrix.cell("c", "voice", 4)
    built["count"] = 0
    matrix.remove_stage("b")
    assert built["count"] == 0
    assert matrix.header_texts() == ["0", "1"]
    assert matrix.cell("b", "voice", 4) is None
    assert matrix.cell("c", "voice", 4) is kept
    emitted = []
    matrix.routing_changed.connect(lambda *args: emitted.append(args))
    kept.setChecked(True)
    matrix.cell("a", "voice", 1).setChecked(True)
    assert emitted == [("c", "voice", 4, CHECKED), ("a", "voice", 1, CHECKED)]
    removed = []
    matrix.remove_stage_requested.connect(removed.append)
    matrix.remove_buttons()[1].click()
    assert removed == ["c"]
    assert matrix.remove_buttons()[1].toolTip() == "Remove Crescendo stage 1"


def test_remove_stage_moves_remaining_cells_into_place(built):
    matrix = _matrix([CrescendoStage("a"), CrescendoStage("b"), CrescendoStage("c")])
    matrix.remove_stage("a")
    layout = matrix.grid_layout()
    for column, stage_id in enumerate(("b", "c")):
        index = layout.indexOf(matrix.cell(stage_id, "voice", 1))
        _row, grid_column, _rs, _cs = layout.getItemPosition(index)
        assert grid_column == column
    width = matrix.grid_layout().parentWidget().width()
    assert width == 2 * CrescendoMatrix._STAGE_WIDTH + CrescendoMatrix._SPACING


def test_no_stages_shows_empty_label_and_append_replaces_it(built):
    matrix = _matrix([])
    assert built["count"] == 0
    assert matrix.empty_label() is not None
    matrix.append_stage(CrescendoStage("a"))
    assert matrix.empty_label() is None
    assert built["count"] == ROUTE_ROWS
    assert matrix.header_texts() == ["0"]
    matrix.remove_stage("a")
    assert matrix.empty_label() is not None
    assert matrix.header_texts() == []


def test_render_with_no_rows_and_stages_does_not_raise(built):
    matrix = _new_matrix()
    matrix.render([], [], [], [CrescendoStage("a")])
    assert built["count"] == 0
    matrix.append_stage(CrescendoStage("b"))
    matrix.remove_stage("a")
    assert matrix.header_texts() == ["0"]


def test_add_button_follows_stage_limit(built, monkeypatch):
    monkeypatch.setattr(module, "MAX_CRESCENDO_STAGES", 2)
    matrix = _matrix([CrescendoStage("a")])
    assert matrix.add_stage_button.isEnabled()
    matrix.append_stage(CrescendoStage("b"))
    assert not matrix.add_stage_button.isEnabled()
    matrix.remove_stage("a")
    assert matrix.add_stage_button.isEnabled()


def test_incremental_unavailable_before_render():
    matrix = _new_matrix()
    assert not matrix.can_update_incrementally()
    matrix.render(*_rows(), [])
    assert matrix.can_update_incrementally()
    assert isinstance(matrix.empty_label(), QLabel)


def test_sync_row_checks_later_cells_without_emitting(built):
    matrix = _matrix([CrescendoStage(str(i)) for i in range(3)])
    emitted = []
    matrix.routing_changed.connect(lambda *args: emitted.append(args))
    matrix.set_route_from("0", "voice", 1, True)
    assert [matrix.cell(str(i), "voice", 1).isChecked() for i in range(3)] == [True] * 3
    assert emitted == []


def test_tremolo_row_per_keyboard_cascades_and_appends(built):
    stages = [
        CrescendoStage("a", tremolo_actions={"swell": True}),
        CrescendoStage("b"),
        CrescendoStage("c"),
    ]
    matrix = _new_matrix()
    matrix.render(
        *_rows(), stages, tremolos=[("great", "Great"), ("swell", "Swell")]
    )
    assert built["count"] == (ROUTE_ROWS + 2) * 3
    texts = [label.text() for label in matrix.findChildren(QLabel)]
    assert "Tremolo" in texts
    assert matrix.cell("a", "tremolo", "swell").isChecked()
    assert not matrix.cell("a", "tremolo", "great").isChecked()
    emitted = []
    matrix.routing_changed.connect(lambda *args: emitted.append(args))
    matrix.cell("b", "tremolo", "great").setChecked(True)
    assert emitted == [("b", "tremolo", "great", CHECKED)]
    matrix.set_route_from("b", "tremolo", "great", True)
    assert [
        matrix.cell(s, "tremolo", "great").isChecked() for s in "abc"
    ] == [False, True, True]
    matrix.append_stage(CrescendoStage("d", tremolo_actions={"great": True}))
    assert matrix.cell("d", "tremolo", "great").isChecked()


def test_route_rows_alternate_stripes_and_sections_have_none():
    from PySide6.QtWidgets import QLabel

    matrix = _matrix([CrescendoStage("a")])
    # Route order: voices 1, 2, 3, 4 then the coupler.
    cells = [
        matrix.cell("a", "voice", 1), matrix.cell("a", "voice", 2),
        matrix.cell("a", "voice", 3), matrix.cell("a", "voice", 4),
        matrix.cell("a", "coupler", ("great", "swell", 0)),
    ]
    assert [c.property("stripe") for c in cells] == [
        "odd", "even", "odd", "even", "odd"]
    labels = {l.text(): l for l in matrix.findChildren(QLabel)}
    assert labels["Great"].property("stripe") is None  # a section row
    stripes = [
        l.property("stripe")
        for l in matrix.findChildren(QLabel)
        if l.property("stripe") is not None
    ]
    assert stripes == ["odd", "even", "odd", "even", "odd"]


def _big_matrix(stage_count, voice_count):
    matrix = _new_matrix()
    voices = [Voice(i, f"Voice {i}") for i in range(1, voice_count + 1)]
    matrix.render([("Great", voices)], [], [], [CrescendoStage(f"s{i}") for i in range(stage_count)])
    matrix.resize(520, 300)
    matrix.show()
    QApplication.processEvents()
    return matrix


def test_cells_are_square_and_spacing_is_equal_in_both_directions():
    matrix = _big_matrix(3, 3)
    cell = matrix.cell("s0", "voice", 1)
    assert cell.width() == cell.height()
    grid = matrix.grid_layout()
    assert grid.horizontalSpacing() == grid.verticalSpacing()
    headers = matrix.header_grid_layout()
    assert headers.horizontalSpacing() == grid.verticalSpacing()


def test_add_stage_then_scroll_to_end_shows_the_new_column():
    matrix = _big_matrix(30, 3)
    bar = matrix.body_scroll_area().horizontalScrollBar()
    assert bar.maximum() > 0 and bar.value() == 0
    matrix.append_stage(CrescendoStage("new"))
    matrix.scroll_to_end()
    assert bar.value() == bar.maximum()
    QApplication.processEvents()  # the new column is laid out
    assert bar.value() == bar.maximum()
    new_cell = matrix.cell("new", "voice", 1)
    viewport = matrix.body_scroll_area().viewport()
    assert viewport.rect().contains(new_cell.mapTo(viewport, new_cell.rect().center()))


def test_header_stays_visible_while_body_scrolls_vertically():
    matrix = _big_matrix(3, 40)
    body = matrix.body_scroll_area()
    header = matrix.header_scroll_area()
    stage_header = matrix.remove_buttons()[0]
    before = stage_header.mapTo(matrix, stage_header.rect().center())
    body.verticalScrollBar().setValue(body.verticalScrollBar().maximum())
    QApplication.processEvents()
    assert body.verticalScrollBar().value() > 0
    assert stage_header.mapTo(matrix, stage_header.rect().center()) == before
    assert stage_header.isVisibleTo(matrix) and header.isVisible()
    # The row labels follow the body.
    labels = matrix.label_scroll_area()
    assert labels.verticalScrollBar().value() == body.verticalScrollBar().value()


def test_header_follows_horizontal_scroll_and_horizontal_bar_is_always_reachable():
    matrix = _big_matrix(30, 40)
    body = matrix.body_scroll_area()
    bar = body.horizontalScrollBar()
    assert bar.isVisible()  # reachable without scrolling down
    bar.setValue(bar.maximum() // 2)
    QApplication.processEvents()
    assert matrix.header_scroll_area().horizontalScrollBar().value() == bar.value()
