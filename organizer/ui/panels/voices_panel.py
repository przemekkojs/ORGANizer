"""Voices tab: per-keyboard voice rows and voice actions.

Mixed into MainWindow; methods operate on the window's state and
widgets so they stay callable as ``MainWindow.<method>``."""

import edition
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from organizer.services.organ_components.cancelers import GROUP_KINDS
from organizer.ui.render_scope import Panel
from sound.spatial import MAX_WIDTH
from organizer.ui.dialogs.messages import ask_item, show_warning
from organizer.models import (
    OrganKeyboard,
    REGISTRATION_NUMBERS,
    Voice,
    midi_control_id,
    voice_label,
)
from organizer.ui.dialogs.confirm_delete_dialog import confirm_delete
from organizer.ui.dialogs.tremolo_params_dialog import TremoloParamsDialog
from organizer.models.aux_registers import ALL_KEYBOARDS, couple_key, stop_key
from organizer.ui import aux_labels
from organizer.ui.panels import aux_menu
from organizer.ui.dialogs.voice_dialog import VoiceDialog
from organizer.ui.widgets.console_toggle import SWITCHES
from organizer.models.sample_ref import NOISE_ROLE_LABELS, NOISE_ROLES
from organizer.ui.widgets.safe_inputs import SafeComboBox, SafeSlider
from sound.section import fixed

_WIDTH_SLIDER_PX = 140


