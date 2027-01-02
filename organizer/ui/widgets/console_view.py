"""The Console as a widget: the performance screen.

``MainWindow`` owns it (``ui/panels/console_panel.py``); actions go back to the
window. Logic that can be Qt-free lives in ``organizer.ui.console_layout`` and
``organizer.services.combination_controller``.
"""

from __future__ import annotations

from itertools import groupby

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from organizer.models import (
    REGISTRATION_NUMBERS,
    PISTONS,
    random_control_id,
    VoiceType,
    combination_controls,
    registration_controls,
    midi_control_id,
    voice_label,
)
from organizer.models.aux_registers import ALL_KEYBOARDS, couple_key, stop_key
from organizer.services.organ_components.cancelers import GROUP_KINDS
from organizer.ui import aux_labels
from organizer.ui.console_split import split_console
from organizer.ui.render_scope import Panel
from organizer.ui.console_layout import (
    GROUP_MIN_WIDTH,
    SOSTENUTO_GAP,
    coupler_cells,
    MIN_DIGIT_SIDE,
    digit_square_side,
    side_block_width,
    group_reserve_columns,
    SWITCH_RESERVE_COLUMNS,
    SWITCH_SIZE,
    console_voice_order,
    fit,
)
from organizer.ui.coupler_order import ordered_coupler_groups
from organizer.ui.labels import coupler_label
from organizer.ui.panels import aux_menu
from organizer.ui.widgets.console_toggle import (
    ArrowButton,
    ConsoleToggle,
    GroupSwitchTile,
    SWITCHES,
    coupler_variant,
)

GAP = 4
HEADER_HEIGHT = 30
BUTTON_WIDTH = 96  # fits "Trigger" with margin
COMB_BUTTON_WIDTH = 72  # Combinations panel buttons ("+1000", "Trigger")
COMB_ROW_HEIGHT = 34
PISTON_WIDTH = 56  # HR and the six pistons beside the Generals
SPREAD_MAX_WIDTH = 1200
PANEL_EXTRA_HEIGHT = 44  # frame + caption of one titled panel
VOICES_PADDING = 12
ACTIVE_TOGGLE_SIZE = 50
CONSOLE_MARGIN = 48  # scroll content margins + panel frames
GROUP_GAP = GAP * 3
# Extra space between stacked register groups (Fonds / Anches / Accessoires)
# and between coupler blocks; no captions, only the gap separates them.
SECTION_SPACING = GAP * 2
# Pixels between two stacked grids: layout spacing on both sides + the gap.
SECTION_GAP = SECTION_SPACING + 2 * GAP
# Tile columns reserved for the R/M/A/F switch row (four 30 px tiles): every
# keyboard group is at least this many tiles wide, even with fewer registers.
CANCELER_TILES = SWITCH_RESERVE_COLUMNS
GROUP_BUTTON_WIDTH = 28  # "<" / ">" in a group header
MINUS = "\u2212"


def _coupler_group(coupler) -> object:
    """Unison, super, sub, or (bass and melody together) the edge couplers."""
    return coupler.octave_shift if coupler.mode == "all" else "edge"


def _panel(title: str, name: str) -> QGroupBox:
    """Titled section panel; the caption is styled small by console.qss."""
    box = QGroupBox(title)
    box.setObjectName(name)
    return box


def _spread(widgets, max_width: int = SPREAD_MAX_WIDTH) -> QWidget:
    """Row of fixed-size widgets; only the gaps between them grow."""
    row = QWidget()
    row.setMaximumWidth(max_width)
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(GAP * 2)
    for index, widget in enumerate(widgets):
        if index:
            layout.addStretch(1)
        layout.addWidget(widget)
    return row


REGISTRATION_WIDTH = 18  # 0..5 and X fit the narrowest keyboard group


def _centered(layout: QVBoxLayout, widget: QWidget) -> None:
    layout.addWidget(widget, 0, Qt.AlignmentFlag.AlignHCenter)


