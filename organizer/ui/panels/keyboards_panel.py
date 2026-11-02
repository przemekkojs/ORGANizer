"""Keyboards tab and couplers section: keyboard and coupler actions.

Mixed into MainWindow; methods operate on the window's state and
widgets so they stay callable as ``MainWindow.<method>``."""

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QInputDialog,
)

from midi.device import MidiDeviceInfo
from organizer.models import (
    Coupler,
    OrganKeyboard,
    midi_control_id,
)
from organizer.ui.dialogs.add_keyboard_dialog import AddKeyboardDialog
from organizer.ui.dialogs.confirm_delete_dialog import confirm_delete
from organizer.ui.widgets.device_combo import DeviceComboBox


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
            top.addWidget(scan)
            top.addWidget(rename)
            top.addWidget(remove)
            layout.addLayout(top)

            form = QFormLayout()
            device_combo = DeviceComboBox()
            device_combo.set_devices(
                self.midi_service.device_infos,
                self.midi_service.device_status,
                keyboard.device_id,
            )
            form.addRow("Assigned MIDI device", device_combo)
            layout.addLayout(form)
            device_combo.currentIndexChanged.connect(
                lambda _index, item=keyboard, combo=device_combo:
                    self._change_keyboard_device(item, combo.selected_device_id)
            )
            self.keyboard_body.addWidget(card)

    def _render_couplers(self) -> None:
        state = self.organ_service.state
        if not state.keyboards:
            self.coupler_body.addWidget(QLabel("Add a keyboard to create couplers."))
            return
        for destination in state.keyboards:
            group = QGroupBox(f"Destination: {destination.name}")
            layout = QVBoxLayout(group)
            couplers = [
                item
                for item in state.couplers
                if item.destination_id == destination.object_id
            ]
            for source in state.keyboards:
                row = QHBoxLayout()
                row.addWidget(QLabel(source.name))
                for shift in (0, 12, -12):
                    coupler = next(
                        item
                        for item in couplers
                        if item.source_id == source.object_id
                        and item.octave_shift == shift
                    )
                    user_toggle = QCheckBox(
                        _coupler_label(source, destination, shift)
                    )
                    user_toggle.setChecked(coupler.enabled)
                    self._make_midi_assignable(
                        user_toggle,
                        midi_control_id("coupler", *coupler.key),
                        _coupler_label(source, destination, shift),
                    )
                    self._coupler_toggles.setdefault(
                        coupler.key, []
                    ).append(user_toggle)
                    user_toggle.toggled.connect(
                        lambda enabled, item=coupler:
                            self._toggle_coupler(item, enabled)
                    )
                    crescendo_toggle = QCheckBox("Crescendo")
                    crescendo_toggle.setChecked(coupler.crescendo_enabled)
                    crescendo_toggle.setEnabled(False)
                    self._crescendo_coupler_toggles.setdefault(
                        coupler.key, []
                    ).append(crescendo_toggle)
                    general_toggle = QCheckBox("General")
                    general_toggle.setChecked(coupler.general_enabled is True)
                    general_toggle.setEnabled(False)
                    general_toggle.setToolTip(
                        "Active because of the currently triggered General"
                    )
                    self._general_coupler_toggles.setdefault(
                        coupler.key, []
                    ).append(general_toggle)
                    row.addWidget(user_toggle)
                    row.addWidget(crescendo_toggle)
                    row.addWidget(general_toggle)
                row.addStretch(1)
                layout.addLayout(row)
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
        if not self._perform(
            lambda: self.organ_service.add_keyboard(
                dialog.keyboard_name,
                dialog.keyboard_type,
                dialog.device_id,
                self.midi_service.suggested_channel(dialog.device_id),
            )
        ):
            return
        self._render_all()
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

    def _rename_keyboard(self, keyboard: OrganKeyboard) -> None:
        name, accepted = QInputDialog.getText(
            self, "Rename Keyboard", "Keyboard name:", text=keyboard.name
        )
        if accepted:
            if self._perform(
                lambda: self.organ_service.rename_keyboard(keyboard.object_id, name)
            ):
                self._render_all()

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
                self.midi_service.send_voice_state(voice.voice_id, False)
        if self._perform(lambda: self.organ_service.remove_keyboard(keyboard.object_id)):
            self._render_all()
            self.midi_service.ensure_assigned_devices()
            self.midi_service.sync_couplers()

    def _assign_keyboard(
        self, keyboard: OrganKeyboard, device_id: str, channel: int
    ) -> None:
        if not device_id:
            return
        old_device = keyboard.device_id
        old_channel = keyboard.channel
        try:
            self.midi_service.validate_channel_assignment(device_id, channel)
        except ValueError as exc:
            self._show_error(str(exc))
            self._render_all()
            return
        if not self._perform(
            lambda: self.organ_service.assign_keyboard(
                keyboard.object_id, device_id, channel
            )
        ):
            self._render_all()
            return
        if old_device == device_id and channel != old_channel:
            self.midi_service.assign_channel(device_id, channel)
        else:
            self.midi_service.ensure_assigned_devices()
        self._render_all()

    def _change_keyboard_device(
        self, keyboard: OrganKeyboard, device_id: str
    ) -> None:
        self._assign_keyboard(keyboard, device_id, keyboard.channel)

    def _toggle_coupler(self, coupler: Coupler, enabled: bool) -> None:
        previous = self.organ_service.effective_state_snapshot()
        if self._perform(
            lambda: self.organ_service.set_coupler(
                coupler.source_id,
                coupler.destination_id,
                coupler.octave_shift,
                enabled,
            )
        ):
            self._sync_coupler_toggles(coupler)
            self._perform(
                lambda: self.midi_service.sync_effective_state(previous)
            )
            if previous[1].get(coupler.key, False) != coupler.is_enabled:
                if getattr(self, "_active_combination", None) is not None:
                    self._mark_combination_modified()
        else:
            self._sync_coupler_toggles(coupler)

    def _sync_coupler_toggles(self, coupler: Coupler) -> None:
        for toggle in getattr(self, "_coupler_toggles", {}).get(coupler.key, []):
            toggle.blockSignals(True)
            toggle.setChecked(coupler.enabled)
            toggle.blockSignals(False)
        for toggle in getattr(
            self, "_crescendo_coupler_toggles", {}
        ).get(coupler.key, []):
            toggle.blockSignals(True)
            toggle.setChecked(coupler.crescendo_enabled)
            toggle.blockSignals(False)
        for toggle in getattr(
            self, "_general_coupler_toggles", {}
        ).get(coupler.key, []):
            toggle.blockSignals(True)
            toggle.setChecked(coupler.general_enabled is True)
            toggle.blockSignals(False)

    def _coupler_state_received(self, note: int, enabled: bool) -> None:
        coupler = next(
            (
                item
                for item in self.organ_service.state.couplers
                if item.midi_note == note
            ),
            None,
        )
        if coupler is None or coupler.enabled == enabled:
            return
        was_enabled = coupler.is_enabled
        if self._perform(
            lambda: self.organ_service.set_coupler_by_midi_note(note, enabled)
        ):
            self._sync_coupler_toggles(coupler)
            if was_enabled != coupler.is_enabled:
                self.midi_service.sync_couplers()
                if getattr(self, "_active_combination", None) is not None:
                    self._mark_combination_modified()


def _coupler_label(
    source: OrganKeyboard, destination: OrganKeyboard, octave_shift: int
) -> str:
    if source.object_id == destination.object_id:
        if octave_shift == -12:
            return f"{source.name}-Sub"
        if octave_shift == 12:
            return f"{source.name}-Super"
        return f"{source.name}/{destination.name}"
    label = f"{source.name}/{destination.name}"
    if octave_shift == -12:
        label += "-Sub"
    elif octave_shift == 12:
        label += "-Super"
    return label