class VoicesPanel:
    def _render_voices(self) -> None:
        if not self.organ_service.state.keyboards:
            self.voices_body.addWidget(QLabel("Add a keyboard to configure voices."))
            return
        voice_limit_reached = len(self.organ_service.state.voices) >= edition.MAX_VOICES
        locked = self.organ_service.state.locked
        general = self._canceler_row("general", "General")
        self.voices_body.addWidget(general)
        auto_width = QPushButton("Auto width")
        auto_width.setObjectName("voices-auto-width")
        auto_width.setToolTip(
            "Set every Width slider from the stop's footage and family.")
        auto_width.clicked.connect(lambda _checked=False: self._auto_width())
        auto_width.setEnabled(not locked)
        general.layout().addWidget(auto_width)     # after the stretch: at the right
        for keyboard in self.organ_service.state.keyboards:
            group = QGroupBox(keyboard.name)
            group.setObjectName(f"voices-group-{keyboard.object_id}")
            layout = QVBoxLayout(group)
            voices = self.organ_service.voices_for_keyboard(keyboard.object_id)
            header = QHBoxLayout()
            header.addWidget(
                QLabel(
                    f"{len(voices)} assigned · "
                    f"{len(self.organ_service.state.voices)} / {edition.MAX_VOICES} total"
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
            assign_existing.setEnabled(bool(assignable_voices) and not locked)
            assign_existing.clicked.connect(
                lambda checked=False, item=keyboard:
                    self._assign_existing_voice(item)
            )
            add_voice = QPushButton("Add Voice")
            add_voice.setEnabled(not voice_limit_reached and not locked)
            add_voice.clicked.connect(
                lambda checked=False, item=keyboard: self._add_voice(item)
            )
            header.addWidget(assign_existing)
            header.addWidget(add_voice)
            layout.addLayout(header)
            layout.addWidget(self._canceler_row(keyboard.object_id, keyboard.name))
            if not voices:
                layout.addWidget(QLabel("No voices assigned to this section."))
            for key, title, members in (
                ("fonds", "Fonds", [v for v in voices if not v.anches]),
                ("anches", "Anches", [v for v in voices if v.anches]),
            ):
                if members:
                    layout.addWidget(
                        self._voice_section(keyboard, key, title, members)
                    )
            # Always last, even without voices (future home of more controls).
            layout.addWidget(self._accessoires_section(keyboard))
            self.voices_body.addWidget(group)
        if aux_labels.shown():
            self.voices_body.addWidget(self._floating_card())

    @staticmethod
    def _register_panels() -> tuple[Panel, ...]:
        """Panels listing voices per keyboard: Registers rows and the
        Crescendo and Generals matrices (labels, sections, rows)."""
        return (Panel.VOICES, Panel.CRESCENDO, Panel.GENERALS)

    def _voice_section(
        self, keyboard: OrganKeyboard, key: str, title: str, voices: list[Voice]
    ) -> QWidget:
        section = QWidget()
        section.setObjectName(f"voices-section-{key}")
        layout = QVBoxLayout(section)
        layout.setContentsMargins(0, 0, 0, 0)
        heading = QLabel(title)
        heading.setObjectName("voices-section-title")
        layout.addWidget(heading)
        for voice in voices:
            layout.addWidget(self._voice_row(keyboard, voice))
        return section

    def _accessoires_section(self, keyboard: OrganKeyboard) -> QWidget:
        section = QWidget()
        section.setObjectName("voices-section-accessoires")
        layout = QVBoxLayout(section)
        layout.setContentsMargins(0, 0, 0, 0)
        heading = QLabel("Accessoires")
        heading.setObjectName("voices-section-title")
        layout.addWidget(heading)
        toggle = QCheckBox("Tremolo")
        toggle.setObjectName(f"tremolo-{keyboard.object_id}")
        toggle.setChecked(self.organ_service.tremolo_enabled(keyboard.object_id))
        toggle.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        toggle.customContextMenuRequested.connect(
            lambda position, keyboard_id=keyboard.object_id, source=toggle:
                self._tremolo_menu(keyboard_id, source.mapToGlobal(position))
        )
        toggle.toggled.connect(
            lambda enabled, keyboard_id=keyboard.object_id:
                self._tremolo_toggled(keyboard_id, enabled)
        )
        self._tremolo_toggles.setdefault(keyboard.object_id, []).append(toggle)
        layout.addWidget(toggle)
        if aux_labels.shown():
            for key, label in aux_labels.keyboard_accessories(keyboard):
                layout.addWidget(self._aux_checkbox(key, label))
        return section

    def _aux_checkbox(self, key: str, label: str) -> QCheckBox:
        """A switch of the Floating Division or an accessory."""
        toggle = QCheckBox(
            aux_labels.available_text(self.organ_service, key, label))
        toggle.setObjectName(f"aux-{key}")
        toggle.setChecked(self.organ_service.aux_enabled(key))
        toggle.toggled.connect(
            lambda enabled, item=key: self._aux_toggled(item, enabled))
        aux_menu.attach_aux_menu(self, toggle, key)
        self._aux_toggles.setdefault(key, []).append(toggle)
        return toggle

    def _floating_card(self) -> QGroupBox:
        """The fixed stops and one coupler switch per keyboard."""
        card = QGroupBox(aux_labels.FLOATING_TITLE)
        card.setObjectName("voices-floating")
        layout = QVBoxLayout(card)
        for stop in aux_labels.stops():
            layout.addWidget(self._aux_checkbox(
                stop_key(stop.voice_id), aux_labels.stop_label(stop)))
        heading = QLabel("Couple to")
        heading.setObjectName("voices-section-title")
        layout.addWidget(heading)
        for keyboard in self.organ_service.state.keyboards:
            layout.addWidget(self._aux_checkbox(
                couple_key(keyboard.object_id), keyboard.name))
        layout.addWidget(self._aux_checkbox(
            couple_key(ALL_KEYBOARDS), aux_labels.ALL_LABEL))
        for key, label in aux_labels.EDGE_SWITCHES:
            layout.addWidget(self._aux_checkbox(key, label))
        return card

    def _tremolo_menu_actions(self, keyboard_id: str) -> list[str]:
        actions = ["Assign MIDI..."]
        # The parameters belong to the built-in engine only.
        if self.sound_service.engine_mode in ("synth", "sampler"):
            actions.append("Parameters...")
        return actions

    def _tremolo_menu(self, keyboard_id: str, position) -> None:
        menu = QMenu(self)
        menu.setObjectName("tremolo-menu")
        for text in self._tremolo_menu_actions(keyboard_id):
            action = menu.addAction(text)
            action.setEnabled(
                text == "Assign MIDI..." or not self.organ_service.state.locked)
        chosen = menu.exec(position)
        if chosen is not None:
            self._run_tremolo_menu_action(keyboard_id, chosen.text())

    def _run_tremolo_menu_action(self, keyboard_id: str, action: str) -> None:
        if action == "Parameters...":
            self._open_tremolo_params(keyboard_id)
            return
        keyboard = self._keyboard(keyboard_id)
        if keyboard is not None:
            self._open_midi_assignment(
                midi_control_id("tremolo", keyboard_id), f"{keyboard.name}: Tremolo")

    def _keyboard(self, keyboard_id: str) -> OrganKeyboard | None:
        return next((item for item in self.organ_service.state.keyboards
                     if item.object_id == keyboard_id), None)

    def _open_tremolo_params(self, keyboard_id: str) -> None:
        """One modeless dialog per keyboard; a second request raises the open one."""
        dialog = self._tremolo_dialogs.get(keyboard_id)
        if dialog is None:
            keyboard = self._keyboard(keyboard_id)
            if keyboard is None:
                return
            dialog = TremoloParamsDialog(
                keyboard, self.organ_service, self.sound_service, self)
            self._tremolo_dialogs[keyboard_id] = dialog
            dialog.finished.connect(
                lambda _result, identifier=keyboard_id:
                    self._tremolo_dialogs.pop(identifier, None)
            )
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _close_stale_tremolo_dialogs(self) -> None:
        """Close dialogs whose keyboard is gone or whose state was replaced."""
        for keyboard_id in list(self._tremolo_dialogs):
            if self._tremolo_dialogs[keyboard_id].stale:
                self._tremolo_dialogs.pop(keyboard_id).close()

    def _tremolo_toggled(self, keyboard_id: str, enabled: bool) -> None:
        """Model-only: applies at once (assignment feedback is the service's)."""
        if self.organ_service.tremolo_enabled(keyboard_id) != enabled:
            self._perform(
                lambda: self.organ_service.set_tremolo_enabled(keyboard_id, enabled)
            )
        self._sync_tremolo_toggles(keyboard_id)

    def _sync_tremolo_toggles(self, keyboard_id: str) -> None:
        getattr(self, "_schedule_console_refresh", lambda: None)()
        try:
            enabled = self.organ_service.tremolo_enabled(keyboard_id)
        except ValueError:
            return
        for toggle in self._tremolo_toggles.get(keyboard_id, []):
            toggle.blockSignals(True)
            toggle.setChecked(enabled)
            toggle.blockSignals(False)

    def _aux_toggled(self, key: str, enabled: bool) -> None:
        """A Floating Division or accessory switch: model-only, like a Tremolo."""
        if self.organ_service.aux_enabled(key) != enabled:
            self._perform(
                lambda: self.organ_service.set_aux_enabled(key, enabled))
        self._sync_aux_toggles(key)

    def _sync_aux_toggles(self, key: str) -> None:
        getattr(self, "_schedule_console_refresh", lambda: None)()
        try:
            enabled = self.organ_service.aux_enabled(key)
        except ValueError:
            return
        for toggle in self._aux_toggles.get(key, []):
            toggle.blockSignals(True)
            toggle.setChecked(enabled)
            toggle.blockSignals(False)

    _SILENT_TEXT = {
        "loading": ("Loading...", "info", "The samples of this voice are loading."),
        "no-sample": ("No samples", "warning",
                      "No sample voice is chosen: right-click, Sample voice..."),
        "missing-voice": ("Silent", "warning", "The chosen library voice is missing."),
        "broken-voice": ("Silent", "warning", "The chosen library voice cannot be read."),
        "missing-audio": ("Silent", "warning", "The audio files of this voice are missing."),
        "no-synth": (
            "Silent", "warning",
            "A synthesized stop, and this edition has no synthesizer: switch "
            "Synthesized off in the voice menu to use a sample."),
        "not-loaded": ("Silent", "warning", "The samples are not loaded: press Load samples."),
        "partial": ("Partial", "warning", "Some notes of this voice have no sample."),
    }

    def _silent_marker(self, voice: Voice) -> QLabel | None:
        reason = self.sound_service.voice_silence(voice.voice_id)
        if reason is None:
            return None
        text, kind, tip = self._SILENT_TEXT.get(reason, ("Silent", "warning", reason))
        label = QLabel(text)
        label.setObjectName("voice-silent")
        label.setProperty("kind", kind)
        label.setToolTip(tip)
        return label

    def _voice_menu_actions(self, voice: Voice) -> list[str]:
        actions = ["Assign MIDI..."]
        mixed = edition.SYNTH and edition.SAMPLER  # a synth voice beside samples
        if self.sound_service.engine_mode == "sampler":
            if voice.synthesized:
                if mixed:
                    actions.append("Synthesized")
                    if edition.VOICE_PARAMS:
                        actions.append("Parameters...")
                    if edition.FIT:
                        actions.append("Match to sample set...")
                elif edition.SAMPLER:  # no synthesizer: it can be switched off
                    actions.append("Synthesized")
                return actions
            if mixed and voice.noise_role is None:
                actions.append("Synthesized")
            actions.extend(("Sample voice...", "Noise role"))
        elif self.sound_service.engine_mode == "synth" and edition.VOICE_PARAMS:
            actions.append("Parameters...")
        return actions

    def _voice_menu(self, voice: Voice, position) -> None:
        menu = QMenu(self)
        menu.setObjectName("voice-menu")
        roles: dict = {}
        for text in self._voice_menu_actions(voice):
            if text != "Noise role":
                action = menu.addAction(text)
                if text == "Synthesized":
                    action.setCheckable(True)
                    action.setChecked(voice.synthesized)
                action.setEnabled(
                    text == "Assign MIDI..." or not self.organ_service.state.locked)
                continue
            submenu = menu.addMenu(text)
            submenu.setEnabled(not self.organ_service.state.locked)
            for role in (None, *NOISE_ROLES):
                action = submenu.addAction(NOISE_ROLE_LABELS.get(role, "None"))
                action.setCheckable(True)
                action.setChecked(voice.noise_role == role)
                roles[action] = role
        chosen = menu.exec(position)
        if chosen is None:
            return
        if chosen in roles:
            self._set_noise_role(voice, roles[chosen])
            return
        if chosen.text() == "Assign MIDI...":
            self._open_midi_assignment(
                midi_control_id("voice", voice.voice_id), voice_label(voice))
        elif chosen.text() == "Synthesized":
            self._set_synthesized(voice, not voice.synthesized)
        elif chosen.text() == "Match to sample set...":
            self._open_match(voice)
        elif chosen.text() == "Parameters...":
            self._open_synth_params(voice)
        else:
            self._choose_sample_voice(voice)

    def _choose_sample_voice(self, voice: Voice) -> None:
        from organizer.ui.dialogs.sample_voice_dialog import SampleVoiceDialog
        root, _limit = self._sampler_preferences()
        dialog = SampleVoiceDialog(
            root, voice.sample, self,
            note_listener=self.midi_service.driver.add_virtual_note_listener)
        try:
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
            ref = dialog.result_ref() if accepted else None
            role = dialog.result_noise_role() if accepted else None
        finally:
            dialog.stop_listening()
            dialog.deleteLater()
        if accepted:
            self._apply_sample_choice(voice, ref, role)

    def _apply_sample_choice(self, voice: Voice, ref, role: str | None) -> None:
        """Another library voice brings its noise role; re-voicing keeps the hand choice."""
        def apply() -> None:
            before = voice.sample.library_voice_id if voice.sample else None
            self.organ_service.set_voice_sample(voice.voice_id, ref)
            # A stop of the Floating Division is never a noise.
            if (ref.library_voice_id if ref else None) != before \
                    and fixed(voice.voice_id) is None:
                self.organ_service.set_voice_noise_role(voice.voice_id, role)

        if self._perform(apply):
            self._refresh(Panel.VOICES)

    def _set_synthesized(self, voice: Voice, synthesized: bool) -> None:
        if self._perform(lambda: self.organ_service.set_voice_synthesized(
                voice.voice_id, synthesized)):
            self._refresh(Panel.VOICES)

    def _set_noise_role(self, voice: Voice, role: str | None) -> None:
        if self._perform(
                lambda: self.organ_service.set_voice_noise_role(voice.voice_id, role)):
            self._refresh(Panel.VOICES)

    def _open_fit(self, voice: Voice, parent) -> None:
        from organizer.ui.dialogs.fit_dialog import FitDialog
        root, _limit = self._sampler_preferences()
        FitDialog(voice, self.organ_service, self.sound_service, root, parent).exec()
        parameters = self._synth_dialogs.get(voice.voice_id)
        if parameters is not None:
            parameters.reload()

    def _open_match(self, voice: Voice) -> None:
        from organizer.ui.dialogs.match_character_dialog import MatchCharacterDialog
        root, _limit = self._sampler_preferences()
        MatchCharacterDialog(voice, self.organ_service, self.sound_service, root, self).exec()
        parameters = self._synth_dialogs.get(voice.voice_id)
        if parameters is not None:
            parameters.reload()

    def _open_synth_params(self, voice: Voice) -> None:
        """One modeless dialog per voice; a second request raises the open one."""
        dialog = self._synth_dialogs.get(voice.voice_id)
        if dialog is None:
            from organizer.ui.dialogs.synth_params_dialog import SynthParamsDialog
            dialog = SynthParamsDialog(voice, self.organ_service, self.sound_service, self)
            self._synth_dialogs[voice.voice_id] = dialog
            dialog.finished.connect(
                lambda _result, voice_id=voice.voice_id:
                    self._synth_dialogs.pop(voice_id, None)
            )
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _close_stale_synth_dialogs(self) -> None:
        """Close dialogs whose voice is gone or replaced (removed, or another state loaded)."""
        for voice_id in list(self._synth_dialogs):
            if self.organ_service.state.voice(voice_id) is not self._synth_dialogs[voice_id].voice:
                dialog = self._synth_dialogs.pop(voice_id)
                dialog.close()

    def _voice_row(self, keyboard: OrganKeyboard, voice: Voice) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        label = voice_label(voice)
        user_toggle = QCheckBox(f"{label} (Unavailable)" if voice.locked else label)
        user_toggle.setChecked(voice.enabled and not voice.locked)
        user_toggle.setEnabled(not voice.locked)
        user_toggle.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        user_toggle.customContextMenuRequested.connect(
            lambda position, voice_item=voice, widget=user_toggle:
                self._voice_menu(voice_item, widget.mapToGlobal(position))
        )
        user_toggle.toggled.connect(
            lambda enabled, voice_item=voice:
                self._update_voice(voice_item, enabled=enabled)
        )
        self._voice_toggles.setdefault(voice.voice_id, []).append(user_toggle)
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
        self._add_range_combo(layout, keyboard, voice)
        self._add_registration_ticks(layout, keyboard, voice)
        marker = self._silent_marker(voice)
        if marker is not None:
            layout.addWidget(marker)
        self._add_width_slider(layout, voice)
        layout.addWidget(edit)
        layout.addWidget(remove)
        edit.setEnabled(not self.organ_service.state.locked)
        remove.setEnabled(not self.organ_service.state.locked)
        return row

    def _add_range_combo(
            self, layout: QHBoxLayout, keyboard: OrganKeyboard, voice: Voice) -> None:
        """All / bass / discant part of a split keyboard."""
        combo = SafeComboBox()
        combo.setObjectName(f"voice-range-{keyboard.object_id}-{voice.voice_id}")
        for text, value in (("A", "all"), ("B", "bass"), ("D", "discant")):
            combo.addItem(text, value)
        combo.setToolTip("All keys, bass or discant of a split keyboard")
        # Not split: shows A; the stored choice stays.
        if keyboard.split_enabled:
            combo.setCurrentIndex(combo.findData(
                keyboard.voice_ranges.get(voice.voice_id, "all")))
        combo.setEnabled(
            keyboard.split_enabled and not self.organ_service.state.locked)
        combo.currentIndexChanged.connect(
            lambda _index, kid=keyboard.object_id, vid=voice.voice_id, box=combo:
                self._change_voice_range(kid, vid, box.currentData()))
        layout.addWidget(combo)

    def _change_voice_range(
            self, keyboard_id: str, voice_id: int, value: str) -> None:
        if self._perform(lambda: self.organ_service.set_voice_range(
                keyboard_id, voice_id, value)):
            self.sound_service.sync()

    def _add_registration_ticks(
            self, layout: QHBoxLayout, keyboard: OrganKeyboard, voice: Voice) -> None:
        """Whether the voice is in the keyboard's registrations 1-5."""
        for number in REGISTRATION_NUMBERS:
            box = QCheckBox(str(number))
            box.setObjectName(
                f"voice-registration-{keyboard.object_id}-{voice.voice_id}-{number}")
            box.setToolTip(f"In registration {number}")
            box.setChecked(voice.voice_id in keyboard.registrations.get(number, ()))
            box.toggled.connect(
                lambda on, kid=keyboard.object_id, vid=voice.voice_id, n=number:
                    self._registration_ticked(kid, n, vid, on))
            layout.addWidget(box)

    def _registration_ticked(
            self, keyboard_id: str, number: int, voice_id: int, on: bool) -> None:
        self._perform(lambda: self.organ_service.set_registration_voice(
            keyboard_id, number, voice_id, on))
        getattr(self, "_schedule_console_refresh", lambda: None)()

    def _add_width_slider(self, layout: QHBoxLayout, voice: Voice) -> None:
        slider = SafeSlider(Qt.Orientation.Horizontal)
        slider.setObjectName(f"voice-width-{voice.voice_id}")
        slider.setRange(-MAX_WIDTH, MAX_WIDTH)
        slider.setValue(voice.width)
        slider.setEnabled(not self.organ_service.state.locked)
        slider.setFixedWidth(_WIDTH_SLIDER_PX)
        slider.setToolTip("How far the pipes stand apart. Double-click: 0.")
        value = QLabel(str(voice.width))
        value.setObjectName("voice-width-value")
        value.setMinimumWidth(value.fontMetrics().horizontalAdvance("-100"))
        value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        slider.valueChanged.connect(
            lambda width, voice_id=voice.voice_id: self._width_changed(voice_id, width))
        self._width_controls.setdefault(voice.voice_id, []).append((slider, value))
        layout.addWidget(QLabel("Width"))
        layout.addWidget(slider)
        layout.addWidget(value)

    def _auto_width(self) -> None:
        if self._perform(self.organ_service.auto_width):
            self._refresh(Panel.VOICES)

    def _width_changed(self, voice_id: int, width: int) -> None:
        if not self._perform(
                lambda: self.organ_service.set_voice_width(voice_id, width)):
            return
        # A shared voice has a row on every keyboard that carries it.
        for slider, value in self._width_controls.get(voice_id, []):
            slider.blockSignals(True)
            slider.setValue(width)
            slider.blockSignals(False)
            value.setText(str(width))
        self.sound_service.sync()

    def _canceler_row(self, scope: str, scope_label: str) -> QWidget:
        """Named switches: "... off" checked = engaged (silencing), the others
        checked = the group sounds."""
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        prefix = "canceler-general-" if scope == "general" else "canceler-"
        for kind, _letter, text in SWITCHES:
            tile = QCheckBox(text)
            tile.setObjectName(prefix + kind)
            tile.setChecked(self._switch_state(kind, scope))
            self._make_midi_assignable(
                tile,
                midi_control_id("canceler", kind, scope),
                f"{scope_label}: {text}",
            )
            if kind in ("reed", "mixture"):
                tile.toggled.connect(
                    lambda engaged, kind_item=kind, scope_item=scope:
                        self._canceler_toggled(kind_item, scope_item, engaged)
                )
            else:
                tile.toggled.connect(
                    lambda on, kind_item=kind, scope_item=scope:
                        self._group_toggled(kind_item, scope_item, on)
                )
            self._canceler_toggles.setdefault((kind, scope), []).append(tile)
            layout.addWidget(tile)
        layout.addStretch(1)
        return row

    def _switch_state(self, kind: str, scope: str) -> bool:
        if kind in GROUP_KINDS:
            return self.organ_service.group_state(kind, scope)
        return self.organ_service.canceler_state(kind, scope)

    def _canceler_toggled(self, kind: str, scope: str, engaged: bool) -> None:
        if self.organ_service.canceler_state(kind, scope) != engaged:
            self._perform(
                lambda: self.organ_service.set_canceler(kind, scope, engaged)
            )
        self._sync_cancelers()

    def _group_toggled(self, kind: str, scope: str, on: bool) -> None:
        """Group switch: runtime only; Registers and Console follow."""
        if self.organ_service.group_state(kind, scope) != on:
            self._perform(lambda: self.organ_service.set_group(kind, scope, on))
            self._sync_switch_routes(kind)
        self._refresh(Panel.VOICES)

    def _sync_switch_routes(self, kind: str) -> None:
        """Only Couplers and Octaves change the internal routes."""
        if kind in ("couplers", "octaves"):
            self.midi_service.sync_couplers()

    def _sync_cancelers(self) -> None:
        """Show the model's canceler flags and every voice's cancelled state."""
        for (kind, scope), boxes in self._canceler_toggles.items():
            try:
                engaged = self._switch_state(kind, scope)
            except ValueError:
                continue
            for box in boxes:
                box.blockSignals(True)
                box.setChecked(engaged)
                box.blockSignals(False)
        for voice_id in tuple(self._voice_toggles):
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
            name, voice_type, footage, anches = dialog.get_values()
        except ValueError as exc:
            show_warning(self, "Invalid voice", str(exc))
            return
        if self._perform(
            lambda: self.organ_service.add_voice(
                keyboard.object_id, name, voice_type, footage, anches
            )
        ):
            self._refresh(*self._register_panels())

    def _edit_voice(self, voice: Voice) -> None:
        fit = {}
        if edition.FIT and self.sound_service.engine_mode == "synth":
            fit = {"fit_action": lambda: self._open_fit(voice, dialog),
                   "fit_status": lambda: f"Fitted to {voice.fit.source}" if voice.fit else ""}
        dialog = VoiceDialog(voice, self, **fit)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            name, voice_type, footage, anches = dialog.get_values()
        except ValueError as exc:
            show_warning(self, "Invalid voice", str(exc))
            return
        if self._perform(
            lambda: self.organ_service.update_voice(
                voice.voice_id,
                name=name,
                voice_type=voice_type,
                footage=footage,
                anches=anches,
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
        getattr(self, "_schedule_console_refresh", lambda: None)()
        voice = self.organ_service.state.voices.get(voice_id)
        if voice is None:
            return
        for toggle in self._voice_toggles.get(voice_id, []):
            toggle.blockSignals(True)
            toggle.setChecked(voice.enabled)
            toggle.blockSignals(False)
