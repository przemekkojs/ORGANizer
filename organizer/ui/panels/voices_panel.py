"""Voices tab: per-keyboard voice rows and voice actions.

Mixed into MainWindow; methods operate on the window's state and
widgets so they stay callable as ``MainWindow.<method>``."""

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from organizer.ui.render_scope import Panel
from organizer.ui.dialogs.messages import ask_item, show_warning
from organizer.models import (
    OrganKeyboard,
    Voice,
    VoiceType,
    midi_control_id,
    voice_label,
)
from organizer.ui.dialogs.confirm_delete_dialog import confirm_delete
from organizer.ui.dialogs.voice_dialog import VoiceDialog


class VoicesPanel:
    def _render_voices(self) -> None:
        if not self.organ_service.state.keyboards:
            self.voices_body.addWidget(QLabel("Add a keyboard to configure voices."))
            return
        voice_limit_reached = len(self.organ_service.state.voices) >= 256
        self.voices_body.addWidget(self._canceler_row("general", "General"))
        for keyboard in self.organ_service.state.keyboards:
            group = QGroupBox(keyboard.name)
            layout = QVBoxLayout(group)
            voices = self.organ_service.voices_for_keyboard(keyboard.object_id)
            header = QHBoxLayout()
            header.addWidget(
                QLabel(
                    f"{len(voices)} assigned · "
                    f"{len(self.organ_service.state.voices)} / 256 total"
                )
            )
            header.addStretch(1)
            assigned_ids = set(keyboard.voice_ids or [])
            assignable_voices = [
                voice
                for voice_id, voice in self.organ_service.state.voices.items()
                if voice_id not in assigned_ids
            ]
            assign_existing = QPushButton("Assign Existing")
            assign_existing.setEnabled(bool(assignable_voices))
            assign_existing.clicked.connect(
                lambda checked=False, item=keyboard:
                    self._assign_existing_voice(item)
            )
            add_voice = QPushButton("Add Voice")
            add_voice.setEnabled(not voice_limit_reached)
            add_voice.clicked.connect(
                lambda checked=False, item=keyboard: self._add_voice(item)
            )
            header.addWidget(assign_existing)
            header.addWidget(add_voice)
            layout.addLayout(header)
            layout.addWidget(self._canceler_row(keyboard.object_id, keyboard.name))
            if not voices:
                layout.addWidget(QLabel("No voices assigned to this section."))
            for voice in voices:
                layout.addWidget(self._voice_row(keyboard, voice))
            self.voices_body.addWidget(group)

    @staticmethod
    def _register_panels() -> tuple[Panel, ...]:
        """Panels listing voices per keyboard: Registers rows and the
        Crescendo and Generals matrices (labels, sections, rows)."""
        return (Panel.VOICES, Panel.CRESCENDO, Panel.GENERALS)

    def _voice_row(self, keyboard: OrganKeyboard, voice: Voice) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        user_toggle = QCheckBox(voice_label(voice))
        user_toggle.setChecked(voice.enabled)
        self._make_midi_assignable(
            user_toggle,
            midi_control_id("voice", voice.voice_id),
            voice_label(voice),
        )
        user_toggle.toggled.connect(
            lambda enabled, voice_item=voice:
                self._update_voice(voice_item, enabled=enabled)
        )
        self._voice_toggles.setdefault(voice.voice_id, []).append(user_toggle)
        crescendo_toggle = QCheckBox("Crescendo")
        crescendo_toggle.setChecked(voice.crescendo_enabled)
        crescendo_toggle.setEnabled(False)
        self._crescendo_voice_toggles.setdefault(
            voice.voice_id, []
        ).append(crescendo_toggle)
        general_toggle = QCheckBox("General")
        general_toggle.setChecked(voice.general_enabled is True)
        general_toggle.setEnabled(False)
        general_toggle.setToolTip(
            "Active because of the currently triggered General"
        )
        self._general_voice_toggles.setdefault(
            voice.voice_id, []
        ).append(general_toggle)
        edit = QPushButton("Edit")
        edit.clicked.connect(
            lambda checked=False, voice_item=voice:
                self._edit_voice(voice_item)
        )
        remove = QPushButton("Remove")
        remove.clicked.connect(
            lambda checked=False, keyboard_item=keyboard, voice_item=voice:
                self._remove_voice(keyboard_item, voice_item)
        )
        layout.addWidget(user_toggle, 1)
        for voice_type, text, registry in (
            (VoiceType.REED, "Reed cancelled", self._reed_cancelled_toggles),
            (VoiceType.MIXTURE, "Mixture cancelled", self._mixture_cancelled_toggles),
        ):
            if voice.voice_type is not voice_type:
                continue
            cancelled_toggle = QCheckBox(text)
            cancelled_toggle.setChecked(voice.cancelled)
            cancelled_toggle.setEnabled(False)
            cancelled_toggle.setToolTip("Silenced toward the host by a canceler")
            registry.setdefault(voice.voice_id, []).append(cancelled_toggle)
            layout.addWidget(cancelled_toggle)
        layout.addWidget(crescendo_toggle)
        layout.addWidget(general_toggle)
        layout.addWidget(edit)
        layout.addWidget(remove)
        return row

    def _canceler_row(self, scope: str, scope_label: str) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        prefix = "canceler-general-" if scope == "general" else "canceler-"
        for kind, text in (("reed", "Reeds off"), ("mixture", "Mixtures off")):
            box = QCheckBox(text)
            box.setObjectName(prefix + kind)
            box.setChecked(self.organ_service.canceler_state(kind, scope))
            self._make_midi_assignable(
                box,
                midi_control_id("canceler", kind, scope),
                f"{scope_label}: {text}",
            )
            box.toggled.connect(
                lambda engaged, kind_item=kind, scope_item=scope:
                    self._canceler_toggled(kind_item, scope_item, engaged)
            )
            self._canceler_toggles.setdefault((kind, scope), []).append(box)
            layout.addWidget(box)
        layout.addStretch(1)
        return row

    def _canceler_toggled(self, kind: str, scope: str, engaged: bool) -> None:
        if self.organ_service.canceler_state(kind, scope) != engaged:
            self._perform(
                lambda: self.organ_service.set_canceler(kind, scope, engaged)
            )
        self._sync_cancelers()

    def _sync_cancelers(self) -> None:
        """Show the model's canceler flags and every voice's cancelled state."""
        for (kind, scope), boxes in self._canceler_toggles.items():
            try:
                engaged = self.organ_service.canceler_state(kind, scope)
            except ValueError:
                continue
            for box in boxes:
                box.blockSignals(True)
                box.setChecked(engaged)
                box.blockSignals(False)
        for voice_id in {*self._reed_cancelled_toggles, *self._mixture_cancelled_toggles}:
            self._sync_voice_toggles(voice_id)
        refresh = getattr(self, "_console_refresh", None)
        if refresh is not None:
            refresh()

    def _assign_existing_voice(self, keyboard: OrganKeyboard) -> None:
            assigned_ids = set(keyboard.voice_ids or [])
            candidates = [
                voice
                for voice_id, voice in self.organ_service.state.voices.items()
                if voice_id not in assigned_ids
            ]
            if not candidates:
                return
            labels: list[str] = []
            voice_by_label: dict[str, Voice] = {}
            for voice in candidates:
                sections = [
                    item.name
                    for item in self.organ_service.state.keyboards
                    if voice.voice_id in (item.voice_ids or [])
                ]
                base_label = f"{voice_label(voice)} — {', '.join(sections) or 'unassigned'}"
                label = base_label
                duplicate = 1
                while label in voice_by_label:
                    duplicate += 1
                    label = f"{base_label} ({duplicate})"
                labels.append(label)
                voice_by_label[label] = voice
            selected, accepted = ask_item(
                self, "Assign Existing Voice", "Voice:", labels, 0
            )
            if accepted and selected in voice_by_label and self._perform(
                lambda: self.organ_service.assign_voice(
                    keyboard.object_id, voice_by_label[selected].voice_id
                )
            ):
                self._refresh(*self._register_panels())

    def _enable_voices(self, keyboard: OrganKeyboard) -> None:
        if self._perform(
            lambda: self.organ_service.enable_voices(keyboard.object_id)
        ):
            self._refresh(*self._register_panels())

    def _add_voice(self, keyboard: OrganKeyboard) -> None:
        dialog = VoiceDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            name, voice_type, footage = dialog.get_values()
        except ValueError as exc:
            show_warning(self, "Invalid voice", str(exc))
            return
        if self._perform(
            lambda: self.organ_service.add_voice(
                keyboard.object_id, name, voice_type, footage
            )
        ):
            self._refresh(*self._register_panels())

    def _edit_voice(self, voice: Voice) -> None:
        dialog = VoiceDialog(voice, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            name, voice_type, footage = dialog.get_values()
        except ValueError as exc:
            show_warning(self, "Invalid voice", str(exc))
            return
        if self._perform(
            lambda: self.organ_service.update_voice(
                voice.voice_id,
                name=name,
                voice_type=voice_type,
                footage=footage,
            )
        ):
            self._refresh(*self._register_panels())

    def _update_voice(
        self,
        voice: Voice,
        *,
        enabled: bool,
    ) -> None:
        if voice.enabled == enabled:
            return
        previous = self.organ_service.effective_state_snapshot()
        if self._perform(
            lambda: self.organ_service.set_voice_enabled(voice.voice_id, enabled)
        ):
            # The engine confirms the request; the model changes on apply.
            if previous[0].get(voice.voice_id, False) != voice.is_enabled:
                if getattr(self, "_active_combination", None) is not None:
                    self._mark_combination_modified()
            self._sync_voice_toggles(voice.voice_id)

    def _remove_voice(self, keyboard: OrganKeyboard, voice: Voice) -> None:
        if not confirm_delete(self, voice_label(voice), "voice"):
            return
        other_references = sum(
            voice.voice_id in (item.voice_ids or [])
            for item in self.organ_service.state.keyboards
            if item.object_id != keyboard.object_id
        )
        if voice.is_enabled and not other_references:
            self.midi_service.release_voice(voice.voice_id)
        if self._perform(
            lambda: self.organ_service.remove_voice(
                keyboard.object_id, voice.voice_id
            )
        ):
            self._refresh(*self._register_panels())

    def _remove_voices(self, keyboard: OrganKeyboard) -> None:
        if not confirm_delete(self, f"Voices for {keyboard.name}", "Voices object"):
            return
        for voice in self.organ_service.voices_for_keyboard(keyboard.object_id):
            references = sum(
                voice.voice_id in (item.voice_ids or [])
                for item in self.organ_service.state.keyboards
                if item.object_id != keyboard.object_id
            )
            if voice.is_enabled and not references:
                self.midi_service.release_voice(voice.voice_id)
        if self._perform(
            lambda: self.organ_service.remove_voices(keyboard.object_id)
        ):
            self._refresh(*self._register_panels())

    def _sync_voice_toggles(self, voice_id: int) -> None:
        voice = self.organ_service.state.voices.get(voice_id)
        if voice is None:
            return
        for toggle in self._voice_toggles.get(voice_id, []):
            toggle.blockSignals(True)
            toggle.setChecked(voice.enabled)
            toggle.blockSignals(False)
        for registry in (self._reed_cancelled_toggles, self._mixture_cancelled_toggles):
            for toggle in registry.get(voice_id, []):
                toggle.blockSignals(True)
                toggle.setChecked(voice.cancelled)
                toggle.blockSignals(False)
        for toggle in self._crescendo_voice_toggles.get(voice_id, []):
            toggle.blockSignals(True)
            toggle.setChecked(voice.crescendo_enabled)
            toggle.blockSignals(False)
        for toggle in self._general_voice_toggles.get(voice_id, []):
            toggle.blockSignals(True)
            toggle.setChecked(voice.general_enabled is True)
            toggle.blockSignals(False)