class ConsoleView(QWidget):
    def __init__(self, window, side: int = 0) -> None:
        """``side`` 0 is the main window's Console, 1 the second window."""
        super().__init__()
        self._window = window
        self._side = side
        self.console_concert_button = None
        self.console_profile_label: QLabel | None = None
        self._console_voice_toggles: dict[int, list[ConsoleToggle]] = {}
        self._console_coupler_toggles: dict[tuple, list[ConsoleToggle]] = {}
        self._console_canceler_toggles: dict[tuple[str, str], GroupSwitchTile] = {}
        self._console_tremolo_toggles: dict[str, list[ConsoleToggle]] = {}
        # Floating Division and accessory tiles, by switch key.
        self._console_aux_toggles: dict[str, list[ConsoleToggle]] = {}
        self._console_floating_blocks: list[tuple] = []
        self._console_registration_buttons: dict[str, list[QPushButton]] = {}
        self._console_fingerprint_value: tuple | None = None
        # Per keyboard: sizes of its non-empty sub-groups (Fonds, Anches,
        # Accessoires); per coupler block (destination keyboard): its size.
        self._console_group_counts: list[list[int]] = []
        self._console_coupler_counts: list[int] = []
        self._console_fixed_height = 0
        self._console_built = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._console_scroll = QScrollArea()
        self._console_scroll.setObjectName("console-scroll")
        self._console_scroll.setWidgetResizable(True)
        self._console_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self._console_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._console_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        layout.addWidget(self._console_scroll)

    @property
    def organ_service(self):
        return self._window.organ_service

    @property
    def midi_service(self):
        return self._window.midi_service

    def _console_content(self) -> tuple[list[str], list]:
        """This window's keyboards (Console order) and couplers."""
        organ = self.organ_service
        state = organ.state
        order = list(organ.console_keyboard_order())
        known = {k.object_id for k in state.keyboards}
        couplers = [c for c in state.couplers
                    if c.source_id in known and c.destination_id in known]
        if self._window.second_console is None and self._side == 0:
            return order, couplers
        return split_console(order, couplers)[self._side]

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        # After the layout has sized the scroll area under the title row.
        QTimer.singleShot(0, self, self._console_apply_scale)

    def rebuild(self) -> None:
        self._console_build()

    def refresh_states(self) -> None:
        """Incremental update; structural changes rebuild the layout."""
        if not self._console_built:
            return
        if self._console_fingerprint() != self._console_fingerprint_value:
            self._console_build()
            return
        self._console_update_states()

    def _console_fingerprint(self) -> tuple:
        organ = self.organ_service
        state = organ.state
        return (
            self._window._console_size(),
            organ.active_profile_name,
            tuple(organ.console_keyboard_order()),
            tuple(
                (k.object_id, k.name, k.swell_id,
                 tuple(v.voice_id for v in organ.voices_for_keyboard(k.object_id)))
                for k in state.keyboards
            ),
            tuple(
                (v.voice_id, v.name, v.voice_type, v.footage, v.anches)
                for v in state.voices.values()
            ),
            tuple(c.key for c in state.couplers),
            tuple((g.general_id, g.name) for g in state.generals),
            len(state.swells),
            len(state.general_swells),
            len(state.crescendo_stages),
            self._window.second_console is not None,
            state.floating_enabled,
            # The section's switches: which exist and which can be heard.
            tuple(
                (key, organ.aux_available(key)) for key in sorted(state.aux)
            ) if aux_labels.shown() else (),
        )

    # ------------------------------------------------------------------ build
    def _console_build(self) -> None:
        organ = self.organ_service
        state = organ.state
        generals = list(state.generals)
        self._console_voice_toggles = {}
        self._console_header_sliders: dict[str, tuple] = {}
        self._console_coupler_toggles = {}
        self._console_canceler_toggles = {}
        self._console_sostenuto_toggles: dict[str, GroupSwitchTile] = {}
        self._console_tremolo_toggles = {}
        self._console_aux_toggles = {}
        self._console_floating_blocks = []
        self._console_registration_buttons = {}
        # Per keyboard: its stacked (grid, toggles) sub-groups.
        self._console_voice_grids: list[
            list[tuple[QGridLayout, list[ConsoleToggle]]]
        ] = []
        self._console_general_count = len(generals)
        self._console_gc_button = None

        content = QWidget()
        content.setObjectName("console-content")
        root = QVBoxLayout(content)
        root.setSpacing(GAP * 2)

        # Above the scroll area, so it stays at the window's edges.
        self._console_build_title(organ.active_profile_name or "")
        fixed = []
        if not self._side:
            aids = self._window._console_build_aids()
            self._console_add_concert_button(aids.layout())
            root.addWidget(aids)
            fixed.append(aids)
            harmonizer = self._window._console_build_harmonizer()
            if harmonizer is not None:
                root.addWidget(harmonizer)
                fixed.append(harmonizer)
        combos = self._console_build_combinations()
        root.addWidget(combos)
        fixed.append(combos)
        generals_panel = self._console_build_generals(generals)
        root.addWidget(generals_panel)
        fixed.append(generals_panel)

        keyboard_ids, couplers = self._console_content()
        # A split half with no couplers has no Couplers panel.
        couplers_panel = self._window.second_console is None or bool(couplers)
        if couplers_panel:
            root.addWidget(self._console_build_couplers(generals, couplers), 0)
        else:
            self._console_coupler_counts = []
            self._console_coupler_blocks = []
        # The Floating Division is the main window's alone.
        floating_height = 0
        if (not self._side and state.floating_enabled and aux_labels.shown()
                and state.keyboards):
            floating, caption_height = self._console_build_floating(generals)
            root.addWidget(floating, 0)
            floating_height = PANEL_EXTRA_HEIGHT + caption_height + GAP * 4
        root.addWidget(self._console_build_general_cancelers(generals), 0)
        root.addWidget(self._console_build_voices(generals, keyboard_ids), 0)
        # The R/M/A/F rows are fixed 30 px (not grid-sized): they count in the
        # fixed height, the General row plus one per-keyboard row when any.
        self._console_extra_rows = 0
        # General R/M/A/F row; per keyboard its row and the 0..5, X row.
        switch_rows_height = SWITCH_SIZE + (
            2 * (SWITCH_SIZE + GAP) if self._console_group_counts else 0
        )
        bottom = self._console_build_bottom()
        root.addWidget(bottom)
        fixed.append(bottom)
        root.addStretch(1)

        self._console_fixed_height = (
            sum(widget.sizeHint().height() for widget in fixed)
            + HEADER_HEIGHT
            + GAP * 2 * 6
            + 16
            # titled panels (Couplers, Voice cancellers) and Voices padding
            + (1 + couplers_panel) * PANEL_EXTRA_HEIGHT
            + 2 * VOICES_PADDING
            + switch_rows_height
            # the GC row of the Couplers panel
            + couplers_panel * (COMB_ROW_HEIGHT + GAP)
            + floating_height
        )
        old = self._console_scroll.takeWidget()
        if old is not None:
            old.deleteLater()
        self._console_scroll.setWidget(content)
        self._console_fingerprint_value = self._console_fingerprint()
        self._console_built = True
        self._console_update_states()
        self._console_apply_scale()

    def _console_build_title(self, name: str) -> None:
        """The instrument name; built once."""
        if self.console_profile_label is not None:
            self.console_profile_label.setText(name)
            return
        label = QLabel(name)
        label.setObjectName("console-profile-name")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        font = QFont(label.font())
        font.setCapitalization(QFont.Capitalization.AllUppercase)
        label.setFont(font)
        self.console_profile_label = label
        self.layout().insertWidget(0, label)
        self.set_concert(self._window.concert_mode)

    def _console_add_concert_button(self, row: QHBoxLayout) -> None:
        """At the right end of the playing aids row."""
        button = QPushButton("Concert mode")
        button.setObjectName("concert-mode")
        button.setCheckable(True)
        button.setChecked(self._window.concert_mode)
        button.setToolTip("Full screen with only the Console (Esc leaves)")
        button.toggled.connect(self._window._set_concert_mode)
        self.console_concert_button = button
        row.addWidget(button)

    def set_concert(self, enabled: bool) -> None:
        """Concert mode shows no instrument name and gives its height back."""
        if self.console_profile_label is not None:
            self.console_profile_label.setVisible(not enabled)
            QTimer.singleShot(0, self, self._console_apply_scale)

    def _console_build_combinations(self) -> QWidget:
        """Digit squares | number, active and actions | step and truncate grid."""
        controller = self._window._combination_controller
        box = _panel("Combinations", "console-combinations")
        layout = QVBoxLayout(box)
        layout.setSpacing(GAP * 2)
        names = combination_controls()

        def button(label, name, action, *parts, primary=False,
                   width=COMB_BUTTON_WIDTH, height=COMB_ROW_HEIGHT) -> QPushButton:
            control_id = midi_control_id("combination", *parts)
            assert control_id in names
            widget = QPushButton(label)
            widget.setObjectName(name)
            widget.setFixedSize(width, height)
            if width == height:
                widget.setProperty("compact", True)  # no side padding (console.qss)
            if primary:
                widget.setProperty("role", "confirm")
            widget.clicked.connect(
                lambda checked=False, act=action, cid=control_id: (
                    act(),
                    self.midi_service.pulse_control_output(cid),
                )
            )
            return widget

        def step(amount: int) -> QPushButton:
            return button(
                f"{amount:+d}".replace("-", MINUS),
                f"console-comb-step-{amount}",
                lambda value=amount: controller.adjust(value, trigger=False),
                "step", amount,
            )

        # Four rows of COMB_ROW_HEIGHT: the right-hand block; the digits take
        # half of it.
        block_height = 4 * COMB_ROW_HEIGHT + 3 * GAP
        # Four quarters, one for each of S X R T.
        bar_width = 4 * COMB_BUTTON_WIDTH + 3 * GAP

        self.console_comb_number = QLabel()
        self.console_comb_number.setObjectName("console-comb-number")
        self.console_comb_number.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.console_comb_number.setFixedSize(
            bar_width, 2 * COMB_ROW_HEIGHT + GAP
        )
        self.console_comb_set = None
        self.console_comb_active = QLabel()
        self.console_comb_active.setObjectName("console-comb-active")
        self.console_comb_active.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.console_comb_active.setFixedSize(bar_width, COMB_ROW_HEIGHT)

        side = digit_square_side(block_height, SPREAD_MAX_WIDTH // 2, GAP)
        self._console_digit_buttons: list[QPushButton] = []
        digits = QGridLayout()
        digits.setSpacing(GAP)
        for digit in range(10):
            squares = (
                button(
                    str(digit), f"console-comb-digit-{digit}",
                    lambda value=digit: self._window._select_combination_digit(value),
                    "digit", digit, width=side, height=side,
                ),
                button(
                    f"T{digit}", f"console-comb-tdigit-{digit}",
                    lambda value=digit: controller.trigger_digit(value),
                    "trigger-digit", digit, width=side, height=side,
                ),
            )
            for row_index, square in enumerate(squares):
                digits.addWidget(square, row_index, digit)
                self._console_digit_buttons.append(square)

        middle = QGridLayout()
        middle.setSpacing(GAP)
        middle.addWidget(self.console_comb_number, 0, 0, 2, 4)
        middle.addWidget(self.console_comb_active, 2, 0, 1, 4)
        # S X R T: Set, Cancel, Reset, Trigger as one-letter squares, each
        # centred in a quarter of the number bar. Set shares its state with the
        # Combinations tab's checkbox (and its MIDI control); a digit then
        # saves into that slot.
        self.console_comb_set = QPushButton("S")
        self.console_comb_set.setObjectName("console-comb-set")
        self.console_comb_set.setToolTip("Set")
        self.console_comb_set.setCheckable(True)
        self.console_comb_set.setFixedSize(COMB_ROW_HEIGHT, COMB_ROW_HEIGHT)
        self.console_comb_set.setProperty("compact", True)
        self.console_comb_set.setProperty("role", "confirm")
        self.console_comb_set.setChecked(self._window._combination_set_mode)
        self.console_comb_set.toggled.connect(self._window._set_combination_set_mode)
        actions = [self.console_comb_set]
        for letter, word, action, part in (
            ("X", "Cancel", controller.cancel, "cancel"),
            ("R", "Reset", controller.reset, "reset"),
            ("T", "Trigger", controller.trigger, "trigger"),
        ):
            widget = button(
                letter, f"console-comb-{part}", action, part, primary=True,
                width=COMB_ROW_HEIGHT, height=COMB_ROW_HEIGHT,
            )
            widget.setToolTip(word)
            actions.append(widget)
        for column, widget in enumerate(actions):
            middle.setColumnMinimumWidth(column, COMB_BUTTON_WIDTH)
            middle.addWidget(widget, 3, column, Qt.AlignmentFlag.AlignHCenter)

        steps = QGridLayout()
        steps.setSpacing(GAP)
        steps.addWidget(button(
            "+", "console-comb-next",
            lambda: controller.adjust(1, trigger=True), "next", primary=True,
        ), 0, 0)
        steps.addWidget(button(
            MINUS, "console-comb-previous",
            lambda: controller.adjust(-1, trigger=True), "previous",
            primary=True,
        ), 1, 0)
        for column, amount in enumerate((10, 100, 1000), start=1):
            steps.addWidget(step(amount), 0, column)
            steps.addWidget(step(-amount), 1, column)
        for column, (label, divisor) in enumerate((
            ("___0", 10), ("__0x", 100), ("_0xx", 1000), ("0xxx", 0)
        )):
            steps.addWidget(button(
                label, f"console-comb-truncate-{divisor}",
                lambda value=divisor: controller.truncate(value),
                "truncate", divisor,
            ), 2, column)

        row = QWidget()
        row_layout = QGridLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(GAP * 3)
        inner = []
        for part in (digits, middle, steps):
            # Each part keeps its own height, top-aligned (the digits stay
            # half as tall as the right-hand block).
            content = QWidget()
            part.setContentsMargins(0, 0, 0, 0)
            content.setLayout(part)
            inner.append(content)
        # The side holders are equally wide (digits right-aligned, steps
        # left-aligned), so the number field is centred on the whole row.
        side = side_block_width(inner[0].sizeHint().width(),
                                inner[2].sizeHint().width())
        self._console_comb_sizes = (block_height, bar_width,
                                    inner[2].sizeHint().width())
        self._console_side_holders: list[QWidget] = []
        for content, alignment in ((inner[0], Qt.AlignmentFlag.AlignRight),
                                   (inner[1], None),
                                   (inner[2], Qt.AlignmentFlag.AlignLeft)):
            if alignment is None:
                self._console_comb_middle = content
                continue
            holder = QWidget()
            holder.setFixedWidth(side)
            self._console_side_holders.append(holder)
            holder_layout = QHBoxLayout(holder)
            holder_layout.setContentsMargins(0, 0, 0, 0)
            holder_layout.addWidget(
                content, 0, alignment | Qt.AlignmentFlag.AlignTop)
        self._console_comb_row = row_layout
        self._console_comb_stacked: bool | None = None
        self._console_place_combinations(stacked=False)
        _centered(layout, row)
        self._console_update_combination_display()
        return box

    def _console_place_combinations(self, stacked: bool) -> None:
        """One row: digits | number | steps. When that does not fit, the
        number and its buttons go above the digits and the steps."""
        if stacked == self._console_comb_stacked:
            return
        self._console_comb_stacked = stacked
        grid = self._console_comb_row
        digits, steps = self._console_side_holders
        middle = self._console_comb_middle
        for widget in (digits, middle, steps):
            grid.removeWidget(widget)
        top = Qt.AlignmentFlag.AlignTop
        if stacked:
            grid.addWidget(middle, 0, 0, 1, 2,
                           top | Qt.AlignmentFlag.AlignHCenter)
            grid.addWidget(digits, 1, 0, top)
            grid.addWidget(steps, 1, 1, top)
        else:
            for column, widget in enumerate((digits, middle, steps)):
                grid.addWidget(widget, 0, column, top)

    def _console_update_combination_display(self) -> None:
        if getattr(self, "console_comb_number", None) is None:
            return
        controller = self._window._combination_controller
        self.console_comb_number.setText(f"{controller.number:04d}")
        active = controller.active
        self.console_comb_active.setText(
            f"({active:04d})" if active is not None else ""
        )

    def _console_build_generals(self, generals) -> QWidget:
        box = _panel("Generals", "console-generals")
        layout = QVBoxLayout(box)
        active_id = self.organ_service.active_general_id
        self._console_hr_button = QPushButton("HR")
        self._console_hr_button.setObjectName("console-general-hr")
        self._console_hr_button.setProperty("role", "confirm")
        self._console_hr_button.setCheckable(True)
        self._console_hr_button.setChecked(active_id is None)
        self._console_hr_button.setFixedWidth(BUTTON_WIDTH)
        self._console_hr_button.clicked.connect(
            lambda checked=False: self._console_hand_registration()
        )
        self._console_general_buttons: list[QPushButton] = []
        buttons: list[QPushButton] = [self._console_hr_button]
        self._console_piston_buttons: dict[str, QPushButton] = {}
        for name in PISTONS:
            piston = QPushButton(name.upper())
            piston.setObjectName(f"console-piston-{name}")
            piston.setCheckable(True)
            piston.setFixedWidth(PISTON_WIDTH)
            piston.clicked.connect(
                lambda checked=False, item=name: self._console_trigger_piston(item))
            self._console_piston_buttons[name] = piston
            buttons.append(piston)
        for index, general in enumerate(generals):
            switch = QPushButton(general.name)
            switch.setObjectName(f"console-general-{index}")
            switch.setCheckable(True)
            switch.setChecked(general.general_id == active_id)
            switch.setFixedWidth(BUTTON_WIDTH)
            switch.clicked.connect(
                lambda checked=False, gid=general.general_id:
                    self._console_trigger_general(gid)
            )
            self._console_general_buttons.append(switch)
            buttons.append(switch)
        _centered(layout, _spread(buttons))
        return box

    def _console_build_couplers(self, generals, couplers) -> QWidget:
        """One block per destination keyboard (Console order), each on its
        own rows: unison, super, sub; separated by a gap only."""
        organ = self.organ_service
        state = organ.state
        panel = _panel("Couplers", "console-couplers")
        stack = QVBoxLayout(panel)
        stack.setSpacing(GAP)
        stack.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        gc = QPushButton("GC")
        gc.setObjectName("console-general-coupler")
        gc.setToolTip("General Coupler")
        gc.setProperty("role", "confirm")
        gc.setCheckable(True)
        gc.setFixedSize(BUTTON_WIDTH, COMB_ROW_HEIGHT)
        gc.clicked.connect(lambda checked=False: self._console_toggle_gc())
        self._console_gc_button = gc
        stack.addWidget(gc)
        keyboards = {k.object_id: k for k in state.keyboards}
        blocks = ordered_coupler_groups(couplers, organ.console_keyboard_order())
        self._console_coupler_counts = [
            [len(list(group)) for _kind, group in groupby(block, _coupler_group)]
            for block in blocks
        ]
        self._console_coupler_blocks: list[
            tuple[QGridLayout, list[ConsoleToggle]]
        ] = []
        for position, block in enumerate(blocks):
            if position:
                stack.addSpacing(SECTION_SPACING)
            grid = QGridLayout()
            grid.setObjectName(f"console-coupler-block-{block[0].destination_id}")
            grid.setSpacing(GAP)
            grid.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            block_toggles: list[ConsoleToggle] = []
            for index, coupler in enumerate(block):
                toggle = ConsoleToggle(
                    coupler_label(
                        keyboards[coupler.source_id],
                        keyboards[coupler.destination_id],
                        coupler.octave_shift,
                        coupler.mode,
                    ),
                    "coupler",
                    len(generals),
                    variant=coupler_variant(coupler.octave_shift, coupler.mode),
                    size=self._window._console_size(),
                )
                toggle.clicked_toggle.connect(
                    lambda item=coupler: self._console_toggle_coupler(item)
                )
                self._console_coupler_toggles.setdefault(coupler.key, []).append(toggle)
                block_toggles.append(toggle)
                grid.addWidget(toggle, 0, index)  # re-flowed by _console_apply_scale
            self._console_coupler_blocks.append((grid, block_toggles))
            stack.addLayout(grid)
        return panel

    def _console_aux_tile(self, key: str, label: str, name: str,
                          general_count: int,
                          variant: str | None = None) -> ConsoleToggle:
        """One switch of the Floating Division or an accessory."""
        toggle = ConsoleToggle(
            aux_labels.available_text(self.organ_service, key, label),
            "aux", general_count, variant=variant,
            size=self._window._console_size(),
        )
        toggle.setObjectName(name)
        toggle.clicked_toggle.connect(
            lambda item=key: self._console_toggle_aux(item))
        aux_menu.attach_aux_menu(self._window, toggle, key)
        self._console_aux_toggles.setdefault(key, []).append(toggle)
        return toggle

    def _console_build_floating(self, generals) -> tuple[QWidget, int]:
        """The fixed stops and one coupler switch per keyboard; returns the
        panel and the height of its caption."""
        organ = self.organ_service
        panel = _panel(aux_labels.FLOATING_TITLE, "console-floating")
        stack = QVBoxLayout(panel)
        stack.setSpacing(GAP)
        stack.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)

        def add_block(toggles, groups) -> None:
            grid = QGridLayout()
            grid.setSpacing(GAP)
            grid.setAlignment(
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            for index, toggle in enumerate(toggles):
                grid.addWidget(toggle, 0, index)  # re-flowed by _console_apply_scale
            stack.addLayout(grid)
            self._console_floating_blocks.append((grid, toggles, groups))

        stops = [
            self._console_aux_tile(
                stop_key(stop.voice_id), aux_labels.stop_label(stop),
                f"console-stop-{stop.voice_id}", len(generals), stop.voice_type)
            for stop in aux_labels.stops()
        ]
        # One group per stop name: the Chamades, then the Tubas.
        add_block(stops, [
            len(list(group)) for _name, group in
            groupby(aux_labels.stops(), lambda stop: stop.name)
        ])
        stack.addSpacing(SECTION_SPACING)
        caption = QLabel("Couple to")
        stack.addWidget(caption)
        keyboards = {k.object_id: k for k in organ.state.keyboards}
        couples = [
            self._console_aux_tile(
                couple_key(keyboard_id), keyboards[keyboard_id].name,
                f"console-couple-{keyboard_id}", len(generals), "coupler")
            for keyboard_id in organ.console_keyboard_order()
        ]
        couples.append(self._console_aux_tile(
            couple_key(ALL_KEYBOARDS), aux_labels.ALL_LABEL,
            "console-couple-all", len(generals), "coupler"))
        edges = [
            self._console_aux_tile(
                key, label, f"console-floating-{label.lower()}", len(generals),
                "coupler")
            for key, label in aux_labels.EDGE_SWITCHES
        ]
        add_block(couples + edges, [len(couples), len(edges)])
        return panel, caption.sizeHint().height() + GAP

    def _console_canceler_row(
        self, scope: str, generals, name: str
    ) -> QWidget:
        row = QWidget()
        row.setObjectName(name)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(GAP)
        prefix = "canceler-general-" if scope == "general" else "canceler-"
        for kind, letter, text in SWITCHES:
            toggle = GroupSwitchTile(letter)
            toggle.setObjectName(f"console-{prefix}{kind}")
            toggle.setToolTip(text)
            toggle.clicked_toggle.connect(
                lambda kind_item=kind, scope_item=scope:
                    self._console_toggle_canceler(kind_item, scope_item)
            )
            self._console_canceler_toggles[(kind, scope)] = toggle
            layout.addWidget(toggle)
        if scope != "general":
            # Sostenuto: set apart from the six canceller switches.
            layout.addSpacing(SOSTENUTO_GAP)
            sostenuto = GroupSwitchTile("S")
            sostenuto.setObjectName(f"console-sostenuto-{scope}")
            sostenuto.setToolTip("Sostenuto")
            sostenuto.clicked_toggle.connect(
                lambda item=scope: self._console_toggle_sostenuto(item))
            self._console_sostenuto_toggles[scope] = sostenuto
            layout.addWidget(sostenuto)
        layout.addStretch(1)
        return row

    def _console_build_general_cancelers(self, generals) -> QWidget:
        panel = _panel("Voice cancellers", "console-cancelers-general")
        layout = QVBoxLayout(panel)
        row = self._console_canceler_row(
            "general", generals, "console-cancelers-general-row"
        )
        # Random Voices: momentary, apart from the switches at the row's end.
        random_tile = GroupSwitchTile("RV")
        random_tile.setObjectName("console-random")
        random_tile.setCheckable(False)
        random_tile.setToolTip("Random voices")
        random_tile.clicked_toggle.connect(self._console_random)
        row.layout().addWidget(random_tile)
        layout.addWidget(row)
        return panel

    def _console_build_voices(self, generals, keyboard_ids) -> QWidget:
        organ = self.organ_service
        panel = QWidget()
        panel.setObjectName("console-voices")
        row = QHBoxLayout(panel)
        row.setContentsMargins(0, VOICES_PADDING, 0, VOICES_PADDING)
        row.setSpacing(GROUP_GAP)
        by_id = {k.object_id: k for k in organ.state.keyboards}
        order = organ.console_keyboard_order()
        self._console_group_counts = []
        for keyboard_id in keyboard_ids:
            position = order.index(keyboard_id)  # arrows use the whole order
            keyboard = by_id[keyboard_id]
            voices = console_voice_order(organ.voices_for_keyboard(keyboard_id))
            group = QWidget()
            group.setObjectName(f"console-group-{keyboard_id}")
            # Room for [<] name SLIDER [>] (fit() reserves the same columns).
            group.setMinimumWidth(GROUP_MIN_WIDTH)
            column = QVBoxLayout(group)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(GAP)
            header = QHBoxLayout()
            prev_button = ArrowButton("arrow-left", "Move keyboard left")
            prev_button.setObjectName("console-group-prev")
            prev_button.setEnabled(position > 0)
            next_button = ArrowButton("arrow-right", "Move keyboard right")
            next_button.setObjectName("console-group-next")
            next_button.setEnabled(position < len(order) - 1)
            for button in (prev_button, next_button):
                button.setFixedWidth(GROUP_BUTTON_WIDTH)
            prev_button.clicked.connect(
                lambda checked=False, kid=keyboard_id: self._console_move_group(kid, -1)
            )
            next_button.clicked.connect(
                lambda checked=False, kid=keyboard_id: self._console_move_group(kid, 1)
            )
            name = QLabel(keyboard.name)
            name.setObjectName("console-group-name")
            # The header never widens the group past its planned tiles.
            name.setToolTip(keyboard.name)
            name.setSizePolicy(
                QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
            )
            header.addWidget(prev_button)
            header.addWidget(name, 1)
            swell = next(
                (c for c in self.organ_service.state.swells if c.object_id == keyboard.swell_id),
                None,
            )
            if swell is not None:
                header.addWidget(self._console_header_slider(keyboard, swell), 2)
            header.addWidget(next_button)
            column.addLayout(header)
            column.addWidget(
                self._console_canceler_row(
                    keyboard_id, generals, f"console-cancelers-{keyboard_id}"
                )
            )
            column.addWidget(self._console_registration_row(keyboard_id))
            keyboard_grids: list[tuple[QGridLayout, list[ConsoleToggle]]] = []
            sizes: list[int] = []
            for key, members in (
                ("fonds", [v for v in voices if not v.anches]),
                ("anches", [v for v in voices if v.anches]),
            ):
                if not members:
                    continue
                section_toggles: list[ConsoleToggle] = []
                for voice in members:
                    label = voice_label(voice)
                    toggle = ConsoleToggle(
                        f"{label} (Unavailable)" if voice.locked else label,
                        "voice", len(generals),
                        variant=voice.voice_type.value,
                        size=self._window._console_size(),
                    )
                    toggle.setEnabled(not voice.locked)
                    toggle.clicked_toggle.connect(
                        lambda item=voice: self._console_toggle_voice(item)
                    )
                    self._console_voice_toggles.setdefault(
                        voice.voice_id, []
                    ).append(toggle)
                    section_toggles.append(toggle)
                keyboard_grids.append(self._console_section_grid(
                    column, f"console-{key}-{keyboard_id}", section_toggles,
                    bool(keyboard_grids),
                ))
                sizes.append(len(section_toggles))
            # Accessoires: always present (every keyboard has a Tremolo).
            tremolo = ConsoleToggle(
                "Tremolo", "tremolo", len(generals), size=self._window._console_size()
            )
            tremolo.clicked_toggle.connect(
                lambda kid=keyboard_id: self._console_toggle_tremolo(kid)
            )
            self._console_tremolo_toggles.setdefault(keyboard_id, []).append(tremolo)
            accessoires = [tremolo]
            if aux_labels.shown():
                accessoires += [
                    self._console_aux_tile(
                        key, label,
                        f"console-acc-{key.split(':')[1]}-{keyboard_id}",
                        len(generals))
                    for key, label in aux_labels.keyboard_accessories(keyboard)
                ]
            keyboard_grids.append(self._console_section_grid(
                column, f"console-accessoires-{keyboard_id}", accessoires,
                bool(keyboard_grids),
            ))
            sizes.append(len(accessoires))
            self._console_voice_grids.append(keyboard_grids)
            self._console_group_counts.append(sizes)
            column.addStretch(1)
            row.addWidget(group, 0, Qt.AlignmentFlag.AlignTop)
        row.addStretch(1)
        return panel

    def _console_registration_row(self, keyboard_id: str) -> QWidget:
        """0 (the hand), registrations 1-5 and X (the hand, cleared)."""
        row = QWidget()
        row.setObjectName(f"console-registrations-{keyboard_id}")
        # Fills the group's planned width, never widens it.
        row.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(GAP // 2)
        names = registration_controls(self.organ_service.state)
        buttons = []
        for index, label in enumerate("012345X"):
            control_id = midi_control_id("registration", keyboard_id, index)
            button = QPushButton(label)
            button.setObjectName(f"console-registration-{keyboard_id}-{index}")
            button.setProperty("compact", True)
            number = index in REGISTRATION_NUMBERS
            button.setProperty("registration", "number" if number else "accent")
            button.setCheckable(number)
            button.setFixedHeight(SWITCH_SIZE)
            button.setMinimumWidth(REGISTRATION_WIDTH)
            button.setMaximumWidth(SWITCH_SIZE)
            button.setToolTip(names[control_id])
            button.clicked.connect(
                lambda checked=False, cid=control_id, kid=keyboard_id, i=index: (
                    self._window._press_registration(kid, i),
                    self.midi_service.pulse_control_output(cid),
                )
            )
            self._window._make_midi_assignable(button, control_id, names[control_id])
            layout.addWidget(button)
            buttons.append(button)
        self._console_registration_buttons[keyboard_id] = buttons
        return row

    def _console_header_slider(self, keyboard, swell) -> QSlider:
        """The keyboard's swell next to its name (same handler as the bottom
        Swell sliders); it never widens the group."""
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setObjectName(f"console-group-swell-{keyboard.object_id}")
        slider.setRange(0, 127)
        slider.setValue(swell.value)
        slider.setToolTip(swell.name)
        slider.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        slider.setMinimumWidth(40)
        slider.valueChanged.connect(
            lambda value, item=swell:
                self._window._set_controller_value("Swell", item, value)
        )
        self._console_header_sliders[keyboard.object_id] = (swell, slider)
        return slider

    @staticmethod
    def _console_section_grid(
        column: QVBoxLayout, name: str, toggles: list, gap_before: bool
    ) -> tuple[QGridLayout, list]:
        """One stacked register group (no caption; a gap separates it)."""
        if gap_before:
            column.addSpacing(SECTION_SPACING)
        grid = QGridLayout()
        grid.setObjectName(name)
        grid.setSpacing(GAP)
        # Short groups stay left-aligned instead of spreading over the width.
        grid.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        for index, toggle in enumerate(toggles):
            grid.addWidget(toggle, 0, index)  # re-flowed by _console_apply_scale
        column.addLayout(grid)
        return grid, toggles

    def _console_build_bottom(self) -> QWidget:
        state = self.organ_service.state
        panel = QWidget()
        panel.setObjectName("console-bottom")
        layout = QHBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        self._console_controller_views: dict[str, tuple] = {}
        entries = []
        if state.crescendo is not None:
            entries.append(("console-crescendo", state.crescendo, True))
        # A swell assigned to a keyboard lives in that keyboard's header.
        in_header = {k.swell_id for k in state.keyboards if k.swell_id}
        entries += [
            (f"console-swell-{i}", c, False)
            for i, c in enumerate(state.swells)
            if c.object_id not in in_header
        ]
        entries += [
            (f"console-general-swell-{i}", c, False)
            for i, c in enumerate(state.general_swells)
        ]
        for name, controller, is_crescendo in entries:
            cell = QWidget()
            cell.setObjectName(name)
            cell_outer = QHBoxLayout(cell)
            cell_outer.setContentsMargins(0, 0, 0, 0)
            cell_outer.setSpacing(GAP * 2)
            cell_layout = QVBoxLayout()
            cell_layout.setContentsMargins(0, 0, 0, 0)
            title = QLabel(controller.name)
            cell_layout.addWidget(title)
            slider = QSlider(Qt.Orientation.Horizontal)
            kind = (
                "Crescendo" if is_crescendo
                else "General Swell" if name.startswith("console-general-swell")
                else "Swell"
            )
            toggle = QPushButton()
            toggle.setObjectName("console-controller-toggle")
            toggle.setCheckable(True)
            toggle.setChecked(controller.active)
            toggle.setFixedSize(ACTIVE_TOGGLE_SIZE, ACTIVE_TOGGLE_SIZE)
            toggle.setToolTip(f"{controller.name}: active")
            toggle.clicked.connect(
                lambda checked=False, item=controller, item_kind=kind:
                    self._console_toggle_controller_active(item_kind, item)
            )
            cell_outer.addWidget(toggle, 0, Qt.AlignmentFlag.AlignTop)
            cell_outer.addLayout(cell_layout, 1)
            if is_crescendo:
                # The Console shows the stage only, never the raw CC.
                slider.setRange(0, max(0, self.organ_service.crescendo_stage_count() - 1))
                slider.setValue(
                    self.organ_service.crescendo_stage_for_cc(controller.value)
                )
                title.setText(self._console_crescendo_title(controller))
                self._console_crescendo_title_label = title
                slider.valueChanged.connect(
                    lambda stage, item=controller:
                        self._window._set_controller_value(
                            "Crescendo", item,
                            self.organ_service.crescendo_cc_for_stage(stage),
                        )
                )
            else:
                slider.setRange(0, 127)
                slider.setValue(controller.value)
                slider.valueChanged.connect(
                    lambda value, item=controller, item_kind=kind:
                        self._window._set_controller_value(item_kind, item, value)
                )
            cell_layout.addWidget(slider)
            checks = QHBoxLayout()
            active = QCheckBox()
            active.setObjectName("console-controller-active")
            active.setChecked(controller.active)
            inverted = QCheckBox()
            inverted.setObjectName("console-controller-inverted")
            inverted.setChecked(controller.inverted)
            for box in (active, inverted):
                box.setEnabled(False)
                checks.addWidget(box)
            checks.addStretch(1)
            cell_layout.addLayout(checks)
            self._console_controller_views[controller.object_id] = (
                controller, slider, active, inverted, is_crescendo, toggle,
            )
            layout.addWidget(cell, 1)
        return panel

    def _console_crescendo_title(self, controller) -> str:
        stage = self.organ_service.crescendo_stage_for_cc(controller.value)
        return f"{controller.name}: {stage}"

    # ----------------------------------------------------------------- sizing
    def _console_scale_digits(self, width: int) -> None:
        """Shrink the Combinations digit squares to the width of the page,
        and stack the panel when even the smallest do not fit in one row."""
        block_height, bar_width, steps_width = self._console_comb_sizes
        smallest = side_block_width(
            10 * MIN_DIGIT_SIDE + 9 * GAP, steps_width)
        stacked = width - CONSOLE_MARGIN < 2 * smallest + bar_width + 6 * GAP
        self._console_place_combinations(stacked)
        # What one side holder may take: the row has two gaps of 3 * GAP;
        # stacked, the digits share their row with the steps only.
        available = (
            width - CONSOLE_MARGIN - steps_width - 3 * GAP if stacked
            else (width - CONSOLE_MARGIN - bar_width - 6 * GAP) // 2
        )
        side = digit_square_side(
            block_height, min(available, SPREAD_MAX_WIDTH // 2), GAP)
        for square in self._console_digit_buttons:
            square.setFixedSize(side, side)
        digits_width = 10 * side + 9 * GAP
        widths = (
            (digits_width, steps_width) if stacked
            else (side_block_width(digits_width, steps_width),) * 2
        )
        for holder, holder_width in zip(self._console_side_holders, widths):
            holder.setFixedWidth(holder_width)

    def _console_apply_scale(self) -> None:
        if not getattr(self, "_console_built", False):
            return
        viewport = self._console_scroll.viewport().size()
        self._console_scale_digits(viewport.width())
        plan = fit(
            viewport.width() - CONSOLE_MARGIN,
            viewport.height(),
            self._console_group_counts,
            # The Floating Division's rows stack like further coupler blocks.
            self._console_coupler_counts
            + [groups for _grid, _toggles, groups in self._console_floating_blocks],
            # Stacked, the Combinations panel has a second row of its height.
            self._console_fixed_height + (
                self._console_comb_sizes[0] + GAP * 3
                if self._console_comb_stacked else 0),
            GAP,
            self._console_general_count,
            GROUP_GAP,
            self._console_extra_rows,
            min_group_columns=group_reserve_columns(self._window._console_size(), GAP),
            section_gap=SECTION_GAP,
            size=self._window._console_size(),
            min_group_width=GROUP_MIN_WIDTH,
        )
        for keyboard_grids, columns in zip(
            self._console_voice_grids, plan.columns
        ):
            for grid, section_toggles in keyboard_grids:
                self._console_reflow(grid, section_toggles, columns)
        for (grid, block_toggles), groups in zip(
            self._console_coupler_blocks, self._console_coupler_counts
        ):
            self._console_reflow_couplers(
                grid, block_toggles, groups, plan.coupler_columns)
        for grid, block_toggles, groups in self._console_floating_blocks:
            self._console_reflow_couplers(
                grid, block_toggles, groups, plan.coupler_columns)
        for toggles in (
            *self._console_aux_toggles.values(),
            *self._console_voice_toggles.values(),
            *self._console_coupler_toggles.values(),
            *self._console_tremolo_toggles.values(),
        ):
            for toggle in toggles:
                toggle.set_scale(plan.toggle_w, plan.toggle_h)
        policy = (
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
            if plan.scroll
            else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._console_scroll.setVerticalScrollBarPolicy(policy)
        self._console_scroll.setHorizontalScrollBarPolicy(policy)
        self._console_plan = plan

    @staticmethod
    def _console_reflow_couplers(grid: QGridLayout, toggles, groups,
                                 columns: int) -> None:
        """Like ``_console_reflow``, with the block's groups set apart."""
        for toggle in toggles:
            grid.removeWidget(toggle)
        for column in range(grid.columnCount()):
            grid.setColumnMinimumWidth(column, 0)
        for row in range(grid.rowCount()):
            grid.setRowMinimumHeight(row, 0)
        cells = coupler_cells(groups, columns)
        for toggle, (row, column) in zip(toggles, cells):
            grid.addWidget(toggle, row, column)
        # Qt puts no spacing around an empty line, so the skipped row or
        # column carries the extra gap itself.
        for column in set(range(max(c for _r, c in cells))) - {c for _r, c in cells}:
            grid.setColumnMinimumWidth(column, GAP)
        for row in set(range(max(r for r, _c in cells))) - {r for r, _c in cells}:
            grid.setRowMinimumHeight(row, GAP)

    @staticmethod
    def _console_reflow(grid: QGridLayout, toggles, columns: int) -> None:
        """Place registers row by row; wrap only when ``columns`` are filled."""
        columns = max(columns, 1)
        for toggle in toggles:
            grid.removeWidget(toggle)
        for index, toggle in enumerate(toggles):
            grid.addWidget(toggle, index // columns, index % columns)

    def _console_update_states(self) -> None:
        organ = self.organ_service
        state = organ.state
        generals = list(state.generals)
        active_id = organ.active_general_id
        for keyboard in state.keyboards:
            for index, button in enumerate(
                    self._console_registration_buttons.get(keyboard.object_id, ())):
                if button.isCheckable():
                    button.setChecked(keyboard.registration == index)
        for voice_id, toggles in self._console_voice_toggles.items():
            voice = state.voices.get(voice_id)
            if voice is None:
                continue
            includes = [g.voice_states.get(voice_id, False) for g in generals]
            lit = [f and g.general_id == active_id for f, g in zip(includes, generals)]
            hints = [f and not on for f, on in zip(includes, lit)]
            # Lamps show only the R/M cancelers (general or a carrying
            # keyboard), not the A/F group switches.
            carriers = [
                k.object_id for k in state.keyboards
                if voice_id in (k.voice_ids or [])
            ]
            reed = voice.voice_type is VoiceType.REED and any(
                organ.canceler_state("reed", s) for s in ("general", *carriers)
            )
            mixture = voice.voice_type is VoiceType.MIXTURE and any(
                organ.canceler_state("mixture", s) for s in ("general", *carriers)
            )
            for toggle in toggles:
                # A locked voice keeps its stored state but never looks drawn.
                toggle.set_checked(voice.enabled and not voice.locked)
                toggle.indicators.set_states(
                    reed, mixture, voice.crescendo_enabled, lit, hints
                )
        for keyboard_id, toggles in self._console_tremolo_toggles.items():
            tremolo = state.tremolos.get(keyboard_id)
            if tremolo is None:
                continue
            includes = [g.tremolo_states.get(keyboard_id, False) for g in generals]
            lit = [f and g.general_id == active_id for f, g in zip(includes, generals)]
            hints = [f and not on for f, on in zip(includes, lit)]
            # Hand state only, like the Registers box; Reed/Mixture never lit.
            enabled = organ.tremolo_enabled(keyboard_id)
            for toggle in toggles:
                toggle.set_checked(enabled)
                toggle.indicators.set_states(
                    False, False, tremolo.crescendo_enabled, lit, hints
                )
        for key, toggles in self._console_aux_toggles.items():
            register = state.aux.get(key)
            if register is None:
                continue
            includes = [g.aux_states.get(key, False) for g in generals]
            lit = [f and g.general_id == active_id for f, g in zip(includes, generals)]
            hints = [f and not on for f, on in zip(includes, lit)]
            for toggle in toggles:
                toggle.set_checked(register.enabled)
                toggle.indicators.set_states(
                    False, False, register.crescendo_enabled, lit, hints
                )
        for (kind, scope), toggle in self._console_canceler_toggles.items():
            try:
                toggle.set_checked(self._window._switch_state(kind, scope))
            except ValueError:
                pass
        for keyboard in state.keyboards:
            tile = self._console_sostenuto_toggles.get(keyboard.object_id)
            if tile is not None:
                tile.set_checked(keyboard.sostenuto_on)
        couplers = {c.key: c for c in state.couplers}
        for key, toggles in self._console_coupler_toggles.items():
            coupler = couplers.get(key)
            if coupler is None:
                continue
            includes = [g.coupler_states.get(key, False) for g in generals]
            lit = [f and g.general_id == active_id for f, g in zip(includes, generals)]
            hints = [f and not on for f, on in zip(includes, lit)]
            for toggle in toggles:
                toggle.set_checked(coupler.enabled)
                toggle.indicators.set_states(
                    False, False, coupler.crescendo_enabled, lit, hints
                )
        active = active_id
        for button, general in zip(self._console_general_buttons, generals):
            button.setChecked(general.general_id == active)
        self._console_hr_button.setChecked(active is None)
        for name, button in self._console_piston_buttons.items():
            button.setChecked(organ.active_piston == name)
        if self._console_gc_button is not None:
            self._console_gc_button.setChecked(organ.general_coupler_on)
        self._console_update_combination_display()
        for swell, header_slider in self._console_header_sliders.values():
            header_slider.blockSignals(True)
            header_slider.setValue(swell.value)
            header_slider.blockSignals(False)
            # An inactive swell sends nothing: say so instead of a dead slider.
            header_slider.setEnabled(swell.active)
            header_slider.setToolTip(
                swell.name if swell.active
                else f"{swell.name} (inactive: activate it on the Swells tab)"
            )
        for controller, slider, active_box, inverted_box, is_crescendo, toggle in (
            self._console_controller_views.values()
        ):
            toggle.setChecked(controller.active)
            slider.blockSignals(True)
            if is_crescendo:
                slider.setValue(
                    self.organ_service.crescendo_stage_for_cc(controller.value)
                )
                self._console_crescendo_title_label.setText(
                    self._console_crescendo_title(controller)
                )
            else:
                slider.setValue(controller.value)
            slider.blockSignals(False)
            active_box.setChecked(controller.active)
            inverted_box.setChecked(controller.inverted)

    # ---------------------------------------------------------------- actions
    def _console_move_group(self, keyboard_id: str, delta: int) -> None:
        if self._window._perform(
            lambda: self.organ_service.move_console_keyboard(keyboard_id, delta)
        ):
            self._window._console_rebuild_all()
            # Registers couplers are ordered by the Console keyboard order.
            self._window._refresh(Panel.VOICES)

    def _console_toggle_voice(self, voice) -> None:
        # Hand register only, like the Voices tab; Crescendo/General show in
        # the indicators.
        self._window._update_voice(voice, enabled=not voice.enabled)
        self._window._console_refresh()

    def _console_toggle_tremolo(self, keyboard_id: str) -> None:
        # Same path as the Registers Tremolo box (model-only, hand state).
        self._window._tremolo_toggled(
            keyboard_id, not self.organ_service.tremolo_enabled(keyboard_id)
        )
        self._window._console_refresh()

    def _console_toggle_aux(self, key: str) -> None:
        self._window._aux_toggled(key, not self.organ_service.aux_enabled(key))
        self._window._console_refresh()

    def _console_toggle_canceler(self, kind: str, scope: str) -> None:
        engaged = not self._window._switch_state(kind, scope)
        if kind in GROUP_KINDS:
            self._window._group_toggled(kind, scope, engaged)
        else:
            self._window._canceler_toggled(kind, scope, engaged)
        self._window._console_refresh()

    def _console_toggle_coupler(self, coupler) -> None:
        self._window._toggle_coupler(coupler, not coupler.enabled)
        self._window._console_refresh()

    def _console_toggle_controller_active(self, kind: str, controller) -> None:
        self._window._update_controller(kind, controller, active=not controller.active)
        self._window._console_refresh()

    def _console_trigger_piston(self, name: str) -> None:
        self._window._trigger_piston(name)
        self._window._console_refresh()

    def _console_toggle_gc(self) -> None:
        self._window._toggle_general_coupler()
        self._window._console_refresh()

    def _console_random(self) -> None:
        self._window._random_voices()
        self.midi_service.pulse_control_output(random_control_id())
        self._window._console_refresh()

    def _console_toggle_sostenuto(self, keyboard_id: str) -> None:
        self._window._toggle_sostenuto(keyboard_id)
        self._window._console_refresh()

    def _console_hand_registration(self) -> None:
        """HR: switch the active General off (back to hand registration)."""
        active = self.organ_service.active_general_id
        if active is not None:
            self._window._trigger_general(active, False)
        self._window._console_refresh()

    def _console_trigger_general(self, general_id: str) -> None:
        self._window._trigger_general(
            general_id, self.organ_service.active_general_id != general_id
        )
        self._window._console_refresh()
