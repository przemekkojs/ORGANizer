from collections.abc import Callable
from dataclasses import dataclass, field

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from organizer.ui.widgets.locked import locked_voice_reason
from organizer.ui.widgets.stripes import apply_stripe
from organizer.models import (
    CrescendoStage,
    Coupler,
    MAX_CRESCENDO_STAGES,
    Voice,
    voice_label,
)

# Route row spec: (kind, label, route kind, route id); kind is "section"
# or "route".
RowSpec = tuple[str, str, str | None, object | None]


@dataclass
class _Column:
    """The widgets of one stage column."""

    stage_id: str
    header: QWidget
    label: QLabel
    remove_button: QPushButton
    # (grid row, checkbox, route kind, route id)
    cells: list[tuple[int, QCheckBox, str, object]] = field(default_factory=list)


class CrescendoMatrix(QWidget):
    """Stage columns x register rows.

    Four panes keep the stage headers and the row labels in view: the stage
    header row (scrolls horizontally only, no bars), the row labels (vertically
    only, no bars) and the cell body, the only pane with scroll bars (always
    shown, so the horizontal one is reachable without scrolling down). The
    body's bars drive the other two panes.
    """

    add_stage_requested = Signal()
    remove_stage_requested = Signal(str)
    routing_changed = Signal(str, str, object, int)

    _HEADER_HEIGHT = 48
    _SECTION_HEIGHT = 28
    _ROUTE_HEIGHT = 32
    _STAGE_WIDTH = 32  # square cells: the pitch is the same in both directions
    _SPACING = 0
    _EMPTY_WIDTH = 180
    _LABEL_WIDTH = 220
    _MIN_HEIGHT = 220

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(4)
        header = QHBoxLayout()
        header.addWidget(QLabel("Crescendo routing"))
        header.addStretch(1)
        self.add_stage_button = QPushButton("Add Stage")
        self.add_stage_button.clicked.connect(self.add_stage_requested)
        header.addWidget(self.add_stage_button)
        self._layout.addLayout(header)

        self._matrix_row = QGridLayout()
        self._matrix_row.setContentsMargins(0, 0, 0, 0)
        self._matrix_row.setSpacing(0)
        self._layout.addLayout(self._matrix_row, 1)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(self._MIN_HEIGHT)

        # Set by render(); append_stage/remove_stage reuse them.
        self._row_specs_cache: list[RowSpec] | None = None
        self._matrix_content: QWidget | None = None
        self._header_content: QWidget | None = None
        self._grid: QGridLayout | None = None
        self._header_grid: QGridLayout | None = None
        self._body_scroll: QScrollArea | None = None
        self._header_scroll: QScrollArea | None = None
        self._label_scroll: QScrollArea | None = None
        self._empty: QLabel | None = None
        self._columns: list[_Column] = []

    def render(
        self,
        sections: list[tuple[str, list[Voice]]],
        unassigned_voices: list[Voice],
        couplers: list[tuple[Coupler, str]],
        stages: list[CrescendoStage],
        *,
        tremolos: list[tuple[str, str]] = (),
        aux: list[tuple[str, list[tuple[str, str]]]] = (),
        unavailable_aux: set[str] = frozenset(),
    ) -> None:
        """``tremolos``: (keyboard id, keyboard name) of each Tremolo row.
        ``aux``: (section title, [(switch key, row label)]) of the Floating
        Division and accessory rows."""
        self._clear_layout(self._matrix_row)
        self._columns = []
        self._empty = None

        label_panel = QWidget()
        label_panel.setFixedWidth(self._LABEL_WIDTH)
        label_layout = QVBoxLayout(label_panel)
        label_layout.setContentsMargins(0, 0, 0, 0)
        label_layout.setSpacing(0)
        heading = QLabel("Voices and couplers")
        heading.setFixedSize(self._LABEL_WIDTH, self._HEADER_HEIGHT)

        header_content = QWidget()
        header_grid = QGridLayout(header_content)
        header_grid.setContentsMargins(0, 0, 0, 0)
        header_grid.setHorizontalSpacing(self._SPACING)
        header_grid.setVerticalSpacing(self._SPACING)
        header_content.setFixedHeight(self._HEADER_HEIGHT)
        self._header_content = header_content
        self._header_grid = header_grid

        matrix_content = QWidget()
        matrix_layout = QGridLayout(matrix_content)
        matrix_layout.setContentsMargins(0, 0, 0, 0)
        matrix_layout.setHorizontalSpacing(self._SPACING)
        matrix_layout.setVerticalSpacing(self._SPACING)
        self._matrix_content = matrix_content
        self._grid = matrix_layout
        row_specs = self._row_specs(
            sections, unassigned_voices, couplers, tremolos, aux
        )
        self._row_specs_cache = row_specs
        self._locked = {
            voice.voice_id
            for voices in (*(v for _, v in sections), unassigned_voices)
            for voice in voices if voice.locked
        }
        ordinal = 0
        for row, (kind, label, route_kind, route_id) in enumerate(row_specs):
            if kind == "section":
                section = QLabel(label)
                section.setFixedHeight(self._SECTION_HEIGHT)
                label_layout.addWidget(section)
                # Holds the section row's height in the grid.
                divider = QWidget()
                divider.setFixedHeight(self._SECTION_HEIGHT)
                matrix_layout.addWidget(divider, row, 0)
            else:
                unavailable = (
                    route_kind == "voice" and route_id in self._locked
                    or route_kind == "aux" and route_id in unavailable_aux)
                route_label = QLabel(
                    f"{label} (Unavailable)" if unavailable else label)
                apply_stripe(route_label, ordinal)
                ordinal += 1
                route_label.setFixedHeight(self._ROUTE_HEIGHT)
                route_label.setToolTip(
                    ("The built-in sound engine is off." if unavailable else label)
                    if route_kind == "aux" else
                    f"{route_kind.capitalize()} routing identifier: {route_id}"
                    + (f"; {locked_voice_reason()}." if unavailable else "")
                )
                label_layout.addWidget(route_label)

        for stage in stages:
            self._build_column(stage, len(self._columns))
        self._columns_changed()

        rows_height = sum(
            self._SECTION_HEIGHT
            if spec[0] == "section"
            else self._ROUTE_HEIGHT
            for spec in row_specs
        )
        label_panel.setFixedHeight(rows_height)
        matrix_content.setFixedHeight(rows_height)

        body = self._pane(matrix_content, Qt.ScrollBarPolicy.ScrollBarAlwaysOn,
                          Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        header_scroll = self._pane(header_content, Qt.ScrollBarPolicy.ScrollBarAlwaysOff,
                                   Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        header_scroll.setFixedHeight(self._HEADER_HEIGHT + header_scroll.frameWidth() * 2)
        label_scroll = self._pane(label_panel, Qt.ScrollBarPolicy.ScrollBarAlwaysOff,
                                  Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        label_scroll.setFixedWidth(self._LABEL_WIDTH + label_scroll.frameWidth() * 2)
        self._body_scroll = body
        self._header_scroll = header_scroll
        self._label_scroll = label_scroll
        self._link(body.horizontalScrollBar(), header_scroll.horizontalScrollBar())
        self._link(body.verticalScrollBar(), label_scroll.verticalScrollBar())

        # The header row and the label column end where the body's own bars
        # begin, so their scroll ranges match the body's.
        bar_width = body.verticalScrollBar().sizeHint().width()
        bar_height = body.horizontalScrollBar().sizeHint().height()
        corner = QWidget()
        corner.setFixedSize(label_scroll.width(), header_scroll.height())
        corner_layout = QVBoxLayout(corner)
        corner_layout.setContentsMargins(0, 0, 0, 0)
        corner_layout.addWidget(heading)
        right_gap = QWidget()
        right_gap.setFixedSize(bar_width, header_scroll.height())
        bottom_gap = QWidget()
        bottom_gap.setFixedSize(label_scroll.width(), bar_height)
        grid = self._matrix_row
        grid.addWidget(corner, 0, 0)
        grid.addWidget(header_scroll, 0, 1)
        grid.addWidget(right_gap, 0, 2)
        grid.addWidget(label_scroll, 1, 0)
        grid.addWidget(body, 1, 1, 1, 2)
        grid.addWidget(bottom_gap, 2, 0)
        grid.setColumnStretch(1, 1)
        grid.setRowStretch(1, 1)

    @staticmethod
    def _pane(content: QWidget, horizontal, vertical) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(False)
        scroll.setHorizontalScrollBarPolicy(horizontal)
        scroll.setVerticalScrollBarPolicy(vertical)
        scroll.setWidget(content)
        return scroll

    @staticmethod
    def _link(first, second) -> None:
        """Keep two scroll bars at the same value (either may be moved)."""
        first.valueChanged.connect(second.setValue)
        second.valueChanged.connect(first.setValue)

    def body_scroll_area(self) -> QScrollArea | None:
        return self._body_scroll

    def header_scroll_area(self) -> QScrollArea | None:
        return self._header_scroll

    def label_scroll_area(self) -> QScrollArea | None:
        return self._label_scroll

    def scroll_to_end(self) -> None:
        """Show the last stage column (call after ``append_stage``)."""
        body = self._body_scroll
        if body is None:
            return

        def to_end() -> None:
            bar = body.horizontalScrollBar()
            bar.setValue(bar.maximum())

        to_end()
        QTimer.singleShot(0, to_end)  # again once the new width is laid out

    def can_update_incrementally(self) -> bool:
        """True once render() has built the rows append/remove reuse."""
        return self._row_specs_cache is not None and self._grid is not None

    def append_stage(self, stage: CrescendoStage) -> None:
        """Add one column for ``stage`` after the existing ones."""
        if not self.can_update_incrementally():
            raise RuntimeError("CrescendoMatrix.render() has not run yet.")
        self._build_column(stage, len(self._columns))
        self._columns_changed()

    def remove_stage(self, stage_id: str) -> None:
        """Drop ``stage_id``'s column; later columns move left and the
        headers are renumbered."""
        if not self.can_update_incrementally():
            raise RuntimeError("CrescendoMatrix.render() has not run yet.")
        index = next(
            (
                position
                for position, column in enumerate(self._columns)
                if column.stage_id == stage_id
            ),
            None,
        )
        if index is None:
            return
        grid = self._grid
        header_grid = self._header_grid
        removed = self._columns.pop(index)
        header_grid.removeWidget(removed.header)
        removed.header.hide()
        removed.header.deleteLater()
        for _row, cell, _kind, _identifier in removed.cells:
            grid.removeWidget(cell)
            cell.hide()
            cell.deleteLater()
        for column_index in range(index, len(self._columns)):
            column = self._columns[column_index]
            header_grid.removeWidget(column.header)
            header_grid.addWidget(column.header, 0, column_index)
            self._number_column(column, column_index)
            for row, checkbox, _kind, _identifier in column.cells:
                grid.removeWidget(checkbox)
                grid.addWidget(checkbox, row, column_index)
        self._columns_changed()

    def set_route_from(
        self, stage_id: str, kind: str, identifier: object, state: bool
    ) -> None:
        """Show ``state`` on a row's cell of ``stage_id`` and every later
        column, without emitting routing_changed."""
        started = False
        for column in self._columns:
            started = started or column.stage_id == stage_id
            if not started:
                continue
            for _row, checkbox, route_kind, route_id in column.cells:
                if route_kind == kind and route_id == identifier:
                    blocked = checkbox.blockSignals(True)
                    checkbox.setChecked(state)
                    checkbox.blockSignals(blocked)

    # Accessors (tests and in-place sync).
    def cell(self, stage_id: str, kind: str, identifier: object) -> QCheckBox | None:
        for column in self._columns:
            if column.stage_id != stage_id:
                continue
            for _row, checkbox, route_kind, route_id in column.cells:
                if route_kind == kind and route_id == identifier:
                    return checkbox
        return None

    def header_texts(self) -> list[str]:
        return [column.label.text() for column in self._columns]

    def remove_buttons(self) -> list[QPushButton]:
        return [column.remove_button for column in self._columns]

    def empty_label(self) -> QLabel | None:
        return self._empty

    def grid_layout(self) -> QGridLayout | None:
        """The body grid (route rows x stage columns)."""
        return self._grid

    def header_grid_layout(self) -> QGridLayout | None:
        """The stage header grid (one row)."""
        return self._header_grid

    def _build_column(self, stage: CrescendoStage, column: int) -> None:
        grid = self._grid
        stage_header = QWidget(self._header_content)
        stage_layout = QVBoxLayout(stage_header)
        stage_layout.setContentsMargins(1, 0, 1, 2)
        stage_layout.setSpacing(0)
        stage_label = QLabel()
        stage_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        remove_button = QPushButton("-")
        remove_button.setFixedSize(26, 22)
        remove_button.clicked.connect(self._stage_removal_callback(stage.stage_id))
        stage_layout.addWidget(stage_label)
        stage_layout.addWidget(remove_button, 0, Qt.AlignmentFlag.AlignCenter)
        stage_header.setFixedSize(self._STAGE_WIDTH, self._HEADER_HEIGHT)
        self._header_grid.addWidget(stage_header, 0, column)
        entry = _Column(stage.stage_id, stage_header, stage_label, remove_button)
        self._number_column(entry, column)

        parent = self._matrix_content
        ordinal = -1
        for row, (kind, _label, route_kind, route_id) in enumerate(
            self._row_specs_cache
        ):
            if kind == "route":
                ordinal += 1
            if kind != "route" or route_kind is None or route_id is None:
                continue
            action = {
                "voice": stage.voice_actions,
                "coupler": stage.coupler_actions,
                "tremolo": stage.tremolo_actions,
                "aux": stage.aux_actions,
            }[route_kind].get(route_id)
            checkbox = QCheckBox(parent)
            # Theme QSS centres the indicator in the fixed-size cell.
            checkbox.setObjectName("crescendo-cell")
            apply_stripe(checkbox, ordinal)
            checkbox.setFixedSize(self._STAGE_WIDTH, self._ROUTE_HEIGHT)
            checkbox.setToolTip("Unchecked: deactivate; checked: activate.")
            checkbox.setChecked(bool(action))
            if route_kind == "voice" and route_id in self._locked:
                checkbox.setEnabled(False)
                checkbox.setToolTip(locked_voice_reason())
            checkbox.stateChanged.connect(
                lambda value, stage_id=stage.stage_id, kind=route_kind,
                identifier=route_id: self.routing_changed.emit(
                    stage_id, kind, identifier, value
                )
            )
            grid.addWidget(checkbox, row, column)
            entry.cells.append((row, checkbox, route_kind, route_id))
        self._columns.append(entry)

    @staticmethod
    def _number_column(column: _Column, index: int) -> None:
        column.label.setText(str(index))
        column.label.setToolTip(f"Crescendo value {index}")
        column.remove_button.setToolTip(f"Remove Crescendo stage {index}")

    def _columns_changed(self) -> None:
        """Empty placeholder, content width and the Add button after the
        column count changed."""
        count = len(self._columns)
        self.add_stage_button.setEnabled(count < MAX_CRESCENDO_STAGES)
        if count == 0:
            if self._empty is None:
                self._empty = QLabel("No stages configured.")
                self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
                self._header_grid.addWidget(self._empty, 0, 0, 1, 1)
            self._set_content_width(self._EMPTY_WIDTH)
            return
        if self._empty is not None:
            self._header_grid.removeWidget(self._empty)
            self._empty.hide()
            self._empty.deleteLater()
            self._empty = None
        self._set_content_width(
            count * self._STAGE_WIDTH + (count - 1) * self._SPACING
        )

    def _set_content_width(self, width: int) -> None:
        self._matrix_content.setFixedWidth(width)
        self._header_content.setFixedWidth(width)

    def _stage_removal_callback(self, stage_id: str) -> Callable[[], None]:
        def remove_stage() -> None:
            self.remove_stage_requested.emit(stage_id)

        return remove_stage

    @staticmethod
    def _row_specs(
        sections: list[tuple[str, list[Voice]]],
        unassigned_voices: list[Voice],
        couplers: list[tuple[Coupler, str]],
        tremolos: list[tuple[str, str]] = (),
        aux: list[tuple[str, list[tuple[str, str]]]] = (),
    ) -> list[RowSpec]:
        specs = []
        for section_name, voices in sections:
            specs.append(("section", section_name, None, None))
            specs.extend(
                ("route", voice_label(voice), "voice", voice.voice_id)
                for voice in voices
            )
        if unassigned_voices:
            specs.append(("section", "Unassigned voices", None, None))
            specs.extend(
                ("route", voice_label(voice), "voice", voice.voice_id)
                for voice in unassigned_voices
            )
        if couplers:
            specs.append(("section", "Couplers", None, None))
            specs.extend(
                ("route", label, "coupler", coupler.key)
                for coupler, label in couplers
            )
        if tremolos:
            specs.append(("section", "Tremolo", None, None))
            specs.extend(
                ("route", label, "tremolo", keyboard_id)
                for keyboard_id, label in tremolos
            )
        for title, rows in aux:
            specs.append(("section", title, None, None))
            specs.extend(("route", label, "aux", key) for key, label in rows)
        return specs

    def _clear_layout(self, layout: QHBoxLayout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
