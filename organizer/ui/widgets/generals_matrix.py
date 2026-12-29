from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from organizer.ui.widgets.locked import locked_voice_reason
from organizer.ui.widgets.stripes import apply_stripe
from organizer.models import Coupler, RegisterGeneral, Voice, midi_control_id, voice_label


class GeneralsMatrix(QWidget):
    trigger_requested = Signal(str, bool)
    assignment_requested = Signal(str, str)
    delete_requested = Signal(str)
    name_changed = Signal(str, str)
    route_state_changed = Signal(str, str, object, bool)

    _HEADER_HEIGHT = 72
    _SECTION_HEIGHT = 28
    _ROUTE_HEIGHT = 32
    _GENERAL_WIDTH = 156

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(4)
        self._matrix_row = QHBoxLayout()
        self._matrix_row.setContentsMargins(0, 0, 0, 0)
        self._matrix_row.setSpacing(0)
        self._layout.addLayout(self._matrix_row)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._cells: dict[tuple[str, str, object], QCheckBox] = {}

    def render(
        self,
        sections: list[tuple[str, list[Voice]]],
        unassigned_voices: list[Voice],
        couplers: list[tuple[Coupler, str]],
        generals: list[RegisterGeneral],
        unavailable_voice_ids: set[int],
        unavailable_coupler_keys: set[tuple[str, str, int]],
        active_general_id: str | None,
        *,
        tremolos: list[tuple[str, str]] = (),
        aux: list[tuple[str, list[tuple[str, str]]]] = (),
        unavailable_aux: set[str] = frozenset(),
    ) -> None:
        """``tremolos``: (keyboard id, keyboard name) of each Tremolo row.
        ``aux``: (section title, [(switch key, row label)]) of the Floating
        Division and accessory rows."""
        self._clear_layout(self._matrix_row)
        self._cells = {}
        label_panel = QWidget()
        label_panel.setFixedWidth(250)
        label_layout = QVBoxLayout(label_panel)
        label_layout.setContentsMargins(0, 0, 0, 0)
        label_layout.setSpacing(0)
        heading = QLabel("Registers and couplers")
        heading.setFixedHeight(self._HEADER_HEIGHT)
        label_layout.addWidget(heading)

        matrix_content = QWidget()
        matrix_layout = QGridLayout(matrix_content)
        matrix_layout.setContentsMargins(0, 0, 0, 0)
        matrix_layout.setHorizontalSpacing(2)
        matrix_layout.setVerticalSpacing(0)
        row_specs = self._row_specs(
            sections,
            unassigned_voices,
            couplers,
            unavailable_voice_ids,
            unavailable_coupler_keys,
            tremolos,
            aux,
            unavailable_aux,
        )
        locked = {
            voice.voice_id
            for voices in (*(v for _, v in sections), unassigned_voices)
            for voice in voices if voice.locked
        }
        column_count = max(1, len(generals))
        ordinal = 0
        for row, (kind, label, route_kind, route_id, unavailable) in enumerate(
            row_specs, 1
        ):
            if kind == "section":
                section = QLabel(label)
                section.setFixedHeight(self._SECTION_HEIGHT)
                label_layout.addWidget(section)
                divider = QWidget()
                divider.setFixedHeight(self._SECTION_HEIGHT)
                matrix_layout.addWidget(divider, row, 0, 1, column_count)
                continue

            route_label = QLabel(
                f"{label} (Unavailable)" if unavailable else label
            )
            route_label.setFixedHeight(self._ROUTE_HEIGHT)
            apply_stripe(route_label, ordinal)
            ordinal += 1
            route_label.setToolTip(
                ("The built-in sound engine is off." if unavailable else label)
                if route_kind == "aux" else
                f"{route_kind.capitalize()} routing identifier: {route_id}"
                + (
                    f"; {locked_voice_reason()}."
                    if route_kind == "voice" and route_id in locked else
                    "; not on any keyboard, or the host MIDI port is down."
                    if unavailable
                    else ""
                )
            )
            label_layout.addWidget(route_label)

        if not generals:
            empty = QLabel("Add a General to create a saved register combination.")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            matrix_layout.addWidget(empty, 0, 0, 1, 1)
            matrix_content.setFixedWidth(260)
        else:
            for column, general in enumerate(generals):
                header = QWidget()
                active = general.general_id == active_general_id
                if active:
                    header.setObjectName("activeGeneralHeader")
                header_layout = QVBoxLayout(header)
                header_layout.setContentsMargins(3, 2, 3, 2)
                header_layout.setSpacing(2)
                name_editor = QLineEdit(general.name)
                name_editor.setPlaceholderText("General name")
                name_editor.setToolTip("Edit General name")
                name_editor.editingFinished.connect(
                    self._name_callback(general.general_id, name_editor)
                )
                header_layout.addWidget(name_editor)

                actions = QHBoxLayout()
                actions.setContentsMargins(0, 0, 0, 0)
                trigger = QCheckBox("Active")
                trigger.setChecked(active)
                trigger.setToolTip(
                    "Deactivate this General and restore manual control"
                    if active
                    else "Activate this General"
                )
                trigger.toggled.connect(
                    self._trigger_callback(general.general_id)
                )
                trigger.setContextMenuPolicy(
                    Qt.ContextMenuPolicy.CustomContextMenu
                )
                trigger.customContextMenuRequested.connect(
                    lambda _position, general_id=general.general_id,
                    name=general.name: self.assignment_requested.emit(
                        midi_control_id("general", general_id), name
                    )
                )
                delete = QPushButton("Delete")
                delete.setToolTip(f'Delete General "{general.name}"')
                delete.clicked.connect(
                    self._delete_callback(general.general_id)
                )
                actions.addWidget(trigger)
                actions.addWidget(delete)
                header_layout.addLayout(actions)
                header.setFixedSize(self._GENERAL_WIDTH, self._HEADER_HEIGHT)
                matrix_layout.addWidget(header, 0, column)

                cell_ordinal = -1
                for row_index, (
                    kind,
                    _,
                    route_kind,
                    route_id,
                    _,
                ) in enumerate(row_specs, 1):
                    if kind == "route":
                        cell_ordinal += 1
                    if kind != "route" or route_kind is None or route_id is None:
                        continue
                    enabled = {
                        "voice": general.voice_states,
                        "coupler": general.coupler_states,
                        "tremolo": general.tremolo_states,
                        "aux": general.aux_states,
                    }[route_kind].get(route_id, False)
                    checkbox = QCheckBox()
                    self._cells[(general.general_id, route_kind, route_id)] = checkbox
                    checkbox.setChecked(enabled)
                    checkbox.setToolTip(
                        f"Include in {general.name}"
                    )
                    if route_kind == "voice" and route_id in locked:
                        checkbox.setEnabled(False)
                        checkbox.setToolTip(locked_voice_reason())
                    checkbox.toggled.connect(
                        lambda value, general_id=general.general_id,
                        item_kind=route_kind, identifier=route_id:
                            self.route_state_changed.emit(
                                general_id, item_kind, identifier, value
                            )
                    )
                    cell = QWidget()
                    apply_stripe(cell, cell_ordinal)
                    cell.setFixedSize(self._GENERAL_WIDTH, self._ROUTE_HEIGHT)
                    cell_layout = QHBoxLayout(cell)
                    cell_layout.setContentsMargins(0, 0, 0, 0)
                    cell_layout.addWidget(
                        checkbox, 0, Qt.AlignmentFlag.AlignCenter
                    )
                    matrix_layout.addWidget(cell, row_index, column)

            matrix_content.setFixedWidth(
                len(generals) * self._GENERAL_WIDTH
                + max(0, len(generals) - 1) * 2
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

    def cell(
        self, general_id: str, kind: str, identifier: object
    ) -> QCheckBox | None:
        """The route checkbox of one General (tests and in-place sync)."""
        return self._cells.get((general_id, kind, identifier))

    def _name_callback(
        self, general_id: str, editor: QLineEdit
    ) -> Callable[[], None]:
        def update_name() -> None:
            self.name_changed.emit(general_id, editor.text())

        return update_name

    def _trigger_callback(
        self, general_id: str
    ) -> Callable[[bool], None]:
        def trigger(enabled: bool) -> None:
            self.trigger_requested.emit(general_id, enabled)

        return trigger

    def _delete_callback(self, general_id: str) -> Callable[[], None]:
        def delete() -> None:
            self.delete_requested.emit(general_id)

        return delete

    @staticmethod
    def _row_specs(
        sections: list[tuple[str, list[Voice]]],
        unassigned_voices: list[Voice],
        couplers: list[tuple[Coupler, str]],
        unavailable_voice_ids: set[int],
        unavailable_coupler_keys: set[tuple[str, str, int]],
        tremolos: list[tuple[str, str]] = (),
        aux: list[tuple[str, list[tuple[str, str]]]] = (),
        unavailable_aux: set[str] = frozenset(),
    ) -> list[tuple[str, str, str | None, object | None, bool]]:
        specs: list[tuple[str, str, str | None, object | None, bool]] = []
        for section_name, voices in sections:
            specs.append(("section", section_name, None, None, False))
            specs.extend(
                (
                    "route",
                    voice_label(voice),
                    "voice",
                    voice.voice_id,
                    voice.voice_id in unavailable_voice_ids,
                )
                for voice in voices
            )
        if unassigned_voices:
            specs.append(("section", "Unassigned registers", None, None, False))
            specs.extend(
                (
                    "route",
                    voice_label(voice),
                    "voice",
                    voice.voice_id,
                    voice.voice_id in unavailable_voice_ids,
                )
                for voice in unassigned_voices
            )
        if couplers:
            specs.append(("section", "Couplers", None, None, False))
            specs.extend(
                (
                    "route",
                    label,
                    "coupler",
                    coupler.key,
                    coupler.key in unavailable_coupler_keys,
                )
                for coupler, label in couplers
            )
        if tremolos:
            specs.append(("section", "Tremolo", None, None, False))
            specs.extend(
                ("route", label, "tremolo", keyboard_id, False)
                for keyboard_id, label in tremolos
            )
        for title, rows in aux:
            specs.append(("section", title, None, None, False))
            specs.extend(
                ("route", label, "aux", key, key in unavailable_aux)
                for key, label in rows
            )
        return specs

    def _clear_layout(self, layout: QHBoxLayout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
