"""Crescendo configuration controls, stages, routes and output sync.

Mixed into MainWindow; methods operate on the window's state and
widgets so they stay callable as ``MainWindow.<method>``."""

from PySide6.QtCore import Qt
from shiboken6 import isValid as shiboken_valid
from PySide6.QtWidgets import (
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QPushButton,
)
from organizer.ui import aux_labels
from organizer.ui.dialogs.busy_dialog import busy
from organizer.ui.render_scope import Panel
from organizer.ui.dialogs.messages import ask_text
from organizer.models import (
    Coupler,
    Voice,
    voice_sort_key,
)
from organizer.ui.dialogs.confirm_delete_dialog import confirm_delete
from organizer.ui.panels.keyboards_panel import _coupler_label
from organizer.ui.widgets.safe_inputs import SafeComboBox


class CrescendoPanel:
    def _render_crescendo_config_controls(self) -> None:
        group = QGroupBox("Crescendo configurations")
        layout = QHBoxLayout(group)
        selector = SafeComboBox()
        configurations = self.organ_service.crescendo_configurations
        for config in configurations:
            selector.addItem(config["name"], config["config_id"])
        selected = selector.findData(self.organ_service.active_crescendo_id)
        if selected >= 0:
            selector.setCurrentIndex(selected)
        selector.setEnabled(self.organ_service.active_profile_id is not None)
        layout.addWidget(selector, 1)

        load_button = QPushButton("Load")
        load_button.setEnabled(bool(configurations))
        load_button.clicked.connect(
            lambda checked=False, combo=selector:
                self._load_crescendo_config(combo.currentData())
        )
        layout.addWidget(load_button)
        for label, callback in (
            ("Create", self._create_crescendo_config),
            ("Save", self._save_crescendo_config),
            ("Rename", lambda checked=False, combo=selector:
                self._rename_crescendo_config(combo.currentData())),
            ("Delete", lambda checked=False, combo=selector:
                self._delete_crescendo_config(combo.currentData())),
        ):
            button = QPushButton(label)
            button.setEnabled(bool(configurations) or label == "Create")
            if label == "Delete" and len(configurations) <= 1:
                button.setEnabled(False)
            button.clicked.connect(callback)
            layout.addWidget(button)
        if self.organ_service.active_profile_id is None:
            for button in group.findChildren(QPushButton):
                button.setEnabled(False)
        self.crescendo_body.addWidget(group)

    def _crescendo_voice_sections(self) -> list[tuple[str, list[Voice]]]:
        state = self.organ_service.state
        assigned: set[int] = set()
        sections = []
        for keyboard in state.keyboards:
            voices = []
            for voice_id in keyboard.voice_ids or []:
                voice = state.voices.get(voice_id)
                if voice is not None and voice_id not in assigned:
                    voices.append(voice)
                    assigned.add(voice_id)
            sections.append((keyboard.name, sorted(voices, key=voice_sort_key)))
        return sections

    def _crescendo_unassigned_voices(self) -> list[Voice]:
        assigned = {
            voice_id
            for keyboard in self.organ_service.state.keyboards
            for voice_id in keyboard.voice_ids or []
        }
        return sorted(
            (
                voice
                for voice_id, voice in self.organ_service.state.voices.items()
                if voice_id not in assigned
            ),
            key=voice_sort_key,
        )

    def _crescendo_couplers(self) -> list[tuple[Coupler, str]]:
        keyboards = {
            keyboard.object_id: keyboard
            for keyboard in self.organ_service.state.keyboards
        }
        return [
            (
                coupler,
                _coupler_label(
                    keyboards[coupler.source_id],
                    keyboards[coupler.destination_id],
                    coupler.octave_shift,
                    coupler.mode,
                ),
            )
            for coupler in self.organ_service.state.couplers
            if coupler.source_id in keyboards
            and coupler.destination_id in keyboards
        ]

    def _add_crescendo_stage(self) -> None:
        added = []
        if self._perform(
            lambda: added.append(self.organ_service.add_crescendo_stage())
        ):
            self._stages_changed(
                lambda matrix: matrix.append_stage(added[0])
            )
            matrix = getattr(self, "crescendo_matrix", None)
            if matrix is not None and shiboken_valid(matrix):
                matrix.scroll_to_end()  # the Add button is far from the new stage

    def _incremental_crescendo_matrix(self):
        """The rendered matrix when a stage column can be changed in place:
        it exists, still lives and no full Crescendo render is pending."""
        matrix = getattr(self, "crescendo_matrix", None)
        if (
            matrix is None
            or not shiboken_valid(matrix)
            or self._dirty.is_dirty(Panel.CRESCENDO)
            or not matrix.can_update_incrementally()
        ):
            return None
        return matrix

    def _stages_changed(self, update_matrix=None) -> None:
        """The stage count changed, so an active Crescendo may now sit on
        another stage: change the matrix column in place (or rebuild the
        panel when that is not possible) and update the stage label. The
        Registers tab shows no Crescendo contributions (the Console lamps do)."""
        matrix = self._incremental_crescendo_matrix()
        if matrix is not None and update_matrix is not None:
            update_matrix(matrix)
            self._refresh_non_ui()
            crescendo = self.organ_service.state.crescendo
            if crescendo is not None:
                self._sync_controller_values([crescendo])
            if self._console_active():
                self._console_refresh()
        else:
            self._refresh(Panel.CRESCENDO)

    def _create_crescendo_config(self) -> None:
        name, accepted = ask_text(
            self, "New Crescendo configuration", "Configuration name:"
        )
        if accepted and self._perform(
            lambda: self.organ_service.create_crescendo_config(name)
        ):
            self._refresh(Panel.CRESCENDO)

    def _save_crescendo_config(self) -> None:
        if self._perform(self.organ_service.save_crescendo_config):
            self._application_status_changed("Crescendo configuration saved")

    def _load_crescendo_config(self, config_id: str | None) -> None:
        if not config_id:
            return
        with busy(self, "Loading Crescendo..."):
            before = self._crescendo_state_snapshot()
            if self._perform(
                lambda: self.organ_service.load_crescendo_config(config_id)
            ):
                self._sync_crescendo_outputs(before)
                # Loading replaces the OrganState object: every panel's widgets
                # hold the old keyboards/voices/controllers, so rebuild them all.
                self._render_all()

    def _rename_crescendo_config(self, config_id: str | None) -> None:
        if not config_id:
            return
        config = next(
            (
                item
                for item in self.organ_service.crescendo_configurations
                if item["config_id"] == config_id
            ),
            None,
        )
        if config is None:
            return
        name, accepted = ask_text(
            self,
            "Rename Crescendo configuration",
            "Configuration name:",
            text=config["name"],
        )
        if accepted and self._perform(
            lambda: self.organ_service.rename_crescendo_config(config_id, name)
        ):
            self._refresh(Panel.CRESCENDO)

    def _delete_crescendo_config(self, config_id: str | None) -> None:
        if not config_id:
            return
        config = next(
            (
                item
                for item in self.organ_service.crescendo_configurations
                if item["config_id"] == config_id
            ),
            None,
        )
        if config is None or not confirm_delete(
            self, config["name"], "Crescendo configuration"
        ):
            return
        with busy(self, "Deleting Crescendo..."):
            before = self._crescendo_state_snapshot()
            was_active = config_id == self.organ_service.active_crescendo_id
            if self._perform(
                lambda: self.organ_service.delete_crescendo_config(config_id)
            ):
                self._sync_crescendo_outputs(before)
                if was_active:
                    # The next config is loaded, replacing the OrganState object
                    # every panel's widgets refer to.
                    self._render_all()
                else:
                    self._refresh(Panel.CRESCENDO)

    def _remove_crescendo_stage(self, stage_id: str) -> None:
        stage_index = next(
            (
                index
                for index, stage in enumerate(
                    self.organ_service.state.crescendo_stages
                )
                if stage.stage_id == stage_id
            ),
            None,
        )
        if stage_index is None:
            self._show_error("Crescendo stage was not found.")
            return
        if not confirm_delete(self, f"Stage {stage_index}", "Crescendo stage"):
            return
        if self._perform(
            lambda: self.organ_service.remove_crescendo_stage(stage_id)
        ):
            self._stages_changed(lambda matrix: matrix.remove_stage(stage_id))

    def _set_crescendo_route(
        self,
        stage_id: str,
        route_kind: str,
        route_id: int | tuple[str, str, int],
        check_state: int,
    ) -> None:
        action_state = check_state == int(Qt.CheckState.Checked.value)
        if check_state not in {
            int(Qt.CheckState.Unchecked.value),
            int(Qt.CheckState.Checked.value),
        }:
            self._show_error("Invalid Crescendo checkbox state.")
            self._refresh(Panel.CRESCENDO)
            return
        if self._perform(
            lambda: self.organ_service.set_crescendo_route(
                stage_id, route_kind, route_id, action_state
            )
        ):
            matrix = self._incremental_crescendo_matrix()
            if matrix is not None and action_state:
                matrix.set_route_from(stage_id, route_kind, route_id, True)
            return
        # Reset the matrix checkbox to the unchanged route.
        self._refresh(Panel.CRESCENDO)

    def _crescendo_tremolo_rows(self) -> list[tuple[str, str]]:
        """(keyboard id, keyboard name) of the matrices' Tremolo rows."""
        return [
            (keyboard.object_id, keyboard.name)
            for keyboard in self.organ_service.state.keyboards
        ]

    def _matrix_aux_rows(self) -> dict:
        """The section's rows of both matrices, and which cannot be heard."""
        organ = self.organ_service
        sections = aux_labels.matrix_sections(organ.state.keyboards)
        return {
            "aux": sections,
            "unavailable_aux": {
                key for _title, rows in sections for key, _label in rows
                if not organ.aux_available(key)
            },
        }

    def _crescendo_state_snapshot(
        self,
    ) -> tuple[
        dict[int, bool], dict[tuple[str, str, int], bool], dict[str, bool],
        dict[str, bool],
    ]:
        """Effective voice, coupler, tremolo and switch states before a
        Crescendo/General change, for ``_sync_crescendo_outputs``."""
        state = self.organ_service.state
        return (
            {
                voice_id: voice.is_enabled
                for voice_id, voice in state.voices.items()
            },
            {coupler.key: coupler.is_enabled for coupler in state.couplers},
            {
                keyboard_id: tremolo.is_enabled
                for keyboard_id, tremolo in state.tremolos.items()
            },
            {key: register.is_enabled for key, register in state.aux.items()},
        )

    def _sync_crescendo_outputs(self, before: tuple[dict, ...]) -> None:
        """Send Crescendo/General-driven differences and sync the widgets
        that show them. Voice rows and the Tremolo and section toggles show
        only the user's own state, so only the coupler 'Crescendo'/'General'
        boxes need syncing (the others are re-read in case a recall moved
        the hand register)."""
        previous_voices, previous_couplers, previous_tremolos, previous_aux = (
            before)
        state = self.organ_service.state
        # Crescendo-driven differences are already in the model: request them
        # as derived changes (pending duplicates are skipped by the service;
        # tremolo feedback goes out once per effective change).
        self._perform(
            lambda: self.organ_service.flush_effective_changes(
                (
                    {key: bool(value) for key, value in previous_voices.items()},
                    {key: bool(value) for key, value in previous_couplers.items()},
                    {key: bool(value) for key, value in previous_tremolos.items()},
                    {key: bool(value) for key, value in previous_aux.items()},
                )
            )
        )
        if getattr(self, "_active_combination", None) is not None and (
            any(
                previous_voices.get(voice_id) != voice.is_enabled
                for voice_id, voice in state.voices.items()
            )
            or any(
                keyboard_id in previous_tremolos
                and previous_tremolos[keyboard_id] != tremolo.is_enabled
                for keyboard_id, tremolo in state.tremolos.items()
            )
            or any(
                key in previous_aux and previous_aux[key] != register.is_enabled
                for key, register in state.aux.items()
            )
        ):
            self._mark_combination_modified()
        sync_tremolo = getattr(self, "_sync_tremolo_toggles", None)
        if sync_tremolo is not None:
            for keyboard_id in state.tremolos:
                sync_tremolo(keyboard_id)
        sync_aux = getattr(self, "_sync_aux_toggles", None)
        if sync_aux is not None:
            for key in state.aux:
                sync_aux(key)
        changed_couplers = [
            coupler
            for coupler in state.couplers
            if previous_couplers.get(coupler.key) != coupler.is_enabled
        ]
        if changed_couplers:
            self.midi_service.sync_couplers()
            if getattr(self, "_active_combination", None) is not None:
                self._mark_combination_modified()
        for coupler in state.couplers:
            self._sync_coupler_toggles(coupler)
