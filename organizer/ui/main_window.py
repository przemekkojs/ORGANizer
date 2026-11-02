from collections.abc import Callable
import copy

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
    QInputDialog,
)

from midi.device import MidiDeviceInfo
from midi.exceptions import MidiException
from organizer.models import (
    ControllerObject,
    Coupler,
    GeneralSwellObject,
    OrganKeyboard,
    Voice,
    COMBINATION_SET_CONTROL_ID,
    combination_controls,
    midi_control_id,
)
from organizer.services.midi_service import MidiService
from organizer.services.organ_service import OrganService
from organizer.ui.dialogs.add_controller_dialog import AddControllerDialog
from organizer.ui.dialogs.add_keyboard_dialog import AddKeyboardDialog
from organizer.ui.dialogs.confirm_delete_dialog import confirm_delete
from organizer.ui.dialogs.midi_devices_dialog import MidiDevicesDialog
from organizer.ui.dialogs.midi_assignment_dialog import MidiAssignmentDialog
from organizer.ui.dialogs.voice_dialog import VoiceDialog
from organizer.ui.widgets.device_combo import DeviceComboBox
from organizer.ui.widgets.crescendo_matrix import CrescendoMatrix
from organizer.ui.widgets.generals_matrix import GeneralsMatrix


class MainWindow(QMainWindow):
    def __init__(
        self,
        organ_service: OrganService | None = None,
        midi_service: MidiService | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.organ_service = organ_service or OrganService()
        self.midi_service = midi_service or MidiService(self.organ_service)
        self.setWindowTitle("ORGANizer")
        self.resize(1180, 820)
        self.setMinimumSize(780, 560)
        self._controller_views: dict[str, tuple[QSlider, QLabel]] = {}
        self._voice_toggles: dict[int, list[QCheckBox]] = {}
        self._crescendo_voice_toggles: dict[int, list[QCheckBox]] = {}
        self._general_voice_toggles: dict[int, list[QCheckBox]] = {}
        self._coupler_toggles: dict[
            tuple[str, str, int], list[QCheckBox]
        ] = {}
        self._crescendo_coupler_toggles: dict[
            tuple[str, str, int], list[QCheckBox]
        ] = {}
        self._general_coupler_toggles: dict[
            tuple[str, str, int], list[QCheckBox]
        ] = {}
        self._add_buttons: dict[str, QPushButton] = {}
        self._pending_scan_target: tuple[str, object] | None = None
        self._active_combination: int | None = None
        self._combination_set_mode = False
        self._combination_actions: dict[str, Callable[[], None]] = {}
        self._combination_widgets: dict[str, QWidget] = {}
        self._build_ui()
        self._build_menu()
        self._connect_services()
        self._render_all()
        self._message_timer = QTimer(self)
        self._message_timer.setInterval(30)
        self._message_timer.timeout.connect(self._poll_midi)
        self._message_timer.start()
        QTimer.singleShot(0, self.midi_service.start)

    def _build_ui(self) -> None:
        central = QWidget()
        outer_layout = QVBoxLayout(central)
        self.master_section, self.master_body = self._make_section(
            "Master Controls"
        )
        self.rescan_button = QPushButton("Rescan MIDI")
        self.scan_status = QLabel("Idle")
        self.connection_status = QLabel("No scan yet")
        self.application_status = QLabel("Ready")
        self.through_button = QCheckBox("MIDI Through")
        self.through_button.setChecked(self.midi_service.driver.router.midi_through)

        master_layout = QHBoxLayout()
        master_layout.addWidget(self.rescan_button)
        master_layout.addWidget(QLabel("MIDI:"))
        master_layout.addWidget(self.connection_status, 1)
        master_layout.addWidget(QLabel("Application:"))
        master_layout.addWidget(self.application_status, 1)
        master_layout.addWidget(self.through_button)
        master_layout.addWidget(self.scan_status)
        self.master_body.addLayout(master_layout)
        outer_layout.addWidget(self.master_section)

        self.tab_widget = QTabWidget()
        outer_layout.addWidget(self.tab_widget, 1)

        self.keyboard_section, self.keyboard_body = self._make_section(
            "Organ Keyboards", self._add_keyboard
        )
        self.coupler_section, self.coupler_body = self._make_section("Couplers")
        self.combinations_section, self.combinations_body = self._make_section(
            "Combinations", lambda: self._add_controller("Combinations")
        )
        self.crescendo_section, self.crescendo_body = self._make_section(
            "Crescendo", lambda: self._add_controller("Crescendo")
        )
        self.generals_section, self.generals_body = self._make_section(
            "Generals", self._add_general
        )
        self.swell_section, self.swell_body = self._make_section(
            "Swell", lambda: self._add_controller("Swell")
        )
        self.general_swell_section, self.general_swell_body = self._make_section(
            "General Swell", self._add_general_swell
        )
        self.voices_section, self.voices_body = self._make_section("Voices")

        self.instrument_page = QWidget()
        instrument_layout = QVBoxLayout(self.instrument_page)
        instrument_layout.setContentsMargins(8, 8, 8, 8)
        profile_row = QHBoxLayout()
        profile_row.addWidget(QLabel("Profiles:"))
        self.profile_selector = QComboBox()
        profile_row.addWidget(self.profile_selector, 1)
        self.load_profile_button = QPushButton("Load")
        self.load_profile_button.clicked.connect(self._load_selected_profile)
        profile_row.addWidget(self.load_profile_button)
        instrument_layout.addLayout(profile_row)
        active_row = QHBoxLayout()
        active_row.addWidget(QLabel("Active profile:"))
        self.active_profile_label = QLabel("None")
        active_row.addWidget(self.active_profile_label, 1)
        instrument_layout.addLayout(active_row)
        profile_actions = QHBoxLayout()
        self.create_profile_button = QPushButton("Save as New Profile")
        self.create_profile_button.clicked.connect(self._create_profile)
        self.create_empty_profile_button = QPushButton("Create Empty Profile")
        self.create_empty_profile_button.clicked.connect(
            self._create_empty_profile
        )
        self.save_profile_button = QPushButton("Save Profile Changes")
        self.save_profile_button.clicked.connect(self._save_profile)
        self.rename_profile_button = QPushButton("Rename Profile")
        self.rename_profile_button.clicked.connect(self._rename_profile)
        self.delete_profile_button = QPushButton("Delete Profile")
        self.delete_profile_button.clicked.connect(self._delete_profile)
        for button in (
            self.create_profile_button,
            self.create_empty_profile_button,
            self.save_profile_button,
            self.rename_profile_button,
            self.delete_profile_button,
        ):
            profile_actions.addWidget(button)
        instrument_layout.addLayout(profile_actions)
        self.profile_error_label = QLabel()
        self.profile_error_label.setWordWrap(True)
        self.profile_error_label.setStyleSheet("color: #9c2f2f;")
        instrument_layout.addWidget(self.profile_error_label)
        instrument_layout.addWidget(
            QLabel(
                "To migrate an existing configuration, save it as a new profile. "
                "The original organizer.json file is retained."
            )
        )
        instrument_layout.addStretch(1)
        self.tab_widget.insertTab(0, self.instrument_page, "Instrument")

        self._add_panel_tab(
            "Keyboards",
            (self.keyboard_section,),
        )
        self._add_panel_tab(
            "Swells",
            (self.swell_section, self.general_swell_section),
        )
        self._add_panel_tab(
            "Registers",
            (self.coupler_section, self.voices_section),
        )
        self._add_panel_tab(
            "Crescendo",
            (self.crescendo_section,),
        )
        self._add_panel_tab(
            "Generals",
            (self.generals_section,),
        )
        self._add_panel_tab(
            "Combinations",
            (self.combinations_section,),
        )
        self.console_page = QWidget()
        self.tab_widget.addTab(self.console_page, "Console")

        self.setCentralWidget(central)
        self.statusBar().showMessage("Ready")
        self.setStyleSheet(
            """
            QGroupBox { font-weight: 600; margin-top: 8px; }
            QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 4px; }
            QPushButton, QToolButton { padding: 5px 9px; }
            QToolButton:checked, QCheckBox:checked { color: #155724; font-weight: 600; }
            QLabel[role="status"] { padding: 2px 6px; border-radius: 3px; }
            """
        )

    def _add_panel_tab(self, title: str, sections: tuple[QWidget, ...]) -> None:
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(8, 8, 8, 8)
        for section in sections:
            layout.addWidget(section)
        layout.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        self.tab_widget.addTab(scroll, title)

    def _build_menu(self) -> None:
        file_menu = self.menuBar().addMenu("&File")
        save_action = QAction("Save configuration", self)
        save_action.triggered.connect(self._save_configuration)
        export_action = QAction("Export configuration...", self)
        export_action.triggered.connect(self._export_configuration)
        import_action = QAction("Import configuration...", self)
        import_action.triggered.connect(self._import_configuration)
        folder_action = QAction("Open configuration folder", self)
        folder_action.triggered.connect(self._open_configuration_folder)
        quit_action = QAction("Quit", self)
        quit_action.triggered.connect(self.close)
        for action in (save_action, export_action, import_action, folder_action):
            file_menu.addAction(action)
        file_menu.addSeparator()
        file_menu.addAction(quit_action)

        midi_menu = self.menuBar().addMenu("&MIDI")
        rescan_action = QAction("Rescan MIDI devices", self)
        rescan_action.triggered.connect(self.midi_service.rescan)
        midi_menu.addAction(rescan_action)
        manage_devices_action = QAction("Manage MIDI Device Endpoints...", self)
        manage_devices_action.triggered.connect(self._manage_midi_devices)
        midi_menu.addAction(manage_devices_action)

    def _connect_services(self) -> None:
        self.rescan_button.clicked.connect(self.midi_service.rescan)
        self.through_button.toggled.connect(self.midi_service.set_midi_through)
        self.midi_service.scan_state_changed.connect(self._scan_state_changed)
        self.midi_service.devices_changed.connect(self._devices_changed)
        self.midi_service.status_changed.connect(self._application_status_changed)
        self.midi_service.error_occurred.connect(self._show_service_error)
        self.midi_service.virtual_midi_unavailable.connect(
            self._show_virtual_midi_unavailable
        )
        self.midi_service.message_received.connect(self._midi_message_received)
        self.midi_service.assignment_message_received.connect(
            self._assignment_message_received
        )
        self.midi_service.coupler_state_received.connect(
            self._coupler_state_received
        )
        self.midi_service.voice_state_received.connect(self._voice_state_received)
        self.midi_service.device_detected.connect(self._device_detected)
        self.midi_service.scan_result.connect(self._scan_result)

    def _make_section(self, title: str, add_callback=None):
        section = QGroupBox()
        layout = QVBoxLayout(section)
        header = QHBoxLayout()
        label = QLabel(title)
        label.setStyleSheet("font-size: 15px; font-weight: 600;")
        header.addWidget(label)
        header.addStretch(1)
        add_button = None
        if add_callback is not None:
            add_button = QPushButton(f"Add {title.rstrip('s')}")
            add_button.clicked.connect(add_callback)
            header.addWidget(add_button)
            self._add_buttons[title] = add_button
        layout.addLayout(header)
        body = QVBoxLayout()
        body.setContentsMargins(6, 2, 6, 6)
        layout.addLayout(body)
        return section, body

    def _render_all(self) -> None:
        self._clear_layout(self.keyboard_body)
        self._clear_layout(self.coupler_body)
        self._clear_layout(self.combinations_body)
        self._clear_layout(self.crescendo_body)
        self._clear_layout(self.generals_body)
        self._clear_layout(self.swell_body)
        self._clear_layout(self.general_swell_body)
        self._clear_layout(self.voices_body)
        self._controller_views.clear()
        self._voice_toggles.clear()
        self._crescendo_voice_toggles.clear()
        self._general_voice_toggles.clear()
        self._coupler_toggles.clear()
        self._crescendo_coupler_toggles.clear()
        self._general_coupler_toggles.clear()
        self._render_keyboards()
        self._render_couplers()
        self._render_controllers()
        self._render_generals()
        self._render_voices()
        self._render_instrument_profiles()
        self._update_connection_status()

    def _render_instrument_profiles(self) -> None:
        profiles = self.organ_service.list_profiles()
        self.profile_selector.blockSignals(True)
        self.profile_selector.clear()
        for profile in profiles:
            self.profile_selector.addItem(
                profile["name"], profile["profile_id"]
            )
        selected_index = self.profile_selector.findData(
            self.organ_service.active_profile_id
        )
        if selected_index >= 0:
            self.profile_selector.setCurrentIndex(selected_index)
        self.profile_selector.blockSignals(False)
        self.active_profile_label.setText(
            self.organ_service.active_profile_name or "None"
        )
        selected_profile = self.profile_selector.currentData() is not None
        self.load_profile_button.setEnabled(selected_profile)
        active = self.organ_service.active_profile_id is not None
        self.save_profile_button.setEnabled(active)
        self.rename_profile_button.setEnabled(selected_profile)
        self.delete_profile_button.setEnabled(selected_profile)
        self.profile_error_label.setText(
            "\n".join(self.organ_service.profile_storage_errors)
        )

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

    def _render_controllers(self) -> None:
        state = self.organ_service.state
        self._render_single_controller(
            "Combinations",
            state.combinations,
            self.combinations_body,
            with_slider=False,
        )
        self._render_combination_controls()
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
        )
        self.crescendo_matrix = matrix
        self.crescendo_body.addWidget(matrix)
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
        combinations_add = self._add_buttons.get("Combinations")
        if combinations_add is not None:
            combinations_add.setEnabled(state.combinations is None)
        crescendo_add = self._add_buttons.get("Crescendo")
        if crescendo_add is not None:
            crescendo_add.setEnabled(state.crescendo is None)

    def _render_generals(self) -> None:
        state = self.organ_service.state
        guidance = QLabel(
            "Activating a General temporarily overrides the instrument state; "
            "manual register and coupler controls remain unchanged."
        )
        guidance.setWordWrap(True)
        self.generals_body.addWidget(guidance)
        keyboards = {item.object_id: item for item in state.keyboards}
        unavailable_voice_ids = set()
        for voice_id in state.voices:
            assigned = [
                keyboard
                for keyboard in state.keyboards
                if voice_id in (keyboard.voice_ids or [])
            ]
            if not assigned or not any(
                self.midi_service.is_output_connected(item.device_id)
                for item in assigned
            ):
                unavailable_voice_ids.add(voice_id)
        couplers = self._crescendo_couplers()
        unavailable_coupler_keys = {
            coupler.key
            for coupler, _ in couplers
            if coupler.source_id not in keyboards
            or coupler.destination_id not in keyboards
            or not self.midi_service.is_output_connected(
                keyboards[coupler.source_id].device_id
            )
            or not self.midi_service.is_output_connected(
                keyboards[coupler.destination_id].device_id
            )
        }

        matrix = GeneralsMatrix(self.generals_section)
        matrix.trigger_requested.connect(self._trigger_general)
        matrix.assignment_requested.connect(self._open_midi_assignment)
        matrix.delete_requested.connect(self._delete_general)
        matrix.name_changed.connect(self._rename_general)
        matrix.route_state_changed.connect(self._set_general_route_state)
        matrix.render(
            self._crescendo_voice_sections(),
            self._crescendo_unassigned_voices(),
            couplers,
            state.generals,
            unavailable_voice_ids,
            unavailable_coupler_keys,
            self.organ_service.active_general_id,
        )
        self.generals_matrix = matrix
        self.generals_body.addWidget(matrix)

    def _add_general(self) -> None:
        name, accepted = QInputDialog.getText(
            self,
            "Add General",
            "General name:",
            text=f"General {len(self.organ_service.state.generals) + 1}",
        )
        if accepted and self._perform(
            lambda: self.organ_service.create_general(name)
        ):
            self._render_all()

    def _rename_general(self, general_id: str, name: str) -> None:
        self._perform(
            lambda: self.organ_service.rename_general(general_id, name)
        )
        self._render_all()

    def _set_general_route_state(
        self,
        general_id: str,
        route_kind: str,
        route_id: object,
        enabled: bool,
    ) -> None:
        if route_kind == "voice" and isinstance(route_id, int):
            operation = lambda: self.organ_service.set_general_voice_state(
                general_id, route_id, enabled
            )
        elif (
            route_kind == "coupler"
            and isinstance(route_id, tuple)
            and len(route_id) == 3
            and isinstance(route_id[0], str)
            and isinstance(route_id[1], str)
            and isinstance(route_id[2], int)
            and not isinstance(route_id[2], bool)
        ):
            key = (route_id[0], route_id[1], route_id[2])
            operation = lambda: self.organ_service.set_general_coupler_state(
                general_id, key, enabled
            )
        else:
            self._show_error("Invalid General register or coupler.")
            self._render_all()
            return
        if not self._perform(operation):
            self._render_all()

    def _trigger_general(self, general_id: str, enabled: bool) -> None:
        previous = self._crescendo_state_snapshot()
        if not self._perform(
            lambda: self.organ_service.set_general_active(general_id, enabled)
        ):
            self._render_all()
            return
        self._sync_crescendo_outputs(previous)
        self._render_all()

    def _delete_general(self, general_id: str) -> None:
        general = next(
            (
                item
                for item in self.organ_service.state.generals
                if item.general_id == general_id
            ),
            None,
        )
        if general is None or not confirm_delete(
            self, general.name, "General"
        ):
            return
        previous = self.organ_service.effective_state_snapshot()
        if self._perform(
            lambda: self.organ_service.delete_general(general_id)
        ):
            self._perform(
                lambda: self.midi_service.sync_effective_state(previous)
            )
            self._render_all()

    def _render_crescendo_config_controls(self) -> None:
        group = QGroupBox("Crescendo configurations")
        layout = QHBoxLayout(group)
        selector = QComboBox()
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
            sections.append((keyboard.name, voices))
        return sections

    def _crescendo_unassigned_voices(self) -> list[Voice]:
        assigned = {
            voice_id
            for keyboard in self.organ_service.state.keyboards
            for voice_id in keyboard.voice_ids or []
        }
        return [
            voice
            for voice_id, voice in self.organ_service.state.voices.items()
            if voice_id not in assigned
        ]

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
                ),
            )
            for coupler in self.organ_service.state.couplers
            if coupler.source_id in keyboards
            and coupler.destination_id in keyboards
        ]

    def _add_crescendo_stage(self) -> None:
        if self._perform(self.organ_service.add_crescendo_stage):
            self._render_all()

    def _create_crescendo_config(self) -> None:
        name, accepted = QInputDialog.getText(
            self, "New Crescendo configuration", "Configuration name:"
        )
        if accepted and self._perform(
            lambda: self.organ_service.create_crescendo_config(name)
        ):
            self._render_all()

    def _save_crescendo_config(self) -> None:
        if self._perform(self.organ_service.save_crescendo_config):
            self._application_status_changed("Crescendo configuration saved")

    def _load_crescendo_config(self, config_id: str | None) -> None:
        if not config_id:
            return
        before = self._crescendo_state_snapshot()
        if self._perform(
            lambda: self.organ_service.load_crescendo_config(config_id)
        ):
            self._sync_crescendo_outputs(before)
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
        name, accepted = QInputDialog.getText(
            self,
            "Rename Crescendo configuration",
            "Configuration name:",
            text=config["name"],
        )
        if accepted and self._perform(
            lambda: self.organ_service.rename_crescendo_config(config_id, name)
        ):
            self._render_all()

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
        before = self._crescendo_state_snapshot()
        if self._perform(
            lambda: self.organ_service.delete_crescendo_config(config_id)
        ):
            self._sync_crescendo_outputs(before)
            self._render_all()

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
            self._render_all()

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
            self._render_all()
            return
        if self._perform(
            lambda: self.organ_service.set_crescendo_route(
                stage_id, route_kind, route_id, action_state
            )
        ):
            return
        self._render_all()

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
        remove = QPushButton("Remove")
        remove.clicked.connect(
            lambda checked=False, item=controller, item_kind=kind:
                self._remove_controller(item_kind, item)
        )
        if scan is not None:
            heading.addWidget(scan)
        heading.addWidget(rename)
        heading.addWidget(remove)
        layout.addLayout(heading)

        form = QFormLayout()
        device_combo = DeviceComboBox()
        device_combo.set_devices(
            self.midi_service.device_infos,
            self.midi_service.device_status,
            controller.device_id,
        )
        device_combo.currentIndexChanged.connect(
            lambda _index, item=controller, item_kind=kind, combo=device_combo:
                self._update_controller(
                    item_kind, item, device_id=combo.selected_device_id
                )
        )
        form.addRow("MIDI device", device_combo)
        if kind != "Combinations":
            cc_input = QSpinBox()
            cc_input.setRange(0, 127)
            cc_input.setValue(controller.cc)
            cc_input.valueChanged.connect(
                lambda cc, item=controller, item_kind=kind:
                    self._update_controller(item_kind, item, cc=cc)
            )
            form.addRow("MIDI CC", cc_input)
            active = QCheckBox("Active")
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
            form.addRow("Output", active)
            inverted = QCheckBox("Invert MIDI value")
            inverted.setChecked(controller.inverted)
            inverted.toggled.connect(
                lambda enabled, item=controller, item_kind=kind:
                    self._update_controller(item_kind, item, inverted=enabled)
            )
            form.addRow("Value", inverted)
        layout.addLayout(form)

        if with_slider:
            value_row = QHBoxLayout()
            value_label = QLabel(f"Value: {controller.value}")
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
            layout.addWidget(slider)
            self._controller_views[controller.object_id] = (slider, value_label)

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

    def _render_voices(self) -> None:
        if not self.organ_service.state.keyboards:
            self.voices_body.addWidget(QLabel("Add a keyboard to configure voices."))
            return
        voice_limit_reached = len(self.organ_service.state.voices) >= 256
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
            if not voices:
                layout.addWidget(QLabel("No voices assigned to this section."))
            for voice in voices:
                layout.addWidget(self._voice_row(keyboard, voice))
            self.voices_body.addWidget(group)

    def _voice_row(self, keyboard: OrganKeyboard, voice: Voice) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        user_toggle = QCheckBox(voice.name)
        user_toggle.setChecked(voice.enabled)
        self._make_midi_assignable(
            user_toggle,
            midi_control_id("voice", voice.voice_id),
            voice.name,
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
        layout.addWidget(crescendo_toggle)
        layout.addWidget(general_toggle)
        layout.addWidget(edit)
        layout.addWidget(remove)
        return row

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

    def _scan_controller(self, controller: ControllerObject) -> None:
        if self.midi_service.scanning:
            return
        self._pending_scan_target = ("controller", controller)
        if not self.midi_service.scan_for_cc():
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
        self._render_all()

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
        self._render_all()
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
        self._render_all()
        self.midi_service.ensure_assigned_devices()

    def _rename_keyboard(self, keyboard: OrganKeyboard) -> None:
        name, accepted = QInputDialog.getText(
            self, "Rename Keyboard", "Keyboard name:", text=keyboard.name
        )
        if accepted:
            if self._perform(
                lambda: self.organ_service.rename_keyboard(keyboard.object_id, name)
            ):
                self._render_all()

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
                base_label = f"{voice.name} — {', '.join(sections) or 'unassigned'}"
                label = base_label
                duplicate = 1
                while label in voice_by_label:
                    duplicate += 1
                    label = f"{base_label} ({duplicate})"
                labels.append(label)
                voice_by_label[label] = voice
            selected, accepted = QInputDialog.getItem(
                self, "Assign Existing Voice", "Voice:", labels, 0, False
            )
            if accepted and selected in voice_by_label and self._perform(
                lambda: self.organ_service.assign_voice(
                    keyboard.object_id, voice_by_label[selected].voice_id
                )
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

    def _rename_controller(
        self, kind: str, controller: ControllerObject
    ) -> None:
        name, accepted = QInputDialog.getText(
            self, f"Rename {kind}", "Object name:", text=controller.name
        )
        if accepted and self._perform(
            lambda: self.organ_service.update_controller(
                kind, controller.object_id, name=name
            )
        ):
            self._render_all()

    def _remove_controller(self, kind: str, controller: ControllerObject) -> None:
        if not confirm_delete(self, controller.name, kind):
            return
        if self._perform(
            lambda: self.organ_service.remove_controller(kind, controller.object_id)
        ):
            self._render_all()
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
    ) -> None:
        if device_id == "":
            return
        if not self._perform(
            lambda: self.organ_service.update_controller(
                kind,
                controller.object_id,
                device_id=device_id,
                cc=cc,
                active=active,
                inverted=inverted,
            )
        ):
            self._render_all()
            return
        if device_id is not None:
            self.midi_service.ensure_assigned_devices()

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
            label.setText(f"Value: {item.value}")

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

    def _enable_voices(self, keyboard: OrganKeyboard) -> None:
        if self._perform(
            lambda: self.organ_service.enable_voices(keyboard.object_id)
        ):
            self._render_all()

    def _add_voice(self, keyboard: OrganKeyboard) -> None:
        dialog = VoiceDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            name = dialog.get_values()
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid voice", str(exc))
            return
        if self._perform(
            lambda: self.organ_service.add_voice(keyboard.object_id, name)
        ):
            self._render_all()

    def _edit_voice(self, voice: Voice) -> None:
        dialog = VoiceDialog(voice, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            name = dialog.get_values()
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid voice", str(exc))
            return
        if self._perform(
            lambda: self.organ_service.update_voice(
                voice.voice_id,
                name=name,
            )
        ):
            self._render_all()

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
            self._perform(
                lambda: self.midi_service.sync_effective_state(previous)
            )
            if previous[0].get(voice.voice_id, False) != voice.is_enabled:
                if getattr(self, "_active_combination", None) is not None:
                    self._mark_combination_modified()
            self._sync_voice_toggles(voice.voice_id)

    def _remove_voice(self, keyboard: OrganKeyboard, voice: Voice) -> None:
        if not confirm_delete(self, voice.name, "voice"):
            return
        other_references = sum(
            voice.voice_id in (item.voice_ids or [])
            for item in self.organ_service.state.keyboards
            if item.object_id != keyboard.object_id
        )
        if voice.is_enabled and not other_references:
            self.midi_service.send_voice_state(voice.voice_id, False)
        if self._perform(
            lambda: self.organ_service.remove_voice(
                keyboard.object_id, voice.voice_id
            )
        ):
            self._render_all()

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
                self.midi_service.send_voice_state(voice.voice_id, False)
        if self._perform(
            lambda: self.organ_service.remove_voices(keyboard.object_id)
        ):
            self._render_all()

    def _sync_voice_toggles(self, voice_id: int) -> None:
        voice = self.organ_service.state.voices.get(voice_id)
        if voice is None:
            return
        for toggle in self._voice_toggles.get(voice_id, []):
            toggle.blockSignals(True)
            toggle.setChecked(voice.enabled)
            toggle.blockSignals(False)
        for toggle in self._crescendo_voice_toggles.get(voice_id, []):
            toggle.blockSignals(True)
            toggle.setChecked(voice.crescendo_enabled)
            toggle.blockSignals(False)
        for toggle in self._general_voice_toggles.get(voice_id, []):
            toggle.blockSignals(True)
            toggle.setChecked(voice.general_enabled is True)
            toggle.blockSignals(False)

    def _voice_state_received(self, voice_id: int, enabled: bool) -> None:
        voice = self.organ_service.state.voices.get(voice_id)
        if voice is None or voice.enabled == enabled:
            return
        was_enabled = voice.is_enabled
        if self._perform(
            lambda: self.organ_service.set_voice_enabled(voice_id, enabled)
        ):
            self._sync_voice_toggles(voice_id)
            if was_enabled != voice.is_enabled:
                if getattr(self, "_active_combination", None) is not None:
                    self._mark_combination_modified()

    def _midi_message_received(self, device_id: str, message: list[int]) -> None:
        crescendo = self.organ_service.state.crescendo
        is_crescendo_message = (
            crescendo is not None
            and len(message) >= 3
            and message[0] & 0xF0 == 0xB0
            and device_id == crescendo.device_id
            and message[1] == crescendo.cc
        )
        crescendo_before = (
            self._crescendo_state_snapshot() if is_crescendo_message else None
        )
        changed = self.organ_service.update_from_midi(device_id, message)
        if changed:
            self._sync_controller_values(changed)
            if crescendo_before is not None:
                self._sync_crescendo_outputs(crescendo_before)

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

    def _poll_midi(self) -> None:
        self.midi_service.poll_messages()
        self._sync_control_outputs()

    def _control_states(self) -> dict[str, bool]:
        states = self.organ_service.midi_control_states()
        states[COMBINATION_SET_CONTROL_ID] = self._combination_set_mode
        return states

    def _sync_control_outputs(
        self,
        exclude_device_id: str | None = None,
        exclude_control_ids: list[str] | None = None,
    ) -> None:
        self.midi_service.sync_control_outputs(
            self._control_states(), exclude_device_id, exclude_control_ids
        )

    def _assignment_message_received(
        self,
        device_id: str,
        message: list[int],
        enabled: bool,
        control_ids: list[str],
    ) -> None:
        before = self._crescendo_state_snapshot()
        handled = False
        changed = False
        for control_id in control_ids:
            if self._apply_combination_control(control_id, enabled):
                handled = True
                if enabled and control_id != COMBINATION_SET_CONTROL_ID:
                    self.midi_service.pulse_control_output(
                        control_id, exclude_device_id=device_id
                    )
                continue
            result: list[bool] = []
            if self._perform(
                lambda identifier=control_id:
                    result.append(
                        self.organ_service.set_midi_control_state(
                            identifier, enabled
                        )
                    )
            ) and result:
                handled = True
                changed = result[0] or changed
        if changed:
            self._sync_crescendo_outputs(before)
            self._render_all()
        self._sync_control_outputs(device_id, control_ids)
        if handled:
            self.midi_service.mirror_input_message(device_id, message)

    def _make_midi_assignable(
        self, widget: QWidget, control_id: str, control_name: str
    ) -> None:
        widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        widget.customContextMenuRequested.connect(
            lambda _position, identifier=control_id, name=control_name:
                self._open_midi_assignment(identifier, name)
        )

    def _open_midi_assignment(
        self, control_id: str, control_name: str
    ) -> None:
        dialog = MidiAssignmentDialog(
            control_id,
            control_name,
            self.organ_service.state.midi_assignments.get(control_id),
            self.midi_service,
            self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if self._perform(
            lambda: self.organ_service.set_midi_assignment(
                control_id, dialog.assignment()
            )
        ):
            self.midi_service.ensure_assigned_devices()

    def _crescendo_state_snapshot(
        self,
    ) -> tuple[
        dict[int, bool],
        dict[int, bool],
        dict[tuple[str, str, int], bool],
    ]:
        state = self.organ_service.state
        return (
            {
                voice_id: voice.is_enabled
                for voice_id, voice in state.voices.items()
            },
            {
                voice_id: voice.crescendo_enabled
                for voice_id, voice in state.voices.items()
            },
            {coupler.key: coupler.is_enabled for coupler in state.couplers},
        )

    def _sync_crescendo_outputs(
        self,
        before: tuple[
            dict[int, bool],
            dict[int, bool],
            dict[tuple[str, str, int], bool],
        ],
    ) -> None:
        previous_voices, previous_crescendo_voices, previous_couplers = before
        state = self.organ_service.state
        for voice_id, voice in state.voices.items():
            if previous_voices.get(voice_id) != voice.is_enabled:
                self.midi_service.send_voice_state(voice_id, voice.is_enabled)
                if getattr(self, "_active_combination", None) is not None:
                    self._mark_combination_modified()
            if (
                previous_crescendo_voices.get(voice_id)
                != voice.crescendo_enabled
                or previous_voices.get(voice_id) != voice.is_enabled
            ):
                self._sync_voice_toggles(voice_id)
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

    def _devices_changed(self) -> None:
        self._render_all()
        self._update_connection_status()

    def _manage_midi_devices(self) -> None:
        MidiDevicesDialog(self.midi_service, self).exec()

    def _endpoint_status_text(self, device_id: str) -> str:
        input_status, output_status = self.midi_service.endpoint_status(device_id)
        return f"Input: {input_status} | Output: {output_status}"

    def _update_connection_status(self) -> None:
        available = sum(
            self.midi_service.is_available(item.device_id)
            for item in self.midi_service.device_infos
        )
        connected = sum(
            self.midi_service.is_connected(item.device_id)
            for item in self.midi_service.device_infos
        )
        self.connection_status.setText(
            f"{connected} connected; {available} available"
        )

    def _scan_state_changed(self, active: bool, kind: str) -> None:
        self.rescan_button.setEnabled(not active)
        self.scan_status.setText(kind.capitalize() if active else "Idle")
        if not active:
            self._pending_scan_target = None

    def _application_status_changed(self, status: str) -> None:
        self.application_status.setText(status)
        self.statusBar().showMessage(status, 5000)

    def _show_service_error(self, message: str) -> None:
        self.application_status.setText(message)
        self.statusBar().showMessage(message, 10000)

    def _show_virtual_midi_unavailable(self, detail: str) -> None:
        QMessageBox.warning(
            self,
            "ORGANizer Virtual MIDI port unavailable",
            "The ORGANizer Virtual MIDI port is missing or unavailable.\n\n"
            "Create a loopMIDI port named 'ORGANizer' and restart ORGANizer "
            "to enable virtual MIDI communication.\n\n"
            f"Details: {detail}",
        )

    def _show_error(self, message: str) -> None:
        QMessageBox.warning(self, "ORGANizer", message)

    def _perform(self, action) -> bool:
        try:
            action()
        except (
            MidiException,
            ValueError,
            OSError,
            StopIteration,
            RuntimeError,
        ) as exc:
            self._show_error(str(exc))
            return False
        return True

    def _save_configuration(self) -> None:
        if self._perform(self.organ_service.save):
            self._application_status_changed("Configuration saved")

    def _create_profile(self) -> None:
        name, accepted = QInputDialog.getText(
            self, "Save as new profile", "Instrument profile name:"
        )
        if accepted and self._perform(
            lambda: self.organ_service.create_profile(name)
        ):
            self._render_all()
            self._application_status_changed(
                f"Profile '{name.strip()}' created"
            )

    def _create_empty_profile(self) -> None:
        state = self.organ_service.state
        has_current_configuration = bool(
            self.organ_service.active_profile_id is not None
            or state.keyboards
            or state.voices
            or state.combinations
            or state.crescendo
            or state.swells
            or state.general_swells
            or state.couplers
            or state.crescendo_stages
            or state.combination_presets
            or state.generals
        )
        if has_current_configuration:
            answer = QMessageBox.question(
                self,
                "Create empty profile",
                "This creates and loads a blank instrument profile, replacing "
                "the current instrument configuration. Save the current setup "
                "as a profile first if you want to keep it. Continue?",
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

        name, accepted = QInputDialog.getText(
            self, "Create empty profile", "Instrument profile name:"
        )
        if not accepted:
            return

        old_voice_states = {
            voice_id: voice.is_enabled
            for voice_id, voice in self.organ_service.state.voices.items()
        }
        if not self._perform(
            lambda: self.organ_service.create_empty_profile(name)
        ):
            self._render_instrument_profiles()
            return
        for voice_id, was_enabled in old_voice_states.items():
            if was_enabled:
                self.midi_service.send_voice_state(voice_id, False)
        self._active_combination = None
        self._combination_set_mode = False
        self.midi_service.reload_profile_devices()
        self._render_all()
        self._application_status_changed(
            f"Empty profile '{name.strip()}' created"
        )

    def _save_profile(self) -> None:
        if self._perform(self.organ_service.save_profile):
            self._application_status_changed(
                f"Profile '{self.organ_service.active_profile_name}' saved"
            )
            self._render_instrument_profiles()

    def _load_selected_profile(self) -> None:
        profile_id = self.profile_selector.currentData()
        if not profile_id or profile_id == self.organ_service.active_profile_id:
            return
        state = self.organ_service.state
        has_current_configuration = bool(
            state.keyboards
            or state.voices
            or state.combinations
            or state.crescendo
            or state.swells
            or state.general_swells
            or state.couplers
            or state.crescendo_stages
            or state.combination_presets
            or state.generals
        )
        if (
            self.organ_service.active_profile_id is not None
            or has_current_configuration
        ):
            answer = QMessageBox.question(
                self,
                "Load instrument profile",
                "Loading this profile replaces the current instrument "
                "configuration. Save the current configuration as a profile "
                "first if you want to keep it. Continue?",
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        previous = self._crescendo_state_snapshot()
        old_voice_states = {
            voice_id: voice.is_enabled
            for voice_id, voice in self.organ_service.state.voices.items()
        }
        if not self._perform(
            lambda: self.organ_service.load_profile(profile_id)
        ):
            self._render_instrument_profiles()
            return
        for voice_id, was_enabled in old_voice_states.items():
            if was_enabled and voice_id not in self.organ_service.state.voices:
                self.midi_service.send_voice_state(voice_id, False)
        self._sync_crescendo_outputs(previous)
        self._active_combination = None
        self._combination_set_mode = False
        self.midi_service.reload_profile_devices()
        self._render_all()
        self._application_status_changed(
            f"Loaded profile '{self.organ_service.active_profile_name}'"
        )

    def _rename_profile(self) -> None:
        profile_id = self.profile_selector.currentData()
        if not profile_id:
            return
        name, accepted = QInputDialog.getText(
            self,
            "Rename instrument profile",
            "Profile name:",
            text=self.profile_selector.currentText(),
        )
        if accepted and self._perform(
            lambda: self.organ_service.rename_profile(profile_id, name)
        ):
            self._render_all()

    def _delete_profile(self) -> None:
        profile_id = self.profile_selector.currentData()
        if not profile_id:
            return
        name = self.profile_selector.currentText()
        answer = QMessageBox.question(
            self,
            "Delete instrument profile",
            f'Delete profile "{name}" and all of its combinations, Crescendo, '
            "and General configurations? This cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Yes and self._perform(
            lambda: self.organ_service.delete_profile(profile_id)
        ):
            self._render_all()

    def _export_configuration(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export configuration",
            "organizer.json",
            "JSON files (*.json)",
        )
        if path and self._perform(
            lambda: self.organ_service.export_configuration(path)
        ):
            self._application_status_changed("Configuration exported")

    def _import_configuration(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Import configuration",
            "",
            "JSON files (*.json)",
        )
        if not path:
            return
        if self._perform(lambda: self.midi_service.import_configuration(path)):
            self._render_all()

    def _open_configuration_folder(self) -> None:
        path = self.organ_service.config_path
        if path is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    def closeEvent(self, event) -> None:
        self._message_timer.stop()
        self.midi_service.shutdown()
        super().closeEvent(event)

    @staticmethod
    def _clear_layout(layout: QVBoxLayout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()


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
