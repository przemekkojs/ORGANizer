"""Controller sections (Swell, General Swell, Crescendo, Combinations devices): cards and actions.

Mixed into MainWindow; methods operate on the window's state and
widgets so they stay callable as ``MainWindow.<method>``."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget,
    QCheckBox,
    QDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
)

from midi.device import MidiDeviceInfo
from organizer.ui.dialogs.cc_calibration_dialog import CcCalibrationDialog
from organizer.ui.render_scope import Panel
from organizer.ui.dialogs.messages import ask_text
from organizer.models import (
    ControllerObject,
    GeneralSwellObject,
    midi_control_id,
)
from organizer.ui.dialogs.add_controller_dialog import AddControllerDialog
from organizer.ui.dialogs.confirm_delete_dialog import confirm_delete
from organizer.ui.widgets.device_combo import DeviceComboBox
from organizer.ui.widgets.crescendo_matrix import CrescendoMatrix
from organizer.ui.widgets.safe_inputs import SafeComboBox, SafeSlider, SafeSpinBox
from organizer.ui.widgets.swell_curve_view import SwellCurveView
from sound.expression import MAX_SWELL_DEPTH_DB


_SWELL_SHAPE_LABELS = (
    ("quadratic", "Quadratic"), ("linear", "Linear"), ("sqrt", "Square root"),
    ("log", "Logarithmic"), ("scurve", "S-curve"),
)


class ControllersPanel:
    def _render_combinations_device(self) -> None:
        """Combinations tab: the Combinations device card and controls."""
        state = self.organ_service.state
        self._render_single_controller(
            "Combinations",
            state.combinations,
            self.combinations_body,
            with_slider=False,
        )
        self._render_combination_controls()
        combinations_add = self._add_buttons.get("Combinations")
        if combinations_add is not None:
            combinations_add.setEnabled(state.combinations is None)

    def _render_crescendo(self) -> None:
        """Crescendo tab: device card, named configs and stage matrix."""
        state = self.organ_service.state
        self._render_single_controller(
            "Crescendo", state.crescendo, self.crescendo_body, with_slider=True
        )
        self._render_crescendo_config_controls()
        matrix = CrescendoMatrix(self.crescendo_section)
        matrix.add_stage_requested.connect(self._add_crescendo_stage)
        matrix.remove_stage_requested.connect(self._remove_crescendo_stage)
        matrix.routing_changed.connect(self._set_crescendo_route)
        matrix.render(
            self._crescendo_voice_sections(),
            self._crescendo_unassigned_voices(),
            self._crescendo_couplers(),
            state.crescendo_stages,
            tremolos=self._crescendo_tremolo_rows(),
            **self._matrix_aux_rows(),
        )
        self.crescendo_matrix = matrix
        self.crescendo_body.addWidget(matrix, 1)

    def _render_swells(self) -> None:
        """Swells tab: Swell and General Swell cards."""
        state = self.organ_service.state
        add = self._add_buttons.get("Swell")
        if add is not None:
            add.setEnabled(not state.locked)
        if not state.swells:
            self.swell_body.addWidget(QLabel("No Swell objects configured."))
        for controller in state.swells:
            self.swell_body.addWidget(
                self._controller_card("Swell", controller, with_slider=True)
            )
        if not state.general_swells:
            self.general_swell_body.addWidget(
                QLabel("No General Swell objects configured.")
            )
        for controller in state.general_swells:
            self.general_swell_body.addWidget(
                self._controller_card(
                    "General Swell", controller, with_slider=True
                )
            )

    def _render_single_controller(
        self, kind: str, controller, body: QVBoxLayout, *, with_slider: bool
    ) -> None:
        if controller is None:
            body.addWidget(QLabel(f"No {kind} object configured."))
        else:
            body.addWidget(
                self._controller_card(kind, controller, with_slider=with_slider)
            )

    def _controller_card(
        self,
        kind: str,
        controller: ControllerObject,
        *,
        with_slider: bool,
    ) -> QGroupBox:
        card = QGroupBox(controller.name)
        curve = None
        if kind == "Swell":
            # Settings in two thirds of the card, the curve in the rest.
            columns = QHBoxLayout(card)
            layout = QVBoxLayout()
            columns.addLayout(layout, 2)
            curve = SwellCurveView()
            curve.set_curve(controller.swell_depth_db, controller.swell_shape)
            curve.set_value(controller.value if controller.value_received else None)
            columns.addWidget(curve, 1)
        else:
            layout = QVBoxLayout(card)
        heading = QHBoxLayout()
        heading.addWidget(
            QLabel(self._endpoint_status_text(controller.device_id))
        )
        heading.addStretch(1)
        scan = None
        if kind != "Combinations":
            scan = QPushButton("Scan")
            scan.clicked.connect(
                lambda checked=False, item=controller:
                    self._scan_controller(item)
            )
        rename = QPushButton("Rename")
        rename.clicked.connect(
            lambda checked=False, item=controller, item_kind=kind:
                self._rename_controller(item_kind, item)
        )
        if scan is not None:
            heading.addWidget(scan)
        heading.addWidget(rename)
        fixed = kind == "Swell" and self.organ_service.state.locked
        rename.setEnabled(not fixed)
        if kind != "Crescendo":  # the one Crescendo always exists
            remove = QPushButton("Remove")
            remove.clicked.connect(
                lambda checked=False, item=controller, item_kind=kind:
                    self._remove_controller(item_kind, item)
            )
            remove.setEnabled(not fixed)
            heading.addWidget(remove)
        layout.addLayout(heading)

        device_row = QHBoxLayout()
        device_combo = DeviceComboBox()
        device_combo.setObjectName("controller-device")
        device_combo.set_devices(
            self.midi_service.device_infos,
            self.midi_service.device_status,
            controller.device_id,
            placeholder=(
                "(no device)" if not controller.device_id else "Select MIDI device…"
            ),
        )
        device_combo.currentIndexChanged.connect(
            lambda _index, item=controller, item_kind=kind, combo=device_combo:
                self._update_controller(
                    item_kind, item, device_id=combo.selected_device_id
                )
        )
        device_row.addWidget(QLabel("MIDI device"))
        device_row.addWidget(device_combo, 1)
        if kind != "Combinations":
            cc_input = SafeSpinBox()
            cc_input.setObjectName("controller-cc")
            cc_input.setRange(0, 127)
            cc_input.setValue(controller.cc)
            cc_input.valueChanged.connect(
                lambda cc, item=controller, item_kind=kind:
                    self._update_controller(item_kind, item, cc=cc)
            )
            device_row.addWidget(QLabel("CC"))
            device_row.addWidget(cc_input)
        layout.addLayout(device_row)
        if kind != "Combinations":
            options_row = QHBoxLayout()
            active = QCheckBox("Send OUT")
            active.setObjectName("controller-active")
            active.setChecked(controller.active)
            self._make_midi_assignable(
                active,
                midi_control_id(
                    "controller-active", kind, controller.object_id
                ),
                f"{kind}: {controller.name} output",
            )
            active.toggled.connect(
                lambda enabled, item=controller, item_kind=kind:
                    self._update_controller(item_kind, item, active=enabled)
            )
            inverted = QCheckBox("Invert MIDI Value")
            inverted.setObjectName("controller-inverted")
            inverted.setChecked(controller.inverted)
            inverted.toggled.connect(
                lambda enabled, item=controller, item_kind=kind:
                    self._update_controller(item_kind, item, inverted=enabled)
            )
            host_confirms = QCheckBox("Host confirmation")
            host_confirms.setObjectName("controller-host-confirms")
            host_confirms.setChecked(controller.host_confirms)
            host_confirms.toggled.connect(
                lambda enabled, item=controller, item_kind=kind:
                    self._update_controller(
                        item_kind, item, host_confirms=enabled
                    )
            )
            for box in (active, inverted, host_confirms):
                options_row.addWidget(box)
            options_row.addStretch(1)
            layout.addLayout(options_row)

        if with_slider:
            value_row = QHBoxLayout()
            value_label = QLabel(self._controller_value_text(kind, controller))
            value_row.addWidget(value_label)
            value_row.addStretch(1)
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(0, 127)
            slider.setValue(controller.value)
            slider.valueChanged.connect(
                lambda value, item=controller, item_kind=kind:
                    self._set_controller_value(item_kind, item, value)
            )
            layout.addLayout(value_row)
            range_row = QHBoxLayout()
            range_row.addWidget(self._cc_limit(kind, controller, "cc_min", "CC min"))
            range_row.addWidget(slider, 1)
            range_row.addWidget(self._cc_limit(kind, controller, "cc_max", "CC max"))
            layout.addLayout(range_row)
            self._controller_views[controller.object_id] = (slider, value_label)
            if curve is not None:
                slider.curve_view = curve  # follows the pedal with the slider

        if curve is not None:
            layout.addLayout(self._swell_shape_row(controller, curve))

        if isinstance(controller, GeneralSwellObject):
            assigned = set(controller.swell_ids)
            for swell in self.organ_service.state.swells:
                checkbox = QCheckBox(swell.name)
                checkbox.setChecked(swell.object_id in assigned)
                checkbox.toggled.connect(
                    lambda enabled, item=controller, swell_item=swell:
                        self._assign_swell(item, swell_item, enabled)
                )
                layout.addWidget(checkbox)
        return card

    def _swell_shape_row(
        self, swell: ControllerObject, curve: SwellCurveView
    ) -> QHBoxLayout:
        row = QHBoxLayout()
        row.addWidget(QLabel("Depth"))
        depth = SafeSlider(Qt.Orientation.Horizontal)
        depth.setObjectName("swell-depth")
        depth.setRange(0, int(MAX_SWELL_DEPTH_DB))
        depth.setValue(round(swell.swell_depth_db))
        label = QLabel(f"-{depth.value()} dB")
        shape = SafeComboBox()
        shape.setObjectName("swell-shape")
        for key, text in _SWELL_SHAPE_LABELS:
            shape.addItem(text, key)
        shape.setCurrentIndex(shape.findData(swell.swell_shape))
        depth.valueChanged.connect(
            lambda value, item=swell:
                self._set_swell_shape(item, curve, label, depth_db=value)
        )
        shape.currentIndexChanged.connect(
            lambda _index, item=swell:
                self._set_swell_shape(item, curve, label, shape=shape.currentData())
        )
        row.addWidget(depth, 1)
        row.addWidget(label)
        row.addWidget(QLabel("Curve"))
        row.addWidget(shape)
        depth.setEnabled(not self.organ_service.state.locked)
        shape.setEnabled(not self.organ_service.state.locked)
        return row

    def _set_swell_shape(
        self, swell: ControllerObject, curve: SwellCurveView, label: QLabel, **changes
    ) -> None:
        if not self._perform(
            lambda: self.organ_service.set_swell_shape(swell.object_id, **changes)
        ):
            return
        label.setText(f"-{round(swell.swell_depth_db)} dB")
        curve.set_curve(swell.swell_depth_db, swell.swell_shape)
        self.sound_service.sync_modulation()

    def _cc_limit(
        self, kind: str, controller: ControllerObject, attribute: str, text: str
    ) -> QWidget:
        box = QWidget()
        layout = QHBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel(text))
        spin = SafeSpinBox()
        spin.setObjectName(f"controller-{attribute.replace('_', '-')}")
        spin.setRange(0, 127)
        spin.setValue(getattr(controller, attribute))
        spin.setKeyboardTracking(False)  # typing "100" must not pass through "1"
        spin.valueChanged.connect(
            lambda value, item=controller, item_kind=kind, name=attribute:
                self._update_controller(item_kind, item, **{name: value})
        )
        layout.addWidget(spin)
        return box

    def _scan_controller(self, controller: ControllerObject) -> None:
        if self.midi_service.scanning:
            return
        if not self.midi_service.start_cc_calibration():
            return
        dialog = CcCalibrationDialog(controller.name, self.midi_service, self)
        dialog.exec()
        if dialog.found is None:
            return
        device_id, cc, low, high = dialog.found
        kind = self._controller_kind(controller)
        self._update_controller(
            kind, controller, device_id=device_id, cc=cc, cc_min=low, cc_max=high)
        self._refresh(*self._controller_panels(kind))

    def _scan_result(
        self, scan_kind: str, info: MidiDeviceInfo, message: list[int]
    ) -> None:
        target = self._pending_scan_target
        if target is None or target[0] != "controller":
            return
        controller = target[1]
        if not isinstance(controller, ControllerObject):
            return
        if scan_kind != "CC scan":
            return
        self._pending_scan_target = None
        self._update_controller(
            self._controller_kind(controller),
            controller,
            device_id=info.device_id,
            cc=message[1],
        )
        self._refresh(
            *self._controller_panels(self._controller_kind(controller))
        )

    @staticmethod
    def _controller_panels(kind: str) -> tuple[Panel, ...]:
        """The panel holding a controller kind's card. Swells and General
        Swells share the Swells tab (General Swell cards list the Swells)."""
        if kind == "Crescendo":
            return (Panel.CRESCENDO,)
        if kind == "Combinations":
            return (Panel.COMBINATIONS,)
        return (Panel.CONTROLLERS,)

    @classmethod
    def _controller_structure_panels(cls, kind: str) -> tuple[Panel, ...]:
        """Adding/removing a controller: its card, and for the Crescendo
        its contributions (coupler 'Crescendo' boxes on Registers)."""
        panels = cls._controller_panels(kind)
        if kind == "Crescendo":
            panels += (Panel.VOICES,)
        if kind == "Swell":
            # Keyboard cards list the Swells in their swell picker.
            panels += (Panel.KEYBOARDS,)
        return panels

    def _controller_kind(self, controller: ControllerObject) -> str:
        if self.organ_service.state.crescendo is controller:
            return "Crescendo"
        if isinstance(controller, GeneralSwellObject):
            return "General Swell"
        return "Swell"

    def _add_controller(self, kind: str) -> None:
        dialog = AddControllerDialog(
            kind,
            self.midi_service,
            self.midi_service.device_infos,
            default_name=kind,
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if not dialog.device_id:
            self._show_error("Select a MIDI device before adding this object.")
            return
        if kind == "Combinations":
            self._perform(
                lambda: self.organ_service.add_controller(
                    kind, dialog.object_name, dialog.device_id
                )
            )
        else:
            self._perform(
                lambda: self.organ_service.add_controller(
                    kind,
                    dialog.object_name,
                    dialog.device_id,
                    dialog.cc,
                )
            )
        self._refresh(*self._controller_structure_panels(kind))
        self.midi_service.ensure_assigned_devices()

    def _add_general_swell(self) -> None:
        dialog = AddControllerDialog(
            "General Swell",
            self.midi_service,
            self.midi_service.device_infos,
            default_name="General Swell",
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if not dialog.device_id:
            self._show_error("Select a MIDI device before adding this object.")
            return
        self._perform(
            lambda: self.organ_service.add_general_swell(
                dialog.object_name, dialog.device_id, dialog.cc
            )
        )
        self._refresh(Panel.CONTROLLERS)
        self.midi_service.ensure_assigned_devices()

    def _rename_controller(
        self, kind: str, controller: ControllerObject
    ) -> None:
        name, accepted = ask_text(
            self, f"Rename {kind}", "Object name:", text=controller.name
        )
        if accepted and self._perform(
            lambda: self.organ_service.update_controller(
                kind, controller.object_id, name=name
            )
        ):
            panels = self._controller_panels(kind)
            if kind == "Swell":
                panels += (Panel.KEYBOARDS,)  # swell picker on keyboard cards
            self._refresh(*panels)

    def _remove_controller(self, kind: str, controller: ControllerObject) -> None:
        if not confirm_delete(self, controller.name, kind):
            return
        if self._perform(
            lambda: self.organ_service.remove_controller(kind, controller.object_id)
        ):
            self._refresh(*self._controller_structure_panels(kind))
            self.midi_service.ensure_assigned_devices()

    def _update_controller(
        self,
        kind: str,
        controller: ControllerObject,
        *,
        device_id: str | None = None,
        cc: int | None = None,
        active: bool | None = None,
        inverted: bool | None = None,
        host_confirms: bool | None = None,
        cc_min: int | None = None,
        cc_max: int | None = None,
    ) -> None:
        if device_id == "" and kind != "Crescendo":
            return
        if not self._perform(
            lambda: self.organ_service.update_controller(
                kind,
                controller.object_id,
                device_id=device_id,
                cc=cc,
                active=active,
                inverted=inverted,
                host_confirms=host_confirms,
                cc_min=cc_min,
                cc_max=cc_max,
            )
        ):
            # Reset the card's inputs to the unchanged model.
            self._refresh(*self._controller_panels(kind))
            return
        if device_id is not None:
            self.midi_service.ensure_assigned_devices()
        if active is not None:
            # The card's 'Active' box (stale when toggled from the Console);
            # the Crescendo's also drives Registers coupler 'Crescendo' boxes.
            panels = self._controller_panels(kind)
            if kind == "Crescendo":
                panels += (Panel.VOICES,)
            self._refresh(*panels)

    def _set_controller_value(
        self, kind: str, controller: ControllerObject, value: int
    ) -> None:
        if controller.value == value:
            return
        crescendo_before = (
            self._crescendo_state_snapshot() if kind == "Crescendo" else None
        )
        changed = self.organ_service.set_value(kind, controller.object_id, value)
        self._sync_controller_values(changed)
        if kind in {"Crescendo", "Swell"}:
            if crescendo_before is not None:
                self._sync_crescendo_outputs(crescendo_before)
            if controller.active:
                midi_value = 127 - value if controller.inverted else value
                self.midi_service.send_cc(
                    controller.device_id, controller.cc, midi_value
                )
        elif kind == "General Swell":
            if controller.active:
                for swell in changed[1:]:
                    if swell.active:
                        midi_value = (
                            127 - swell.value if swell.inverted else swell.value
                        )
                        self.midi_service.send_cc(
                            swell.device_id, swell.cc, midi_value
                        )

    def _sync_controller_values(
        self, controllers: list[ControllerObject] | None = None
    ) -> None:
        items = controllers or [
            item
            for item in (
                self.organ_service.state.crescendo,
                *self.organ_service.state.swells,
                *self.organ_service.state.general_swells,
            )
            if item is not None
        ]
        for item in items:
            controls = self._controller_views.get(item.object_id)
            if controls is None:
                continue
            slider, label = controls
            slider.blockSignals(True)
            slider.setValue(item.value)
            slider.blockSignals(False)
            label.setText(
                self._controller_value_text(self._controller_kind(item), item)
            )
            curve = getattr(slider, "curve_view", None)
            if curve is not None:
                curve.set_value(item.value if item.value_received else None)
        self.sound_service.sync_modulation()  # swells drive the engine
        self._schedule_console_refresh()

    def _controller_value_text(
        self, kind: str, controller: ControllerObject
    ) -> str:
        if kind == "Crescendo":
            stage = self.organ_service.crescendo_stage_for_cc(controller.value)
            return f"Stage: {stage} (CC {controller.value})"
        return f"Value: {controller.value}"

    def _assign_swell(
        self,
        general: GeneralSwellObject,
        swell: ControllerObject,
        assigned: bool,
    ) -> None:
        self._perform(
            lambda: self.organ_service.assign_general_swell(
                general.object_id, swell.object_id, assigned
            )
        )
