"""Keyboards tab and couplers section: keyboard and coupler actions.

Mixed into MainWindow; methods operate on the window's state and
widgets so they stay callable as ``MainWindow.<method>``."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from midi.device import MidiDeviceInfo
from organizer.ui.render_scope import Panel
from sound.spatial import DEPTHS, HEIGHTS, LEFT_RIGHT
from organizer.models import is_assigned
from organizer.ui.dialogs.messages import ask_text, confirm
from organizer.models import (
    manual_order,
    Coupler,
    OrganKeyboard,
    midi_control_id,
)
from organizer.ui.dialogs.add_keyboard_dialog import AddKeyboardDialog
from organizer.ui.dialogs.confirm_delete_dialog import confirm_delete
from organizer.ui.dialogs.keyboard_inputs_dialog import KeyboardInputsDialog
from organizer.ui.coupler_order import ordered_coupler_groups
from organizer.ui.labels import coupler_label as _coupler_label
from organizer.ui.widgets.device_combo import DeviceComboBox
from organizer.ui.widgets.safe_inputs import SafeComboBox


_ROMAN = ("I", "II", "III", "IV", "V", "VI")  # MAX_ORGAN_KEYBOARDS

class KeyboardsPanel:
    def _render_keyboards(self) -> None:
        if not self.organ_service.state.keyboards:
            self.keyboard_body.addWidget(QLabel("No keyboards configured."))
            return
        for keyboard in self.organ_service.state.keyboards:
            card = QGroupBox(keyboard.name)
            layout = QVBoxLayout(card)
            top = QHBoxLayout()
            top.addWidget(
                QLabel(
                    f"{keyboard.keyboard_type}  |  Logical channel {keyboard.channel}"
                )
            )
            if keyboard.inputs:
                count = len(keyboard.inputs)
                label = QLabel(f"{count} input{'s' if count > 1 else ''}")
                label.setObjectName("keyboard-inputs-count")
                top.addWidget(label)
            top.addStretch(1)
            status = QLabel(self._endpoint_status_text(keyboard.device_id))
            top.addWidget(status)
            scan = QPushButton("Scan")
            scan.clicked.connect(
                lambda checked=False, item=keyboard: self._scan_keyboard(item)
            )
            rename = QPushButton("Rename")
            rename.clicked.connect(
                lambda checked=False, item=keyboard: self._rename_keyboard(item)
            )
            remove = QPushButton("Remove")
            remove.clicked.connect(
                lambda checked=False, item=keyboard: self._remove_keyboard(item)
            )
            inputs = QPushButton("Inputs...")
            inputs.setObjectName("keyboard-inputs")
            inputs.clicked.connect(
                lambda checked=False, item=keyboard: self._edit_keyboard_inputs(item)
            )
            top.addWidget(scan)
            top.addWidget(inputs)
            top.addWidget(rename)
            top.addWidget(remove)
            layout.addLayout(top)
            if not is_assigned(keyboard.device_id):
                warning = QLabel(
                    "No MIDI device: this keyboard is silent until you assign one."
                )
                warning.setObjectName("keyboard-unassigned")
                warning.setWordWrap(True)
                layout.addWidget(warning)

            row = QHBoxLayout()
            device_combo = DeviceComboBox()
            device_combo.set_devices(
                self.midi_service.device_infos,
                self.midi_service.device_status,
                keyboard.device_id,
                placeholder=(
                    "(no device)"
                    if not is_assigned(keyboard.device_id)
                    else "Select MIDI device…"
                ),
            )
            row.addWidget(QLabel("Assigned MIDI device"))
            row.addWidget(device_combo, 1)
            swell_combo = SafeComboBox()
            swell_combo.setObjectName("keyboard-swell")
            swell_combo.addItem("None", None)
            for swell in self.organ_service.state.swells:
                swell_combo.addItem(swell.name, swell.object_id)
            index = swell_combo.findData(keyboard.swell_id)
            swell_combo.setCurrentIndex(max(index, 0))
            row.addWidget(QLabel("Swell (Console header)"))
            row.addWidget(swell_combo, 1)
            if keyboard.keyboard_type != "Pedal":
                self._add_manual_rank(row, keyboard)
            swell_combo.currentIndexChanged.connect(
                lambda _index, item=keyboard, combo=swell_combo:
                    self._change_keyboard_swell(item, combo.currentData())
            )
            layout.addLayout(row)
            layout.addLayout(self._position_row(keyboard))
            device_combo.currentIndexChanged.connect(
                lambda _index, item=keyboard, combo=device_combo:
                    self._change_keyboard_device(item, combo.selected_device_id)
            )
            self.keyboard_body.addWidget(card)

    def _add_manual_rank(self, row: QHBoxLayout,
                         keyboard: OrganKeyboard) -> None:
        """Its place among the manuals, I the lowest (models.manual_order)."""
        order = manual_order(self.organ_service.state.keyboards)
        combo = SafeComboBox()
        combo.setObjectName("keyboard-manual-rank")
        for rank, numeral in zip(range(1, len(order) + 1), _ROMAN):
            combo.addItem(numeral, rank)
        combo.setCurrentIndex(order.index(keyboard))
        combo.currentIndexChanged.connect(
            lambda _index, item=keyboard, box=combo:
                self._change_manual_rank(item, box.currentData())
        )
        row.addWidget(QLabel("Manual"))
        row.addWidget(combo)

    def _change_manual_rank(self, keyboard: OrganKeyboard, rank: int) -> None:
        if self._perform(
            lambda: self.organ_service.set_manual_rank(keyboard.object_id, rank)
        ):
            self.midi_service.sync_couplers()  # the pyramid may have turned
            # Another card swapped its number.
            self._refresh(Panel.KEYBOARDS)

    def _position_row(self, keyboard: OrganKeyboard) -> QHBoxLayout:
        """Where the keyboard stands (sound.spatial)."""
        placement = keyboard.placement()
        row = QHBoxLayout()
        combos = {}

        def follow_depth() -> None:
            # A Positiv has no left-right or height of its own: show where it
            # stands, keep the stored values for the other depths.
            positiv = combos["depth"].currentData() == "positiv"
            current = keyboard.placement()
            for name, fixed in (("lr", "center"), ("height", "bottom")):
                box = combos[name]
                box.blockSignals(True)
                box.setCurrentIndex(box.findData(
                    fixed if positiv else getattr(current, name)))
                box.blockSignals(False)
                box.setEnabled(not positiv)

        for axis, title, values in (
                ("lr", "Left-right", LEFT_RIGHT),
                ("height", "Height", HEIGHTS),
                ("depth", "Depth", DEPTHS)):
            combo = SafeComboBox()
            combo.setObjectName(f"keyboard-position-{axis}")
            for value in values:
                combo.addItem(value.capitalize(), value)
            combo.setCurrentIndex(combo.findData(getattr(placement, axis)))
            combo.currentIndexChanged.connect(
                lambda _index, item=keyboard, axis_item=axis, box=combo:
                    self._change_keyboard_position(item, axis_item, box.currentData())
            )
            combos[axis] = combo
            row.addWidget(QLabel(title))
            row.addWidget(combo, 1)
        combos["depth"].currentIndexChanged.connect(lambda _index: follow_depth())
        follow_depth()
        return row

    def _change_keyboard_position(
        self, keyboard: OrganKeyboard, axis: str, value: str
    ) -> None:
        # Only its own combo shows the position: nothing to render.
        if self._perform(
            lambda: self.organ_service.set_keyboard_position(
                keyboard.object_id, axis, value
            )
        ):
            self.sound_service.sync()

    def _render_couplers(self) -> None:
        state = self.organ_service.state
        if not state.keyboards:
            self.coupler_body.addWidget(QLabel("Add a keyboard to create couplers."))
            return
        by_id = {item.object_id: item for item in state.keyboards}
        groups = ordered_coupler_groups(
            state.couplers, self.organ_service.console_keyboard_order()
        )
        for couplers in groups:
            destination = by_id[couplers[0].destination_id]
            group = QGroupBox(f"Destination: {destination.name}")
            group.setObjectName(f"coupler-group-{destination.object_id}")
            # One row per kind (unison, super, sub, melody, bass), one column
            # per source keyboard.
            layout = QGridLayout(group)
            layout.setHorizontalSpacing(24)
            kinds: list[tuple[int, str]] = []
            sources: list[str] = []
            for coupler in couplers:
                kind = (coupler.octave_shift, coupler.mode)
                if kind not in kinds:
                    kinds.append(kind)
                if coupler.source_id not in sources:
                    sources.append(coupler.source_id)
            for coupler in couplers:
                source = by_id[coupler.source_id]
                shift = coupler.octave_shift
                label = _coupler_label(source, destination, shift, coupler.mode)
                user_toggle = QCheckBox(label)
                if coupler.mode != "all":
                    user_toggle.setProperty("couplerMode", coupler.mode)
                user_toggle.setChecked(coupler.enabled)
                self._make_midi_assignable(
                    user_toggle,
                    midi_control_id("coupler", *coupler.key),
                    label,
                )
                self._coupler_toggles.setdefault(coupler.key, []).append(user_toggle)
                user_toggle.toggled.connect(
                    lambda enabled, item=coupler: self._toggle_coupler(item, enabled)
                )
                layout.addWidget(
                    user_toggle,
                    kinds.index((shift, coupler.mode)),
                    sources.index(coupler.source_id),
                    Qt.AlignmentFlag.AlignLeft,
                )
            layout.setColumnStretch(len(sources), 1)
            self.coupler_body.addWidget(group)

    def _add_keyboard(self) -> None:
        dialog = AddKeyboardDialog(
            self.midi_service, self.midi_service.device_infos, self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if not dialog.device_id:
            self._show_error("Select a MIDI device before adding a keyboard.")
            return
        try:
            channel = self.midi_service.suggested_channel(dialog.device_id)
        except ValueError as exc:
            self._show_error(str(exc))
            return
        if not self._free_channel(
            dialog.device_id, channel, dialog.keyboard_name
        ):
            return
        if not self._perform(
            lambda: self.organ_service.add_keyboard(
                dialog.keyboard_name,
                dialog.keyboard_type,
                dialog.device_id,
                channel,
            )
        ):
            return
        self._refresh(*self._keyboard_structure_panels())
        self.midi_service.ensure_assigned_devices()
        self.midi_service.sync_couplers()

    def _scan_keyboard(self, keyboard: OrganKeyboard) -> None:
        if self.midi_service.scanning:
            return
        self._pending_scan_target = ("keyboard", keyboard)
        if not self.midi_service.scan_automatically():
            self._pending_scan_target = None

    def _device_detected(self, info: MidiDeviceInfo) -> None:
        target = self._pending_scan_target
        if target is None or target[0] != "keyboard":
            return
        keyboard = target[1]
        if not isinstance(keyboard, OrganKeyboard):
            return
        self._pending_scan_target = None
        try:
            channel = self.midi_service.suggested_channel(
                info.device_id, keyboard.object_id
            )
        except ValueError as exc:
            self._show_error(str(exc))
            return
        self._assign_keyboard(keyboard, info.device_id, channel)

    def _edit_keyboard_inputs(self, keyboard: OrganKeyboard) -> None:
        if self.midi_service.scanning:
            return
        dialog = KeyboardInputsDialog(
            keyboard, self.organ_service, self.midi_service, self)
        if not dialog.exec():
            return
        if self._perform(
            lambda: self.organ_service.set_keyboard_inputs(
                keyboard.object_id, dialog.result_inputs()
            )
        ):
            # Channels may have changed: register, then route.
            self.midi_service.ensure_assigned_devices()
            self.midi_service.sync_couplers()
        self._refresh(*self._keyboard_structure_panels())

    def _rename_keyboard(self, keyboard: OrganKeyboard) -> None:
        name, accepted = ask_text(
            self, "Rename Keyboard", "Keyboard name:", text=keyboard.name
        )
        if accepted:
            if self._perform(
                lambda: self.organ_service.rename_keyboard(keyboard.object_id, name)
            ):
                self._refresh(*self._keyboard_structure_panels())

    def _remove_keyboard(self, keyboard: OrganKeyboard) -> None:
        if not confirm_delete(self, keyboard.name, "keyboard"):
            return
        for voice in self.organ_service.voices_for_keyboard(keyboard.object_id):
            references = sum(
                voice.voice_id in (item.voice_ids or [])
                for item in self.organ_service.state.keyboards
                if item.object_id != keyboard.object_id
            )
            if voice.is_enabled and not references:
                self.midi_service.release_voice(voice.voice_id)
        if self._perform(lambda: self.organ_service.remove_keyboard(keyboard.object_id)):
            self.midi_service.ensure_assigned_devices()
            self.midi_service.sync_couplers()
            self._refresh(*self._keyboard_structure_panels())
            self.midi_service.ensure_assigned_devices()
            self.midi_service.sync_couplers()

    def _assign_keyboard(
        self, keyboard: OrganKeyboard, device_id: str, channel: int
    ) -> None:
        if not device_id:
            return
        old_device = keyboard.device_id
        old_channel = keyboard.channel
        if not self._free_channel(
            device_id, channel, keyboard.name, keyboard.object_id
        ):
            self._refresh(Panel.KEYBOARDS)
            return
        abandoned = self.midi_service.abandoned_device(keyboard.object_id, device_id)
        if abandoned is not None:
            self.midi_service.release_channel(abandoned)
        try:
            self.midi_service.validate_channel_assignment(device_id, channel)
        except ValueError as exc:
            self._show_error(str(exc))
            # Reset the card's device combo to the unchanged assignment.
            self._refresh(Panel.KEYBOARDS)
            return
        if not self._perform(
            lambda: self.organ_service.assign_keyboard(
                keyboard.object_id, device_id, channel
            )
        ):
            if abandoned is not None:
                self.midi_service.ensure_assigned_devices()  # register it again
            self._refresh(Panel.KEYBOARDS)
            return
        if old_device == device_id and channel != old_channel:
            self.midi_service.assign_channel(device_id, channel)
        else:
            self.midi_service.ensure_assigned_devices()
        # Only the card's device/channel: Generals availability depends on
        # keyboards and the host port, not on a keyboard's device.
        self._refresh(Panel.KEYBOARDS)

    def _free_channel(
        self,
        device_id: str,
        channel: int,
        keyboard_name: str,
        keyboard_id: str | None = None,
    ) -> bool:
        """True when ``channel`` can be given to the device: nobody else has
        it, or the user chose Force and the holders lost it."""
        holders = self.midi_service.channel_holders(device_id, channel, keyboard_id)
        combinations = self.organ_service.state.combinations
        if not holders or (
            combinations is not None and combinations.device_id == device_id
        ):
            return True  # a Combinations endpoint is refused by the assignment
        keyboards = {k.object_id: k for k in self.organ_service.state.keyboards}
        names = {i.device_id: i.name for i in self.midi_service.device_infos}
        used_by, losers = [], []
        for holder, keyboard_ids in holders:
            owned = [f"'{keyboards[i].name}'" for i in keyboard_ids]
            losers += owned
            device = names.get(holder, holder) if holder else "no device"
            used_by.append(
                f"{device} (keyboard {', '.join(owned)})" if owned else device
            )
        text = (f"Logical channel {channel} is already used by "
                f"{'; '.join(used_by)}.\n\n"
                f"Force gives the channel to '{keyboard_name}'.")
        if losers:
            text += f" {', '.join(losers)} will be left without a MIDI device."
        if not confirm(
            self, "Logical channel busy", text,
            confirm_text="Force", destructive=True,
        ):
            return False
        for holder, keyboard_ids in holders:
            for object_id in keyboard_ids:
                if not self._perform(
                    lambda item=object_id:
                        self.organ_service.clear_keyboard_channel(item, channel)
                ):
                    return False
            if holder:
                self.midi_service.release_channel(holder)
        self._refresh(*self._keyboard_structure_panels())
        return True

    @staticmethod
    def _keyboard_structure_panels() -> tuple[Panel, ...]:
        """Panels showing keyboards, their couplers or voice sections: the
        Keyboards cards, Registers (coupler grid, voice groups) and the
        Crescendo and Generals matrices (keyboard sections, coupler rows)."""
        return (Panel.KEYBOARDS, Panel.VOICES, Panel.CRESCENDO, Panel.GENERALS)

    def _change_keyboard_swell(
        self, keyboard: OrganKeyboard, swell_id: str | None
    ) -> None:
        if keyboard.swell_id == swell_id:
            return
        if self._perform(
            lambda: self.organ_service.set_keyboard_swell(
                keyboard.object_id, swell_id
            )
        ):
            # A swell belongs to one keyboard: other cards may have lost it.
            # The Console rebuilds through its structure fingerprint.
            self._refresh(Panel.KEYBOARDS)

    def _change_keyboard_device(
        self, keyboard: OrganKeyboard, device_id: str
    ) -> None:
        channel = keyboard.channel
        others = [
            item for item in self.organ_service.state.keyboards
            if item.object_id != keyboard.object_id
        ]
        if device_id and (
            not is_assigned(keyboard.device_id)
            or any(item.device_id == device_id for item in others)
            or any(item.channel == channel for item in others)
        ):
            # From "no device", onto a device that already plays another
            # keyboard, or leaving a shared one: the old channel cannot be kept.
            try:
                channel = self.midi_service.suggested_channel(
                    device_id, keyboard.object_id
                )
            except ValueError:
                channel = keyboard.channel
        self._assign_keyboard(keyboard, device_id, channel)

    def _toggle_coupler(self, coupler: Coupler, enabled: bool) -> None:
        previous = self.organ_service.effective_state_snapshot()
        if self._perform(
            lambda: self.organ_service.set_coupler(
                coupler.source_id,
                coupler.destination_id,
                coupler.octave_shift,
                enabled,
                coupler.mode,
            )
        ):
            # The engine confirms the request; the model changes on apply.
            self._sync_coupler_toggles(coupler)
            if previous[1].get(coupler.key, False) != coupler.is_enabled:
                if getattr(self, "_active_combination", None) is not None:
                    self._mark_combination_modified()
        else:
            self._sync_coupler_toggles(coupler)

    def _sync_coupler_toggles(self, coupler: Coupler) -> None:
        getattr(self, "_schedule_console_refresh", lambda: None)()
        for toggle in getattr(self, "_coupler_toggles", {}).get(coupler.key, []):
            toggle.blockSignals(True)
            toggle.setChecked(coupler.enabled)
            toggle.blockSignals(False)
