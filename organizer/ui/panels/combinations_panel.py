"""Combination controls, configuration sets, selection and recall.

Mixed into MainWindow; methods operate on the window's state and
widgets so they stay callable as ``MainWindow.<method>``."""

from collections.abc import Callable
import copy
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
    QInputDialog,
)
from organizer.models import (
    COMBINATION_SET_CONTROL_ID,
    combination_controls,
    midi_control_id,
)
from organizer.ui.dialogs.confirm_delete_dialog import confirm_delete


class CombinationsPanel:
    def _render_combination_controls(self) -> None:
        self._combination_widgets.clear()
        controls = QGroupBox("Combination Controls")
        layout = QVBoxLayout(controls)

        number_row = QHBoxLayout()
        number_row.addWidget(QLabel("Selected:"))
        self.combination_number_label = QLabel()
        self.combination_number_label.setStyleSheet(
            "font-size: 18px; font-weight: 700;"
        )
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
        selector = QComboBox()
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
        self.combination_number_label.setStyleSheet(
            "font-size: 18px; font-weight: 700; "
            + ("color: #155724;" if active == selected else "color: #856404;")
        )

    def _create_combination_config(self) -> None:
        name, accepted = QInputDialog.getText(
            self,
            "New combination set",
            "Set name:",
        )
        if accepted and self._perform(
            lambda: self.organ_service.create_combination_config(name)
        ):
            self._render_all()

    def _save_combination_config(self) -> None:
        if self._perform(self.organ_service.save_combination_config):
            self._application_status_changed("Combination set saved")

    def _load_combination_config(self, config_id: str | None) -> None:
        if not config_id:
            return
        if self._perform(
            lambda: self.organ_service.load_combination_config(config_id)
        ):
            self._render_all()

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
        name, accepted = QInputDialog.getText(
            self,
            "Rename combination set",
            "Set name:",
            text=config["name"],
        )
        if accepted and self._perform(
            lambda: self.organ_service.rename_combination_config(config_id, name)
        ):
            self._render_all()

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
            self._render_all()

    def _set_combination_set_mode(self, enabled: bool) -> None:
        self._combination_set_mode = bool(enabled)

    def _clear_combination_set_mode(self) -> None:
        self._combination_set_mode = False
        self.combination_set_checkbox.setChecked(False)

    def _set_selected_combination(self, number: int) -> bool:
        if not self._perform(
            lambda: self.organ_service.set_selected_combination(number)
        ):
            self._update_combination_display()
            return False
        self._update_combination_display()
        return True

    def _adjust_combination(self, amount: int, *, trigger: bool) -> None:
        current = self.organ_service.state.selected_combination
        number = min(9999, max(0, current + amount))
        if self._set_selected_combination(number) and trigger:
            self._trigger_combination(number)

    def _truncate_combination(self, divisor: int) -> None:
        current = self.organ_service.state.selected_combination
        number = 0 if divisor == 0 else current // divisor * divisor
        self._set_selected_combination(number)

    def _select_combination_digit(self, digit: int) -> None:
        if self._combination_set_mode:
            saved = self._perform(
                lambda: self.organ_service.save_combination(digit)
            )
            self._clear_combination_set_mode()
            if saved:
                self._application_status_changed(
                    f"Combination {digit:04d} saved"
                )
            return
        current = self.organ_service.state.selected_combination
        self._set_selected_combination(current // 10 * 10 + digit)

    def _select_and_trigger_combination_digit(self, digit: int) -> None:
        self._clear_combination_set_mode()
        current = self.organ_service.state.selected_combination
        number = current // 10 * 10 + digit
        if self._set_selected_combination(number):
            self._trigger_combination(number)

    def _trigger_selected_combination(self) -> None:
        self._trigger_combination(self.organ_service.state.selected_combination)

    def _trigger_combination(self, number: int) -> None:
        self._active_combination = None
        self._update_combination_display()
        preset = self.organ_service.combination_states(number)
        if self._perform(
            lambda: self._apply_combination_states(
                preset.voice_states, preset.coupler_states
            )
        ):
            self._active_combination = number
            self._update_combination_display()

    def _reset_combinations(self) -> bool:
        self._active_combination = None
        self._update_combination_display()
        state = self.organ_service.state
        succeeded = self._perform(
            lambda: self._apply_combination_states(
                {voice_id: False for voice_id in state.voices},
                {coupler.key: False for coupler in state.couplers},
            )
        )
        if succeeded:
            self._update_combination_display()
        return succeeded

    def _cancel_combinations(self) -> None:
        if not self._set_selected_combination(0):
            return
        if self._reset_combinations():
            self._trigger_combination(0)

    def _apply_combination_states(
        self,
        voice_states: dict[int, bool],
        coupler_states: dict[tuple[str, str, int], bool],
    ) -> None:
        state = self.organ_service.state
        applied_voices: dict[int, bool] = {}
        applied_couplers: dict[tuple[str, str, int], bool] = {}
        try:
            for voice_id, target in voice_states.items():
                voice = state.voices[voice_id]
                if voice.is_enabled != target:
                    self.midi_service.send_voice_state_and_wait(
                        voice_id, target
                    )
                applied_voices[voice_id] = target

            for key, target in coupler_states.items():
                coupler = next(item for item in state.couplers if item.key == key)
                if coupler.is_enabled != target:
                    candidate = copy.deepcopy(state)
                    for applied_key, applied_state in applied_couplers.items():
                        candidate_coupler = next(
                            item
                            for item in candidate.couplers
                            if item.key == applied_key
                        )
                        candidate_coupler.enabled = applied_state
                        candidate_coupler.crescendo_enabled = False
                    candidate_coupler = next(
                        item for item in candidate.couplers if item.key == key
                    )
                    candidate_coupler.enabled = target
                    candidate_coupler.crescendo_enabled = False
                    try:
                        self.midi_service.sync_couplers_and_wait(candidate)
                        self.midi_service.send_coupler_state_and_wait(
                            coupler.midi_note, target
                        )
                    except Exception:
                        rollback = copy.deepcopy(state)
                        for applied_key, applied_state in applied_couplers.items():
                            rollback_coupler = next(
                                item
                                for item in rollback.couplers
                                if item.key == applied_key
                            )
                            rollback_coupler.enabled = applied_state
                            rollback_coupler.crescendo_enabled = False
                        self.midi_service.sync_couplers_and_wait(rollback)
                        raise
                applied_couplers[key] = target
        except Exception:
            if applied_voices or applied_couplers:
                self.organ_service.set_combination_states(
                    applied_voices, applied_couplers
                )
                self._sync_combination_toggles(
                    applied_voices, applied_couplers
                )
            raise

        self.organ_service.set_combination_states(
            applied_voices, applied_couplers
        )
        self._sync_combination_toggles(applied_voices, applied_couplers)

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

    def _mark_combination_modified(self) -> None:
        if getattr(self, "_active_combination", None) is not None:
            self._active_combination = None
            self._update_combination_display()

    def _register_combination_widget(
        self, widget: QWidget, control_id: str
    ) -> None:
        self._combination_widgets[control_id] = widget
        self._make_midi_assignable(
            widget, control_id, combination_controls()[control_id]
        )

    def _press_combination_control(self, control_id: str) -> None:
        self._combination_actions[control_id]()
        self.midi_service.pulse_control_output(control_id)

    def _apply_combination_control(
        self, control_id: str, enabled: bool
    ) -> bool:
        if control_id == COMBINATION_SET_CONTROL_ID:
            self.combination_set_checkbox.setChecked(enabled)
            return True
        action = self._combination_actions.get(control_id)
        if action is None:
            return False
        if enabled:
            action()
        return True
