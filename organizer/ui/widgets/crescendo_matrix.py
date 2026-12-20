from collections.abc import Callable
from dataclasses import dataclass, field

from PySide6.QtCore import Qt, Signal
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
    add_stage_requested = Signal()
    remove_stage_requested = Signal(str)
    routing_changed = Signal(str, str, object, int)

    _HEADER_HEIGHT = 48
    _SECTION_HEIGHT = 28
    _ROUTE_HEIGHT = 32
    _STAGE_WIDTH = 58
    _SPACING = 2
    _EMPTY_WIDTH = 180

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

        self._matrix_row = QHBoxLayout()
        self._matrix_row.setContentsMargins(0, 0, 0, 0)
        self._matrix_row.setSpacing(0)
        self._layout.addLayout(self._matrix_row)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        # Set by render(); append_stage/remove_stage reuse them.
        self._row_specs_cache: list[RowSpec] | None = None
        self._matrix_content: QWidget | None = None
        self._grid: QGridLayout | None = None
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
    ) -> None:
        """``tremolos``: (keyboard id, keyboard name) of each Tremolo row."""
        self._clear_layout(self._matrix_row)
        self._columns = []
        self._empty = None

        label_panel = QWidget()
        label_panel.setFixedWidth(220)
        label_layout = QVBoxLayout(label_panel)
        label_layout.setContentsMargins(0, 0, 0, 0)
        label_layout.setSpacing(0)
        heading = QLabel("Voices and couplers")
        heading.setFixedHeight(self._HEADER_HEIGHT)
        label_layout.addWidget(heading)

        matrix_content = QWidget()
        matrix_layout = QGridLayout(matrix_content)
        matrix_layout.setContentsMargins(0, 0, 0, 0)
        matrix_layout.setHorizontalSpacing(self._SPACING)
        matrix_layout.setVerticalSpacing(0)
        self._matrix_content = matrix_content
        self._grid = matrix_layout
        row_specs = self._row_specs(
            sections, unassigned_voices, couplers, tremolos
        )
        self._row_specs_cache = row_specs
        ordinal = 0
        for row, (kind, label, route_kind, route_id) in enumerate(row_specs, 1):
            if kind == "section":
                section = QLabel(label)
                section.setFixedHeight(self._SECTION_HEIGHT)
                label_layout.addWidget(section)
                # Holds the section row's height in the grid.
                divider = QWidget()
                divider.setFixedHeight(self._SECTION_HEIGHT)
                matrix_layout.addWidget(divider, row, 0)
            else:
                route_label = QLabel(label)
                apply_stripe(route_label, ordinal)
                ordinal += 1
                route_label.setFixedHeight(self._ROUTE_HEIGHT)
                route_label.setToolTip(
                    f"{route_kind.capitalize()} routing identifier: {route_id}"
                )
                label_layout.addWidget(route_label)

        for stage in stages:
            self._build_column(stage, len(self._columns))
        self._columns_changed()

        total_height = self._HEADER_HEIGHT + sum(
            self._SECTION_HEIGHT
            if spec[0] == "section"
            else self._ROUTE_HEIGHT
            for spec in row_specs
        )
        label_panel.setFixedHeight(total_height)
        matrix_content.setFixedHeight(total_height)
        label_panel.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
        )

        scroll = QScrollArea()
        scroll.setWidgetResizable(False)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(matrix_content)
        scroll.setFixedHeight(total_height + scroll.frameWidth() * 2)
        self._matrix_row.addWidget(label_panel)
        self._matrix_row.addWidget(scroll, 1)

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
        removed = self._columns.pop(index)
        for widget in (removed.header, *(cell for _, cell, _, _ in removed.cells)):
            grid.removeWidget(widget)
            widget.hide()
            widget.deleteLater()
        for column_index in range(index, len(self._columns)):
            column = self._columns[column_index]
            grid.removeWidget(column.header)
            grid.addWidget(column.header, 0, column_index)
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
        return self._grid

    def _build_column(self, stage: CrescendoStage, column: int) -> None:
        grid = self._grid
        stage_header = QWidget()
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
        grid.addWidget(stage_header, 0, column)
        entry = _Column(stage.stage_id, stage_header, stage_label, remove_button)
        self._number_column(entry, column)

        parent = self._matrix_content
        ordinal = -1
        for row, (kind, _label, route_kind, route_id) in enumerate(
            self._row_specs_cache, 1
        ):
            if kind == "route":
                ordinal += 1
            if kind != "route" or route_kind is None or route_id is None:
                continue
            action = {
                "voice": stage.voice_actions,
                "coupler": stage.coupler_actions,
                "tremolo": stage.tremolo_actions,
            }[route_kind].get(route_id)
            checkbox = QCheckBox(parent)
            # Theme QSS centres the indicator in the fixed-size cell.
            checkbox.setObjectName("crescendo-cell")
            apply_stripe(checkbox, ordinal)
            checkbox.setFixedSize(self._STAGE_WIDTH, self._ROUTE_HEIGHT)
            checkbox.setToolTip("Unchecked: deactivate; checked: activate.")
            checkbox.setChecked(bool(action))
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
                self._grid.addWidget(self._empty, 0, 0, 1, 1)
            self._matrix_content.setFixedWidth(self._EMPTY_WIDTH)
            return
        if self._empty is not None:
            self._grid.removeWidget(self._empty)
            self._empty.hide()
            self._empty.deleteLater()
            self._empty = None
        self._matrix_content.setFixedWidth(
            count * self._STAGE_WIDTH + (count - 1) * self._SPACING
        )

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
        return specs

    def _clear_layout(self, layout: QHBoxLayout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
