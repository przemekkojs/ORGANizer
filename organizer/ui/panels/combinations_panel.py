"""Combination controls, configuration sets, selection and recall.

Mixed into MainWindow; methods operate on the window's state and
widgets so they stay callable as ``MainWindow.<method>``."""

import json
from collections.abc import Callable

import shiboken6
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from organizer.ui.render_scope import Panel
from organizer.ui.dialogs.messages import ask_text
from organizer.models import (
    random_control_id,
    COMBINATION_SET_CONTROL_ID,
    combination_controls,
    midi_control_id,
)
from organizer.ui.dialogs.confirm_delete_dialog import confirm_delete
from organizer.ui.widgets.safe_inputs import SafeComboBox


class CombinationsPanel:
    def _render_combination_controls(self) -> None:
        self._combination_widgets.clear()
        controls = QGroupBox("Combination Controls")
        layout = QVBoxLayout(controls)

        number_row = QHBoxLayout()
        number_row.addWidget(QLabel("Selected:"))
        self.combination_number_label = QLabel()
        number_row.addWidget(self.combination_number_label)
        number_row.addSpacing(12)
        number_row.addWidget(QLabel("Active:"))
        self.active_combination_label = QLabel()
        number_row.addWidget(self.active_combination_label)
        number_row.addSpacing(12)
        number_row.addWidget(QLabel("Set:"))
        self.combination_name_label = QLabel()
        number_row.addWidget(self.combination_name_label)
        number_row.addStretch(1)
        self.combination_set_checkbox = QCheckBox("Set")
        self.combination_set_checkbox.setChecked(self._combination_set_mode)
        self.combination_set_checkbox.toggled.connect(
            self._set_combination_set_mode
        )
        number_row.addWidget(self.combination_set_checkbox)
        self._register_combination_widget(
            self.combination_set_checkbox, COMBINATION_SET_CONTROL_ID
        )
        layout.addLayout(number_row)

        self._render_combination_config_controls(layout)

        names = combination_controls()
        self._combination_actions.clear()

        def add_button(
            row: QHBoxLayout, label: str, action: Callable[[], None], *parts
        ) -> None:
            control_id = midi_control_id("combination", *parts)
            button = QPushButton(label)
            self._combination_actions[control_id] = action
            button.clicked.connect(
                lambda checked=False, identifier=control_id:
                    self._press_combination_control(identifier)
            )
            self._register_combination_widget(button, control_id)
            row.addWidget(button)

        general_row = QHBoxLayout()
        for label, part, action in (
            ("Cancel", "cancel", self._cancel_combinations),
            ("Reset", "reset", self._reset_combinations),
            ("Trigger", "trigger", self._trigger_selected_combination),
            ("-", "previous",
             lambda: self._adjust_combination(-1, trigger=True)),
            ("+", "next", lambda: self._adjust_combination(1, trigger=True)),
        ):
            add_button(general_row, label, action, part)
        layout.addLayout(general_row)

        for steps in ((10, 100, 1000), (-10, -100, -1000)):
            row = QHBoxLayout()
            for step in steps:
                add_button(
                    row,
                    f"{step:+d}",
                    lambda amount=step:
                        self._adjust_combination(amount, trigger=False),
                    "step",
                    step,
                )
            row.addStretch(1)
            layout.addLayout(row)

        truncate_row = QHBoxLayout()
        for label, divisor in (
            ("___0", 10),
            ("__0x", 100),
            ("_0xx", 1000),
            ("0xxx", 0),
        ):
            add_button(
                truncate_row,
                label,
                lambda value=divisor: self._truncate_combination(value),
                "truncate",
                divisor,
            )
        layout.addLayout(truncate_row)

        digit_row = QHBoxLayout()
        trigger_row = QHBoxLayout()
        for digit in range(10):
            add_button(
                digit_row,
                str(digit),
                lambda value=digit: self._select_combination_digit(value),
                "digit",
                digit,
            )
            add_button(
                trigger_row,
                f"T{digit}",
                lambda value=digit:
                    self._select_and_trigger_combination_digit(value),
                "trigger-digit",
                digit,
            )
        layout.addLayout(digit_row)
        layout.addLayout(trigger_row)
        assert set(self._combination_widgets) == set(names)
        self.combinations_body.addWidget(controls)
        self._update_combination_display()

    def _render_combination_config_controls(self, layout: QVBoxLayout) -> None:
        group = QGroupBox("Combination sets")
        controls = QHBoxLayout(group)
        selector = SafeComboBox()
        configurations = self.organ_service.combination_configurations
        for config in configurations:
            selector.addItem(config["name"], config["config_id"])
        selected = selector.findData(self.organ_service.active_combination_id)
        if selected >= 0:
            selector.setCurrentIndex(selected)
        active = self.organ_service.active_profile_id is not None
        selector.setEnabled(active)
        controls.addWidget(selector, 1)

        load_button = QPushButton("Load")
        load_button.setEnabled(bool(configurations) and active)
        load_button.clicked.connect(
            lambda checked=False, combo=selector:
                self._load_combination_config(combo.currentData())
        )
        controls.addWidget(load_button)
        for label, callback in (
            ("Create", self._create_combination_config),
            ("Save", self._save_combination_config),
            ("Rename", lambda checked=False, combo=selector:
                self._rename_combination_config(combo.currentData())),
            ("Delete", lambda checked=False, combo=selector:
                self._delete_combination_config(combo.currentData())),
        ):
            button = QPushButton(label)
            button.setEnabled(active and (bool(configurations) or label == "Create"))
            if label == "Delete" and len(configurations) <= 1:
                button.setEnabled(False)
            button.clicked.connect(callback)
            controls.addWidget(button)
        layout.addWidget(group)

    def _update_combination_display(self) -> None:
        if getattr(self, "combination_number_label", None) is None:
            return
        selected = self.organ_service.state.selected_combination
        self.combination_number_label.setText(f"{selected:04d}")
        active = self._active_combination
        self.active_combination_label.setText(
            f"{active:04d}" if active is not None else "None"
        )
        active_config = next(
            (
                item["name"]
                for item in self.organ_service.combination_configurations
                if item["config_id"] == self.organ_service.active_combination_id
            ),
            "(none)",
        )
        self.combination_name_label.setText(active_config)

    def _create_combination_config(self) -> None:
        name, accepted = ask_text(
            self,
            "New combination set",
            "Set name:",
        )
        if accepted and self._perform(
            lambda: self.organ_service.create_combination_config(name)
        ):
            self._refresh(Panel.COMBINATIONS)

    def _save_combination_config(self) -> None:
        if self._perform(self.organ_service.save_combination_config):
            self._application_status_changed("Combination set saved")

    def _load_combination_config(self, config_id: str | None) -> None:
        if not config_id:
            return
        if self._perform(
            lambda: self.organ_service.load_combination_config(config_id)
        ):
            self._refresh(Panel.COMBINATIONS)

    def _rename_combination_config(self, config_id: str | None) -> None:
        if not config_id:
            return
        config = next(
            (
                item
                for item in self.organ_service.combination_configurations
                if item["config_id"] == config_id
            ),
            None,
        )
        if config is None:
            return
        name, accepted = ask_text(
            self,
            "Rename combination set",
            "Set name:",
            text=config["name"],
        )
        if accepted and self._perform(
            lambda: self.organ_service.rename_combination_config(config_id, name)
        ):
            self._refresh(Panel.COMBINATIONS)

    def _delete_combination_config(self, config_id: str | None) -> None:
        if not config_id:
            return
        config = next(
            (
                item
                for item in self.organ_service.combination_configurations
                if item["config_id"] == config_id
            ),
            None,
        )
        if config is None or not confirm_delete(
            self, config["name"], "combination set"
        ):
            return
        if self._perform(
            lambda: self.organ_service.delete_combination_config(config_id)
        ):
            self._refresh(Panel.COMBINATIONS)

    def _set_combination_set_mode(self, enabled: bool) -> None:
        changed = self._combination_set_mode != bool(enabled)
        self._combination_set_mode = bool(enabled)
        self._sync_combination_set_widgets()
        if changed:
            self.midi_service.request_control_state(
                COMBINATION_SET_CONTROL_ID, bool(enabled)
            )

    def _sync_combination_set_widgets(self) -> None:
        """Show the Set mode on the tab's checkbox and the Console's button."""
        second = self.second_console
        for widget in (getattr(self, "combination_set_checkbox", None),
                       getattr(self, "console_comb_set", None),
                       second.view.console_comb_set if second else None):
            if widget is None or not shiboken6.isValid(widget):
                continue
            if widget.isChecked() != self._combination_set_mode:
                blocked = widget.blockSignals(True)
                widget.setChecked(self._combination_set_mode)
                widget.blockSignals(blocked)

    def _clear_combination_set_mode(self) -> None:
        self._set_combination_set_mode(False)
        self.combination_set_checkbox.setChecked(False)

    def _set_selected_combination(self, number: int) -> bool:
        ok = self._perform(
            lambda: self.organ_service.set_selected_combination(number)
        )
        self._update_combination_display()
        return ok

    def _adjust_combination(self, amount: int, *, trigger: bool) -> None:
        self._combination_controller.adjust(amount, trigger)

    def _truncate_combination(self, divisor: int) -> None:
        self._combination_controller.truncate(divisor)

    def _select_combination_digit(self, digit: int) -> None:
        set_mode = self._combination_set_mode
        saved = self._combination_controller.digit(digit, allow_save=set_mode)
        if set_mode:
            self._clear_combination_set_mode()
            if saved:
                self._application_status_changed(
                    f"Combination {self._combination_controller.number:04d} saved"
                )

    def _select_and_trigger_combination_digit(self, digit: int) -> None:
        self._clear_combination_set_mode()
        self._combination_controller.trigger_digit(digit)

    def _trigger_selected_combination(self) -> None:
        self._combination_controller.trigger()

    def _trigger_combination(self, number: int) -> None:
        self._combination_controller._trigger(number)

    def _reset_combinations(self) -> bool:
        return self._combination_controller.reset()

    def _cancel_combinations(self) -> None:
        self._combination_controller.cancel()

    def _apply_combination_states(
        self,
        voice_states: dict[int, bool],
        coupler_states: dict[tuple[str, str, int], bool],
    ) -> None:
        # Each differing voice/coupler becomes an independent engine request
        # (origin "recall"); confirmed ones are applied as they arrive.
        self.organ_service.set_combination_states(voice_states, coupler_states)
        self._sync_combination_toggles(voice_states, coupler_states)

    def _sync_combination_toggles(
        self,
        voice_states: dict[int, bool],
        coupler_states: dict[tuple[str, str, int], bool],
    ) -> None:
        for voice_id in voice_states:
            self._sync_voice_toggles(voice_id)
        for key in coupler_states:
            coupler = next(
                item
                for item in self.organ_service.state.couplers
                if item.key == key
            )
            self._sync_coupler_toggles(coupler)
        # Recall/reset also set every tremolo's hand register.
        for keyboard_id in self.organ_service.state.tremolos:
            self._sync_tremolo_toggles(keyboard_id)
        for key in self.organ_service.state.aux:
            self._sync_aux_toggles(key)
        # Reset drops the General Coupler: no request would tell the driver.
        self.midi_service.sync_couplers()

    def _mark_combination_modified(self) -> None:
        self._combination_controller.mark_modified()

    def _register_combination_widget(
        self, widget: QWidget, control_id: str
    ) -> None:
        self._combination_widgets[control_id] = widget
        self._make_midi_assignable(
            widget, control_id, combination_controls()[control_id]
        )

    def _press_combination_control(self, control_id: str) -> None:
        self._combination_actions[control_id]()
        # One-shot feedback through the engine (request On, then Off).
        self.midi_service.pulse_control_output(control_id)

    def _random_voices(self) -> None:
        """RV: a random hand registration (the recall path)."""
        organ = self.organ_service
        if self._perform(organ.random_registration):
            state = organ.state
            self._mark_combination_modified()
            self._sync_combination_toggles(
                {voice_id: voice.enabled
                 for voice_id, voice in state.voices.items()},
                {coupler.key: coupler.enabled for coupler in state.couplers},
            )
            # Couplers went off and GC with them.
            self.midi_service.sync_couplers()
            self._refresh(Panel.GENERALS, Panel.VOICES)

    def _press_divisional(self, keyboard_id: str, index: int) -> None:
        """Set + piston stores into the selected number; else recall."""
        organ = self.organ_service
        number = organ.state.selected_combination
        if self._combination_set_mode:
            self._clear_combination_set_mode()
            if self._perform(
                lambda: organ.save_divisional(number, keyboard_id, index)
            ):
                self._application_status_changed(
                    f"Divisional {index + 1} saved in {number:04d}"
                )
            return
        recalled: list = []
        if self._perform(lambda: recalled.append(
            organ.recall_divisional(number, keyboard_id, index)
        )) and recalled[0] is not None:
            self._mark_combination_modified()
            self._sync_combination_toggles(recalled[0][0], {})
            self._console_refresh()

    def _apply_combination_control(
        self, control_id: str, enabled: bool
    ) -> bool:
        kind, _, rest = control_id.partition(":")
        if kind == "divisional":
            if enabled:
                self._press_divisional(*json.loads(rest))
            return True
        if control_id == COMBINATION_SET_CONTROL_ID:
            self.combination_set_checkbox.setChecked(enabled)
            return True
        if control_id == random_control_id():
            if enabled:
                self._random_voices()
            return True
        action = self._combination_actions.get(control_id)
        if action is None:
            return False
        if enabled:
            action()
        return True
