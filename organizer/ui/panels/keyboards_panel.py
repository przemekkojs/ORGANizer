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

from midi.constants import NOTE_ON, STATUS_CHANNEL_MASK, STATUS_COMMAND_MASK
from midi.device import MidiDeviceInfo
from midi.keyboard_options import KeyOptions, map_key
from organizer.ui import aux_labels
from organizer.ui.render_scope import Panel
from sound.spatial import DEPTHS, HEIGHTS, LEFT_RIGHT
from organizer.models import effective_inputs, is_assigned
from organizer.models.organ_objects import DEFAULT_SPLIT_KEY, clamp_split_key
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
_NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
_RANGE_PROMPTS = ("Press the first end key of the keyboard...",
                  "Press the other end key...")


def _key_name(note: int) -> str:
    """Organ octave names: C (36) is the great octave, c1 middle C (60)."""
    octave, pitch = divmod(note, 12)
    name = _NOTE_NAMES[pitch]
    if octave >= 4:
        name, suffix = name.lower(), str(octave - 4) if octave > 4 else ""
    else:
        suffix = str(3 - octave) if octave < 3 else ""
    return f"{name}{suffix}  ({note})"

class KeyboardsPanel:
    def _render_keyboards(self) -> None:
        self._place_facade()
        self._render_virtual_keyboards()
        locked = self.organ_service.state.locked
        add = self._add_buttons.get("Organ Keyboards")
        if add is not None:
            add.setEnabled(not locked)
        if not self.organ_service.state.keyboards:
            self.keyboard_body.addWidget(QLabel("No keyboards configured."))
            return
        if aux_labels.shown():
            floating = QCheckBox("Enable Floating Division")
            floating.setObjectName("keyboards-floating-enabled")
            floating.setChecked(self.organ_service.state.floating_enabled)
            floating.toggled.connect(self._set_floating_enabled)
            floating.setEnabled(not locked)
            self.keyboard_body.addWidget(floating)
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
            rename.setEnabled(not locked)
            remove.setEnabled(not locked)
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
            swell_combo.setEnabled(not locked)
            if keyboard.keyboard_type != "Pedal":
                self._add_manual_rank(row, keyboard)
            swell_combo.currentIndexChanged.connect(
                lambda _index, item=keyboard, combo=swell_combo:
                    self._change_keyboard_swell(item, combo.currentData())
            )
            layout.addLayout(row)
            layout.addLayout(self._position_row(keyboard))
            layout.addLayout(self._key_options_row(keyboard))
            layout.addLayout(self._split_row(keyboard))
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
        combo.setEnabled(not self.organ_service.state.locked)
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
        locked = self.organ_service.state.locked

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
                box.setEnabled(not positiv and not locked)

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
        combos["depth"].setEnabled(not locked)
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

    def _key_options_row(self, keyboard: OrganKeyboard) -> QHBoxLayout:
        """Compass and the historical options (midi.keyboard_options)."""
        row = QHBoxLayout()
        for name, title, object_name in (
                ("key_low", "Lowest key", "keyboard-key-low"),
                ("key_high", "Highest key", "keyboard-key-high")):
            combo = SafeComboBox()
            combo.setObjectName(object_name)
            combo.addItem("Any", -1)
            for note in range(128):
                combo.addItem(_key_name(note), note)
            value = getattr(keyboard, name)
            combo.setCurrentIndex(0 if value is None else value + 1)
            combo.currentIndexChanged.connect(
                lambda _index, item=keyboard, option=name, box=combo:
                    self._change_key_options(
                        item, **{option: None if box.currentData() < 0
                                 else box.currentData()})
            )
            row.addWidget(QLabel(title))
            row.addWidget(combo, 1)
        scan = QPushButton("Scan range")
        scan.setObjectName("keyboard-range-scan")
        scan.clicked.connect(
            lambda _checked=False, item=keyboard: self._scan_key_range(item))
        row.addWidget(scan)
        for name, title, object_name in (
                ("short_octave", "Short octave", "keyboard-short-octave"),
                ("no_cis", "No C#", "keyboard-no-cis"),
                ("inverted", "Inverted", "keyboard-invert")):
            box = QCheckBox(title)
            box.setObjectName(object_name)
            box.setChecked(getattr(keyboard, name))
            if name == "inverted":
                box.setEnabled(
                    keyboard.key_low is not None
                    and keyboard.key_high is not None
                    and not keyboard.short_octave and not keyboard.no_cis)
            box.toggled.connect(
                lambda on, item=keyboard, option=name:
                    self._change_key_options(item, **{option: on}))
            row.addWidget(box)
        if self.organ_service.state.locked:
            for index in range(row.count()):
                widget = row.itemAt(index).widget()
                if not isinstance(widget, QLabel):
                    widget.setEnabled(False)
        return row

    def _change_key_options(self, keyboard: OrganKeyboard, **changes) -> None:
        if self._perform(
            lambda: self.organ_service.set_keyboard_options(
                keyboard.object_id, **changes)
        ):
            self.midi_service.sync_couplers()
        # Other options, and cards sharing the channel, may have changed.
        self._refresh(Panel.KEYBOARDS)

    def _split_row(self, keyboard: OrganKeyboard) -> QHBoxLayout:
        """Bass and discant parts of one keyboard (built-in engine)."""
        row = QHBoxLayout()
        box = QCheckBox("Split keyboard")
        box.setObjectName("keyboard-split")
        box.setChecked(keyboard.split_enabled)
        box.toggled.connect(
            lambda on, item=keyboard: self._change_split(item, enabled=on))
        row.addWidget(box)
        combo = SafeComboBox()
        combo.setObjectName("keyboard-split-key")
        low, high = keyboard.key_low, keyboard.key_high
        for note in range(0 if low is None else low,
                          (127 if high is None else high) + 1):
            combo.addItem(_key_name(note), note)
        key = keyboard.split_key
        if key is None:
            key = clamp_split_key(DEFAULT_SPLIT_KEY, low, high)
        combo.setCurrentIndex(combo.findData(key))
        combo.setEnabled(keyboard.split_enabled)
        combo.currentIndexChanged.connect(
            lambda _index, item=keyboard, source=combo:
                self._change_split(item, key=source.currentData()))
        row.addWidget(QLabel("Discant starts at"))
        row.addWidget(combo, 1)
        scan = QPushButton("Scan split key")
        scan.setObjectName("keyboard-split-scan")
        scan.setEnabled(keyboard.split_enabled)
        scan.clicked.connect(
            lambda _checked=False, item=keyboard: self._scan_split_key(item))
        row.addWidget(scan)
        row.addStretch(1)
        if self.organ_service.state.locked:
            for widget in (box, combo, scan):
                widget.setEnabled(False)
        return row

    def _change_split(self, keyboard: OrganKeyboard, **changes) -> None:
        self._perform(lambda: self.organ_service.set_keyboard_split(
            keyboard.object_id, **changes))
        # Registers enables its A/B/D pickers with the split.
        self._refresh(Panel.KEYBOARDS, Panel.VOICES)

    def _scan_split_key(self, keyboard: OrganKeyboard) -> None:
        """The first key pressed becomes the split key."""
        midi = self.midi_service
        if midi.scanning or not midi.scan_for_note():
            return

        def finish() -> None:
            midi.scan_result.disconnect(result)
            midi.scan_state_changed.disconnect(state_changed)

        def result(kind, info, message) -> None:
            if kind != "note scan" or message[0] & STATUS_COMMAND_MASK != NOTE_ON:
                return
            finish()
            if keyboard not in self.organ_service.state.keyboards:
                return
            note = self._arriving_key(keyboard, info.device_id, message)
            if note is not None:
                # The split works on the note the keyboard's options produce.
                note = map_key(KeyOptions(
                    keyboard.key_low, keyboard.key_high, keyboard.short_octave,
                    keyboard.no_cis, keyboard.inverted), note)
            if note is None:
                self.statusBar().showMessage(
                    f"{keyboard.name}: that key is outside the keyboard", 5000)
                return
            self._change_split(keyboard, key=note)
            self.statusBar().showMessage(
                f"{keyboard.name}: discant from {_key_name(note)}", 5000)

        def state_changed(active: bool, kind: str) -> None:
            if kind == "note scan" and not active:
                finish()
                self.statusBar().showMessage("Split key scan cancelled", 5000)

        midi.scan_result.connect(result)
        midi.scan_state_changed.connect(state_changed)
        self.statusBar().showMessage("Press the first discant key...")

    def _scan_key_range(self, keyboard: OrganKeyboard) -> None:
        """Two presses, in any order, become the lowest and highest key."""
        midi = self.midi_service
        if midi.scanning or not midi.scan_for_note():
            return
        presses: list[tuple[str, int]] = []  # device, keyboard note

        def finish() -> None:
            midi.scan_result.disconnect(result)
            midi.scan_state_changed.disconnect(state_changed)

        def result(kind, info, message) -> None:
            if kind != "note scan" or message[0] & STATUS_COMMAND_MASK != NOTE_ON:
                return
            note = self._arriving_key(keyboard, info.device_id, message)
            if note is not None and (
                    not presses or presses[0][0] == info.device_id):
                presses.append((info.device_id, note))
            if len(presses) < len(_RANGE_PROMPTS):
                if midi.scan_for_note():
                    self.statusBar().showMessage(_RANGE_PROMPTS[len(presses)])
                else:
                    finish()
                return
            finish()
            if keyboard not in self.organ_service.state.keyboards:
                return
            low, high = sorted(key for _, key in presses)
            self._change_key_options(keyboard, key_low=low, key_high=high)
            self.statusBar().showMessage(
                f"{keyboard.name}: {_key_name(low)} to {_key_name(high)}", 5000)

        def state_changed(active: bool, kind: str) -> None:
            # Ended without a key; the next scan of the pair is already running.
            if kind == "note scan" and not active and not midi.scanning:
                finish()
                self.statusBar().showMessage("Range scan cancelled", 5000)

        midi.scan_result.connect(result)
        midi.scan_state_changed.connect(state_changed)
        self.statusBar().showMessage(_RANGE_PROMPTS[0])

    @staticmethod
    def _arriving_key(
        keyboard: OrganKeyboard, device_id: str, message: list[int]
    ) -> int | None:
        """The note a scanned key arrives on the keyboard as (the input's
        transposition applied), or None for another keyboard's device."""
        note = message[1]
        inputs = effective_inputs(keyboard)
        if not any(is_assigned(i.device_id) for i in inputs):
            return note
        channel = (message[0] & STATUS_CHANNEL_MASK) + 1
        for item in inputs:
            if (item.device_id == device_id
                    and item.channel in (None, channel)
                    and item.low <= note <= item.high):
                shifted = note + item.transpose
                return shifted if 0 <= shifted <= 127 else None
        return None

    def _set_floating_enabled(self, enabled: bool) -> None:
        if self._perform(lambda: self.organ_service.set_floating_enabled(enabled)):
            self.sound_service.sync_section()
            self._schedule_console_refresh()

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
