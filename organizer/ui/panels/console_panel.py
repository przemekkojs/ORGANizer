"""Console tab: the performance screen.

Mixed into MainWindow. Logic that can be Qt-free lives in
``organizer.ui.console_layout`` and ``organizer.services.combination_controller``.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from organizer.models import (
    VoiceType,
    combination_controls,
    midi_control_id,
    voice_label,
)
from organizer.ui.console_layout import (
    MIN_TOGGLE,
    column_height,
    coupler_columns,
    fit,
)
from organizer.ui.labels import coupler_label
from organizer.ui.widgets.console_toggle import ConsoleToggle

GAP = 4
HEADER_HEIGHT = 30


class ConsolePanel:
    # ------------------------------------------------------------------ setup
    def _console_prepare(self) -> None:
        """Create the permanent scroll container inside ``console_page``."""
        self._console_voice_toggles: dict[int, list[ConsoleToggle]] = {}
        self._console_coupler_toggles: dict[tuple, list[ConsoleToggle]] = {}
        self._console_canceler_toggles: dict[tuple[str, str], ConsoleToggle] = {}
        self._console_fingerprint_value: tuple | None = None
        self._console_group_counts: list[int] = []
        self._console_coupler_count = 0
        self._console_fixed_height = 0
        self._console_built = False
        layout = QVBoxLayout(self.console_page)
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

    def _console_show(self) -> None:
        self._console_build()

    def _console_fingerprint(self) -> tuple:
        organ = self.organ_service
        state = organ.state
        return (
            organ.active_profile_name,
            tuple(organ.console_keyboard_order()),
            tuple(
                (k.object_id, k.name, tuple(v.voice_id for v in organ.voices_for_keyboard(k.object_id)))
                for k in state.keyboards
            ),
            tuple(
                (v.voice_id, v.name, v.voice_type, v.footage)
                for v in state.voices.values()
            ),
            tuple(c.key for c in state.couplers),
            tuple((g.general_id, g.name) for g in state.generals),
            len(state.swells),
            len(state.general_swells),
            len(state.crescendo_stages),
        )

    # ------------------------------------------------------------------ build
    def _console_build(self) -> None:
        organ = self.organ_service
        state = organ.state
        generals = list(state.generals)
        self._console_voice_toggles = {}
        self._console_coupler_toggles = {}
        self._console_canceler_toggles = {}

        content = QWidget()
        content.setObjectName("console-content")
        root = QVBoxLayout(content)
        root.setSpacing(GAP * 2)

        self.console_profile_label = QLabel(organ.active_profile_name or "")
        self.console_profile_label.setObjectName("console-profile-name")
        root.addWidget(self.console_profile_label)

        fixed = [self.console_profile_label]
        combos = self._console_build_combinations()
        root.addWidget(combos)
        fixed.append(combos)
        steering = self._console_build_steering(generals)
        root.addWidget(steering)
        fixed.append(steering)

        root.addWidget(self._console_build_couplers(generals), 0)
        root.addWidget(self._console_build_general_cancelers(generals), 0)
        root.addWidget(self._console_build_voices(generals), 0)
        bottom = self._console_build_bottom()
        root.addWidget(bottom)
        fixed.append(bottom)
        root.addStretch(1)

        self._console_fixed_height = (
            sum(widget.sizeHint().height() for widget in fixed)
            + HEADER_HEIGHT
            + GAP * 2 * 6
            + 16
            # General canceler row + the per-group canceler row (fixed height)
            + 2 * (MIN_TOGGLE + GAP)
        )
        old = self._console_scroll.takeWidget()
        if old is not None:
            old.deleteLater()
        self._console_scroll.setWidget(content)
        self._console_fingerprint_value = self._console_fingerprint()
        self._console_built = True
        self._console_update_states()
        self._console_apply_scale()

    def _console_build_combinations(self) -> QWidget:
        controller = self._combination_controller
        box = QWidget()
        box.setObjectName("console-combinations")
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        names = combination_controls()

        def button(row: QHBoxLayout, label: str, name: str, action, *parts) -> None:
            control_id = midi_control_id("combination", *parts)
            assert control_id in names
            widget = QPushButton(label)
            widget.setObjectName(name)
            widget.clicked.connect(
                lambda checked=False, act=action, cid=control_id: (
                    act(),
                    self.midi_service.pulse_control_output(cid),
                )
            )
            row.addWidget(widget)

        number_row = QHBoxLayout()
        self.console_comb_number = QLabel()
        self.console_comb_number.setObjectName("console-comb-number")
        self.console_comb_active = QLabel()
        self.console_comb_active.setObjectName("console-comb-active")
        number_row.addWidget(self.console_comb_number)
        number_row.addWidget(self.console_comb_active)
        number_row.addStretch(1)
        for label, name, action, part in (
            ("Cancel", "console-comb-cancel", controller.cancel, "cancel"),
            ("Reset", "console-comb-reset", controller.reset, "reset"),
            ("Trigger", "console-comb-trigger", controller.trigger, "trigger"),
        ):
            button(number_row, label, name, action, part)
        button(number_row, "-", "console-comb-previous",
               lambda: controller.adjust(-1, trigger=True), "previous")
        button(number_row, "+", "console-comb-next",
               lambda: controller.adjust(1, trigger=True), "next")
        layout.addLayout(number_row)

        step_row = QHBoxLayout()
        for step in (10, 100, 1000, -1000, -100, -10):
            button(step_row, f"{step:+d}", f"console-comb-step-{step}",
                   lambda amount=step: controller.adjust(amount, trigger=False),
                   "step", step)
        for label, divisor in (("___0", 10), ("__0x", 100), ("_0xx", 1000), ("0xxx", 0)):
            button(step_row, label, f"console-comb-truncate-{divisor}",
                   lambda value=divisor: controller.truncate(value),
                   "truncate", divisor)
        layout.addLayout(step_row)

        digit_row = QHBoxLayout()
        trigger_row = QHBoxLayout()
        for digit in range(10):
            button(digit_row, str(digit), f"console-comb-digit-{digit}",
                   lambda value=digit: controller.digit(value, allow_save=False),
                   "digit", digit)
            button(trigger_row, f"T{digit}", f"console-comb-tdigit-{digit}",
                   lambda value=digit: controller.trigger_digit(value),
                   "trigger-digit", digit)
        layout.addLayout(digit_row)
        layout.addLayout(trigger_row)

        general_row = QHBoxLayout()
        self._console_general_buttons: list[QPushButton] = []
        active_id = self.organ_service.active_general_id
        for index, general in enumerate(self.organ_service.state.generals):
            switch = QPushButton(general.name)
            switch.setObjectName(f"console-general-{index}")
            switch.setCheckable(True)
            switch.setChecked(general.general_id == active_id)
            switch.clicked.connect(
                lambda checked=False, gid=general.general_id:
                    self._console_trigger_general(gid)
            )
            self._console_general_buttons.append(switch)
            general_row.addWidget(switch)
        general_row.addStretch(1)
        layout.addLayout(general_row)
        self._console_update_combination_display()
        return box

    def _console_update_combination_display(self) -> None:
        if getattr(self, "console_comb_number", None) is None:
            return
        controller = self._combination_controller
        self.console_comb_number.setText(f"{controller.number:04d}")
        active = controller.active
        self.console_comb_active.setText(
            f"({active:04d})" if active is not None else ""
        )

    def _console_build_steering(self, generals) -> QWidget:
        strip = QWidget()
        strip.setObjectName("console-steering")
        layout = QHBoxLayout(strip)
        layout.setContentsMargins(0, 0, 0, 0)
        active = self.organ_service.active_general_id
        self._console_steering: list[QCheckBox] = []
        items = [("console-steering-hand", "Hand", active is None)] + [
            (f"console-steering-general-{i}", g.name, active == g.general_id)
            for i, g in enumerate(generals)
        ]
        for name, label, checked in items:
            box = QCheckBox(label)
            box.setObjectName(name)
            box.setChecked(checked)
            box.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self._console_steering.append(box)
            layout.addWidget(box)
        layout.addStretch(1)
        return strip

    def _console_build_couplers(self, generals) -> QWidget:
        state = self.organ_service.state
        panel = QWidget()
        panel.setObjectName("console-couplers")
        grid = QGridLayout(panel)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(GAP)
        keyboards = {k.object_id: k for k in state.keyboards}
        couplers = [
            c for c in state.couplers
            if c.source_id in keyboards and c.destination_id in keyboards
        ]
        self._console_coupler_count = len(couplers)
        per_row = coupler_columns(len(couplers)) or 1
        for index, coupler in enumerate(couplers):
            toggle = ConsoleToggle(
                coupler_label(
                    keyboards[coupler.source_id],
                    keyboards[coupler.destination_id],
                    coupler.octave_shift,
                ),
                "coupler",
                len(generals),
            )
            toggle.clicked_toggle.connect(
                lambda item=coupler: self._console_toggle_coupler(item)
            )
            self._console_coupler_toggles.setdefault(coupler.key, []).append(toggle)
            grid.addWidget(toggle, index // per_row, index % per_row)
        grid.setColumnStretch(max(per_row, 1), 1)
        return panel

    def _console_canceler_row(
        self, scope: str, generals, name: str
    ) -> QWidget:
        row = QWidget()
        row.setObjectName(name)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(GAP)
        prefix = "canceler-general-" if scope == "general" else "canceler-"
        for kind, text in (("reed", "Reeds off"), ("mixture", "Mixtures off")):
            toggle = ConsoleToggle(text, prefix + kind, len(generals))
            toggle.clicked_toggle.connect(
                lambda kind_item=kind, scope_item=scope:
                    self._console_toggle_canceler(kind_item, scope_item)
            )
            self._console_canceler_toggles[(kind, scope)] = toggle
            layout.addWidget(toggle)
        layout.addStretch(1)
        return row

    def _console_build_general_cancelers(self, generals) -> QWidget:
        return self._console_canceler_row(
            "general", generals, "console-cancelers-general"
        )

    def _console_build_voices(self, generals) -> QWidget:
        organ = self.organ_service
        panel = QWidget()
        panel.setObjectName("console-voices")
        row = QHBoxLayout(panel)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(GAP * 3)
        by_id = {k.object_id: k for k in organ.state.keyboards}
        order = organ.console_keyboard_order()
        self._console_group_counts = []
        for position, keyboard_id in enumerate(order):
            keyboard = by_id[keyboard_id]
            voices = organ.voices_for_keyboard(keyboard_id)
            self._console_group_counts.append(len(voices))
            group = QWidget()
            group.setObjectName(f"console-group-{keyboard_id}")
            column = QVBoxLayout(group)
            column.setContentsMargins(0, 0, 0, 0)
            header = QHBoxLayout()
            prev_button = QPushButton("<")
            prev_button.setObjectName("console-group-prev")
            prev_button.setEnabled(position > 0)
            next_button = QPushButton(">")
            next_button.setObjectName("console-group-next")
            next_button.setEnabled(position < len(order) - 1)
            prev_button.clicked.connect(
                lambda checked=False, kid=keyboard_id: self._console_move_group(kid, -1)
            )
            next_button.clicked.connect(
                lambda checked=False, kid=keyboard_id: self._console_move_group(kid, 1)
            )
            name = QLabel(keyboard.name)
            name.setObjectName("console-group-name")
            header.addWidget(prev_button)
            header.addWidget(name, 1)
            header.addWidget(next_button)
            column.addLayout(header)
            column.addWidget(
                self._console_canceler_row(
                    keyboard_id, generals, f"console-cancelers-{keyboard_id}"
                )
            )
            grid = QGridLayout()
            grid.setSpacing(GAP)
            height = column_height(len(voices))
            for index, voice in enumerate(voices):
                toggle = ConsoleToggle(voice_label(voice), "voice", len(generals))
                toggle.clicked_toggle.connect(
                    lambda item=voice: self._console_toggle_voice(item)
                )
                self._console_voice_toggles.setdefault(voice.voice_id, []).append(toggle)
                grid.addWidget(toggle, index % height, index // height)
            column.addLayout(grid)
            column.addStretch(1)
            row.addWidget(group, 0, Qt.AlignmentFlag.AlignTop)
        row.addStretch(1)
        return panel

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
        entries += [(f"console-swell-{i}", c, False) for i, c in enumerate(state.swells)]
        entries += [
            (f"console-general-swell-{i}", c, False)
            for i, c in enumerate(state.general_swells)
        ]
        for name, controller, is_crescendo in entries:
            cell = QWidget()
            cell.setObjectName(name)
            cell_layout = QVBoxLayout(cell)
            cell_layout.setContentsMargins(0, 0, 0, 0)
            title = QLabel(controller.name)
            cell_layout.addWidget(title)
            slider = QSlider(Qt.Orientation.Horizontal)
            kind = (
                "Crescendo" if is_crescendo
                else "General Swell" if name.startswith("console-general-swell")
                else "Swell"
            )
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
                        self._set_controller_value(
                            "Crescendo", item,
                            self.organ_service.crescendo_cc_for_stage(stage),
                        )
                )
            else:
                slider.setRange(0, 127)
                slider.setValue(controller.value)
                slider.valueChanged.connect(
                    lambda value, item=controller, item_kind=kind:
                        self._set_controller_value(item_kind, item, value)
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
                controller, slider, active, inverted, is_crescendo,
            )
            layout.addWidget(cell, 1)
        return panel

    def _console_crescendo_title(self, controller) -> str:
        stage = self.organ_service.crescendo_stage_for_cc(controller.value)
        return f"{controller.name}: {stage}"

    # ----------------------------------------------------------------- sizing
    def _console_apply_scale(self) -> None:
        if not getattr(self, "_console_built", False):
            return
        viewport = self._console_scroll.viewport().size()
        plan = fit(
            viewport.width(),
            viewport.height(),
            self._console_group_counts,
            self._console_coupler_count,
            self._console_fixed_height,
            GAP,
        )
        for toggles in (
            *self._console_voice_toggles.values(),
            *self._console_coupler_toggles.values(),
        ):
            for toggle in toggles:
                toggle.set_scale(plan.toggle_w, plan.toggle_h)
        for toggle in self._console_canceler_toggles.values():
            toggle.set_scale(plan.toggle_w, MIN_TOGGLE)
        policy = (
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
            if plan.scroll
            else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._console_scroll.setVerticalScrollBarPolicy(policy)
        self._console_scroll.setHorizontalScrollBarPolicy(policy)
        self._console_plan = plan

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._console_active() and getattr(self, "_console_built", False):
            self._console_apply_scale()

    # --------------------------------------------------------------- refresh
    def _console_refresh(self, *_args) -> None:
        """Incremental update; structural changes rebuild the layout."""
        if not self._console_active() or not getattr(self, "_console_built", False):
            return
        if self._console_fingerprint() != self._console_fingerprint_value:
            self._console_build()
            return
        self._console_update_states()

    def _console_update_states(self) -> None:
        organ = self.organ_service
        state = organ.state
        generals = list(state.generals)
        active_id = organ.active_general_id
        for voice_id, toggles in self._console_voice_toggles.items():
            voice = state.voices.get(voice_id)
            if voice is None:
                continue
            includes = [g.voice_states.get(voice_id, False) for g in generals]
            lit = [f and g.general_id == active_id for f, g in zip(includes, generals)]
            hints = [f and not on for f, on in zip(includes, lit)]
            reed = voice.cancelled and voice.voice_type is VoiceType.REED
            mixture = voice.cancelled and voice.voice_type is VoiceType.MIXTURE
            for toggle in toggles:
                toggle.set_checked(voice.enabled)
                toggle.indicators.set_states(
                    reed, mixture, voice.crescendo_enabled, lit, hints
                )
        for (kind, scope), toggle in self._console_canceler_toggles.items():
            try:
                toggle.set_checked(organ.canceler_state(kind, scope))
            except ValueError:
                pass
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
        wanted = [active is None] + [active == g.general_id for g in generals]
        for box, checked in zip(self._console_steering, wanted):
            box.setChecked(checked)
        self._console_update_combination_display()
        for controller, slider, active_box, inverted_box, is_crescendo in (
            self._console_controller_views.values()
        ):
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
        if self._perform(
            lambda: self.organ_service.move_console_keyboard(keyboard_id, delta)
        ):
            self._console_build()

    def _console_toggle_voice(self, voice) -> None:
        # Hand register only, like the Voices tab; Crescendo/General show in
        # the indicators.
        self._update_voice(voice, enabled=not voice.enabled)
        self._console_refresh()

    def _console_toggle_canceler(self, kind: str, scope: str) -> None:
        self._canceler_toggled(
            kind, scope, not self.organ_service.canceler_state(kind, scope)
        )
        self._console_refresh()

    def _console_toggle_coupler(self, coupler) -> None:
        self._toggle_coupler(coupler, not coupler.enabled)
        self._console_refresh()

    def _console_trigger_general(self, general_id: str) -> None:
        self._trigger_general(
            general_id, self.organ_service.active_general_id != general_id
        )
        self._console_refresh()
