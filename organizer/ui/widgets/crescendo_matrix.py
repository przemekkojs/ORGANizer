from collections.abc import Callable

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

from organizer.models import (
    CrescendoStage,
    Coupler,
    MAX_CRESCENDO_STAGES,
    Voice,
    voice_label,
)


class CrescendoMatrix(QWidget):
    add_stage_requested = Signal()
    remove_stage_requested = Signal(str)
    routing_changed = Signal(str, str, object, int)

    _HEADER_HEIGHT = 48
    _SECTION_HEIGHT = 28
    _ROUTE_HEIGHT = 32
    _STAGE_WIDTH = 58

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

    def render(
        self,
        sections: list[tuple[str, list[Voice]]],
        unassigned_voices: list[Voice],
        couplers: list[tuple[Coupler, str]],
        stages: list[CrescendoStage],
    ) -> None:
        self._clear_layout(self._matrix_row)
        self.add_stage_button.setEnabled(len(stages) < MAX_CRESCENDO_STAGES)

        label_panel = QWidget()
        label_panel.setFixedWidth(220)
        label_layout = QVBoxLayout(label_panel)
        label_layout.setContentsMargins(0, 0, 0, 0)
        label_layout.setSpacing(0)
        heading = QLabel("Voices and couplers")
        heading.setFixedHeight(self._HEADER_HEIGHT)
        heading.setStyleSheet("font-weight: 600;")
        label_layout.addWidget(heading)

        matrix_content = QWidget()
        matrix_layout = QGridLayout(matrix_content)
        matrix_layout.setContentsMargins(0, 0, 0, 0)
        matrix_layout.setHorizontalSpacing(2)
        matrix_layout.setVerticalSpacing(0)
        row_specs = self._row_specs(sections, unassigned_voices, couplers)
        column_count = max(1, len(stages))
        for row, (kind, label, route_kind, route_id) in enumerate(row_specs, 1):
            if kind == "section":
                section = QLabel(label)
                section.setFixedHeight(self._SECTION_HEIGHT)
                section.setStyleSheet(
                    "font-weight: 600; border-top: 1px solid palette(mid); "
                    "padding-top: 3px;"
                )
                label_layout.addWidget(section)
                divider = QWidget()
                divider.setFixedHeight(self._SECTION_HEIGHT)
                divider.setStyleSheet("border-top: 1px solid palette(mid);")
                matrix_layout.addWidget(divider, row, 0, 1, column_count)
            else:
                route_label = QLabel(label)
                route_label.setFixedHeight(self._ROUTE_HEIGHT)
                route_label.setToolTip(
                    f"{route_kind.capitalize()} routing identifier: {route_id}"
                )
                label_layout.addWidget(route_label)

        if not stages:
            empty = QLabel("No stages configured.")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            matrix_layout.addWidget(empty, 0, 0, 1, 1)
            matrix_content.setFixedWidth(180)
        else:
            for column, stage in enumerate(stages):
                stage_header = QWidget()
                stage_layout = QVBoxLayout(stage_header)
                stage_layout.setContentsMargins(1, 0, 1, 2)
                stage_layout.setSpacing(0)
                stage_label = QLabel(str(column))
                stage_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
                stage_label.setToolTip(f"Crescendo value {column}")
                remove_button = QPushButton("-")
                remove_button.setFixedSize(26, 22)
                remove_button.setToolTip(f"Remove Crescendo stage {column}")
                remove_button.clicked.connect(
                    self._stage_removal_callback(stage.stage_id)
                )
                stage_layout.addWidget(stage_label)
                stage_layout.addWidget(remove_button, 0, Qt.AlignmentFlag.AlignCenter)
                stage_header.setFixedSize(self._STAGE_WIDTH, self._HEADER_HEIGHT)
                matrix_layout.addWidget(stage_header, 0, column)

                for row_index, spec in enumerate(row_specs, 1):
                    kind = spec[0]
                    route_kind = spec[2]
                    route_id = spec[3]
                    if kind != "route" or route_kind is None or route_id is None:
                        continue
                    action = (
                        stage.voice_actions.get(route_id)
                        if route_kind == "voice"
                        else stage.coupler_actions.get(route_id)
                    )
                    checkbox = QCheckBox()
                    checkbox.setToolTip(
                        "Unchecked: deactivate; checked: activate."
                    )
                    checkbox.setChecked(bool(action))
                    checkbox.stateChanged.connect(
                        lambda value, stage_id=stage.stage_id, kind=route_kind,
                        identifier=route_id: self.routing_changed.emit(
                            stage_id, kind, identifier, value
                        )
                    )
                    cell = QWidget()
                    cell.setFixedSize(self._STAGE_WIDTH, self._ROUTE_HEIGHT)
                    cell_layout = QHBoxLayout(cell)
                    cell_layout.setContentsMargins(0, 0, 0, 0)
                    cell_layout.addWidget(checkbox, 0, Qt.AlignmentFlag.AlignCenter)
                    matrix_layout.addWidget(cell, row_index, column)

            matrix_content.setFixedWidth(
                len(stages) * self._STAGE_WIDTH + max(0, len(stages) - 1) * 2
            )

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

    def _stage_removal_callback(self, stage_id: str) -> Callable[[], None]:
        def remove_stage() -> None:
            self.remove_stage_requested.emit(stage_id)

        return remove_stage

    @staticmethod
    def _row_specs(
        sections: list[tuple[str, list[Voice]]],
        unassigned_voices: list[Voice],
        couplers: list[tuple[Coupler, str]],
    ) -> list[tuple[str, str, str | None, object | None]]:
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
        return specs

    def _clear_layout(self, layout: QHBoxLayout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
