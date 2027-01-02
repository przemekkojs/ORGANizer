import json
from pathlib import Path
from collections.abc import Callable
from typing import TYPE_CHECKING

import edition
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QApplication,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QSlider,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from midi.exceptions import MidiException
from organizer.ui.dialogs.busy_dialog import busy
from organizer.ui.dialogs.preferences_dialog import PreferencesDialog
from organizer.ui.theming.manager import current_theme_manager
from organizer.ui.theming.settings import UiSettings
from organizer.ui.window_chrome import WindowChrome
from organizer.ui.widgets.centered_status_bar import CenteredStatusBar
from organizer.ui.dialogs.messages import show_warning
from organizer.models import (
    COMBINATION_SET_CONTROL_ID,
    midi_control_id,
)
from organizer.services.midi_service import MidiService
from organizer.services.organ_service import OrganService
from organizer.services.host_default import uses_external_host
from organizer.services.sound_service import SoundService
from organizer.services.combination_controller import CombinationController
from organizer.ui.widgets.console_toggle import GroupSwitchTile
from organizer.ui.about_page import AboutPage
from organizer.ui.render_scope import PANEL_TAB_KEYS, DirtyTracker, Panel
from organizer.ui.dialogs.midi_assignment_dialog import MidiAssignmentDialog
from organizer.ui.dialogs.tremolo_params_dialog import TremoloParamsDialog
from organizer.ui.panels.virtual_keyboards_panel import VirtualKeyboardsPanel
from organizer.ui.panels.voices_panel import VoicesPanel
from organizer.ui.panels.console_panel import ConsolePanel
from organizer.ui.panels.second_console import SecondConsole
from organizer.ui.panels.generals_panel import GeneralsPanel
from organizer.ui.panels.facade_panel import FacadePanel
from organizer.ui.panels.keyboards_panel import KeyboardsPanel
from organizer.ui.panels.controllers_panel import ControllersPanel
from organizer.ui.panels.crescendo_panel import CrescendoPanel
from organizer.ui.panels.combinations_panel import CombinationsPanel
from organizer.ui.panels.profiles_panel import ProfilesPanel
from organizer.ui.panels.record_controls import RecordControls
from organizer.ui.panels.engine_panel import EnginePanel
from organizer.ui.widgets.safe_inputs import SafeComboBox

if TYPE_CHECKING:
    from organizer.ui.dialogs.synth_params_dialog import SynthParamsDialog


if edition.library():
    from organizer.ui.panels.import_flow import ImportFlow
else:
    class ImportFlow:  # no sample sets to import in this edition
        def _shutdown_import(self) -> None:
            pass


if edition.HARMONIZER:
    from organizer.ui.panels.harmonizer_panel import HarmonizerPanel
else:
    class HarmonizerPanel:  # no harmonizer in this edition
        def _sync_harmonizer(self) -> None:
            pass

        def _console_build_harmonizer(self) -> None:
            return None


def _list_output_devices() -> list[str]:
    from organizer.ui.sound_part import list_output_devices

    return list_output_devices()


def _switch_kind(control_id: str) -> str:
    """The kind of a ``canceler`` control: reed, anches, couplers, ..."""
    return json.loads(control_id.partition(":")[2])[0]


class MainWindow(
    ImportFlow,
    HarmonizerPanel,
    EnginePanel,
    ProfilesPanel,
    CombinationsPanel,
    CrescendoPanel,
    ControllersPanel,
    FacadePanel,
    KeyboardsPanel,
    GeneralsPanel,
    VoicesPanel,
    ConsolePanel,
    SecondConsole,
    RecordControls,
    VirtualKeyboardsPanel,
    QMainWindow,
):
    def __init__(
        self,
        organ_service: OrganService | None = None,
        midi_service: MidiService | None = None,
        parent=None,
        ui_settings: UiSettings | None = None,
        sound_service: SoundService | None = None,
        device_lister: Callable[[], list[str]] | None = None,
    ) -> None:
        super().__init__(parent)
        self._ui_settings = ui_settings
        self.render_stats: dict[str, int] = {}
        self.organ_service = organ_service or OrganService()
        self.midi_service = midi_service or MidiService(self.organ_service)
        self.sound_service = sound_service or SoundService(
            self.organ_service, self.midi_service, parent=self,
            sampler_preferences=self._sampler_preferences,
        )
        # With the built-in engine playing, registers work without Hauptwerk.
        self.midi_service.set_local_sound(self.sound_service.plays_locally)
        if ui_settings is not None and not uses_external_host(ui_settings):
            self.midi_service.set_host_enabled(False)  # before MIDI starts
        # Audio output device names for the Engine tab (lazy, injectable).
        self._device_lister = device_lister or _list_output_devices
        self.setWindowTitle("ORGANizer")
        self.resize(1180, 820)
        self.setMinimumSize(780, 560)
        self.setWindowIcon(QIcon(str(Path(__file__).resolve().parent / "favicon.ico")))
        self._controller_views: dict[str, tuple[QSlider, QLabel]] = {}
        self._voice_toggles: dict[int, list[QCheckBox]] = {}
        self._width_controls: dict[int, list[tuple[QSlider, QLabel]]] = {}
        self._synth_dialogs: dict[int, SynthParamsDialog] = {}
        self._tremolo_dialogs: dict[str, TremoloParamsDialog] = {}
        self._canceler_toggles: dict[
            tuple[str, str], list[GroupSwitchTile]
        ] = {}
        self._tremolo_toggles: dict[str, list[QCheckBox]] = {}
        self._aux_toggles: dict[str, list[QCheckBox]] = {}
        self._coupler_toggles: dict[
            tuple[str, str, int], list[QCheckBox]
        ] = {}
        self._add_buttons: dict[str, QPushButton] = {}
        self._pending_scan_target: tuple[str, object] | None = None
        self._combination_controller = CombinationController(
            self.organ_service,
            self._sync_combination_toggles,
            lambda action: self._perform(action),
        )
        self._combination_controller.add_listener(
            self._combination_changed
        )
        self._combination_set_mode = False
        # Concert mode: runtime only, never persisted.
        self._concert_mode = False
        self._concert_was_maximized = False
        self._concert_geometry = None
        # True while a full render waits for the Console to be left.
        self._widgets_stale = False
        self._dirty = DirtyTracker()
        self._combination_actions: dict[str, Callable[[], None]] = {}
        self._combination_widgets: dict[str, QWidget] = {}
        self._build_ui()
        self._build_menu()
        self._escape_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._escape_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._escape_shortcut.activated.connect(self._escape_pressed)
        self._connect_services()
        self._render_all()
        self._message_timer = QTimer(self)
        self._message_timer.setInterval(30)
        self._message_timer.timeout.connect(self._poll_midi)
        self._message_timer.start()
        QTimer.singleShot(0, self.midi_service.start)
        QTimer.singleShot(0, self.sound_service.start)

    def _build_ui(self) -> None:
        central = QWidget()
        outer_layout = QVBoxLayout(central)
        self.setStatusBar(CenteredStatusBar(self))
        self._connection_text = "No scan yet"
        self._scan_text = "Idle"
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
            "Crescendo"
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
        self.profile_selector = SafeComboBox()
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
        self.profile_locked_label = QLabel("Locked instrument")
        self.profile_locked_label.setObjectName("profile-locked")
        self.profile_locked_label.hide()
        instrument_layout.addWidget(self.profile_locked_label)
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
        sample_actions = QHBoxLayout()
        self.create_from_samples_button = QPushButton("Create from samples")
        self.create_from_samples_button.setObjectName("create-from-samples")
        self.import_library_button = QPushButton("Import library")
        self.import_library_button.setObjectName("import-library")
        self.create_from_samples_button.setToolTip(
            "Import a sample set and create a Sampler profile from it."
        )
        self.import_library_button.setToolTip(
            "Import a sample set into the voice library only."
        )
        self.create_from_samples_button.clicked.connect(
            lambda: self._start_import("create")
        )
        self.import_library_button.clicked.connect(
            lambda: self._start_import("library")
        )
        for button in (self.create_from_samples_button, self.import_library_button):
            sample_actions.addWidget(button)
        self.create_from_samples_button.setVisible(edition.SAMPLER)
        self.import_library_button.setVisible(edition.library())
        self.create_from_template_button = QPushButton("Create from template")
        self.create_from_template_button.setObjectName("profile-from-template")
        self.create_from_template_button.setToolTip(
            "A ready synthesizer instrument as a new profile.")
        self.create_from_template_button.clicked.connect(
            lambda _checked=False: self._create_from_template())
        sample_actions.addWidget(self.create_from_template_button)
        sample_actions.addStretch(1)
        instrument_layout.addLayout(sample_actions)
        self.profile_error_label = QLabel()
        self.profile_error_label.setWordWrap(True)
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
            "Registers",
            (self.coupler_section, self.voices_section),
        )
        self._add_panel_tab(
            "Swells",
            (self.swell_section, self.general_swell_section),
        )
        self._add_panel_tab(
            "Crescendo",
            (self.crescendo_section,),
            fill=True,  # the matrix scrolls itself, with pinned headers
        )
        self._add_panel_tab(
            "Generals",
            (self.generals_section,),
        )
        self._add_panel_tab(
            "Combinations",
            (self.combinations_section,),
        )
        self.engine_section = None  # a controller-only edition has none
        if edition.sound():
            self._build_engine_section()
            self._add_panel_tab("Engine", (self.engine_section,))
        if edition.HARMONIZER:
            self._build_harmonizer_section()
            self._add_panel_tab("Harmonizer", (self.harmonizer_section,))
        self.console_page = QWidget()
        self.tab_widget.addTab(self.console_page, "Console")
        self.tab_widget.addTab(AboutPage(), "About")
        self._playing_aids_prepare()
        self._console_prepare()
        self.tab_widget.currentChanged.connect(self._on_tab_changed)

        self.setCentralWidget(central)
        self._refresh_idle_text()
        self.statusBar().showMessage("Ready", 5000)

    def _add_panel_tab(
        self, title: str, sections: tuple[QWidget, ...], *, fill: bool = False
    ) -> None:
        """``fill``: the section takes all the height (a widget inside scrolls
        itself); the page scrolls only when the window is too small for the
        section's minimum height."""
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(8, 8, 8, 8)
        for section in sections:
            layout.addWidget(section, 1 if fill else 0)
        if not fill:
            layout.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        self.tab_widget.addTab(scroll, title)

    def _build_menu(self) -> None:
        # The window buttons and meters sit in the menu bar: keep it in the
        # window (macOS would move it to the system's bar and hide them).
        self.menuBar().setNativeMenuBar(False)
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
        wizard_action = QAction("Setup wizard...", self)
        wizard_action.triggered.connect(lambda _checked=False: self._run_setup_wizard())
        midi_menu.addAction(wizard_action)
        manage_devices_action = QAction("Manage MIDI Device Endpoints...", self)
        manage_devices_action.triggered.connect(self._manage_midi_devices)
        midi_menu.addAction(manage_devices_action)

        settings_menu = self.menuBar().addMenu("&Settings")
        preferences_action = QAction("Preferences...", self)
        preferences_action.triggered.connect(self._open_preferences)
        settings_menu.addAction(preferences_action)
        if edition.sound():  # samples and reverbs
            library_action = QAction("Sample library...", self)
            library_action.triggered.connect(self._open_library)
            settings_menu.addAction(library_action)
        view_menu = self.menuBar().addMenu("&View")
        self.second_console_action = QAction("Second console window", self)
        self.second_console_action.setCheckable(True)
        self.second_console_action.toggled.connect(self._set_second_console)
        view_menu.addAction(self.second_console_action)
        self._chrome = WindowChrome(
            self, self.sound_service,
            on_panic_registers=self._panic_registers,
            on_panic_keyboards=self._panic_keyboards,
            on_rescan=lambda: self.midi_service.rescan(),
        )
        self.rescan_button = self._chrome.rescan_button

    @property
    def concert_mode(self) -> bool:
        return self._concert_mode

    def _escape_pressed(self) -> None:
        """Esc leaves concert mode, unless a popup or a dialog owns the key."""
        if not self._concert_mode:
            return
        if (QApplication.activePopupWidget() is not None
                or QApplication.activeModalWidget() is not None):
            return
        self._set_concert_mode(False)

    def _set_concert_mode(self, enabled: bool) -> None:
        """Full screen with only the Console, Panic, Rescan and the meters."""
        enabled = bool(enabled)
        if enabled == self._concert_mode:
            self._sync_concert_button()
            return
        self._concert_mode = enabled
        bar = self.menuBar()
        if enabled:
            self._concert_was_maximized = self.isMaximized()
            self._concert_geometry = self.normalGeometry()
            self.tab_widget.setCurrentIndex(
                self.tab_widget.indexOf(self.console_page))
        for action in bar.actions():
            action.setVisible(not enabled)
        self.tab_widget.tabBar().setVisible(not enabled)
        self.statusBar().setVisible(not enabled)
        self._chrome.set_concert(enabled)
        self._console_view.set_concert(enabled)
        if self.second_console is not None:
            self.second_console.view.set_concert(enabled)
        if enabled:
            self.showFullScreen()
        else:
            if self._concert_was_maximized:
                self.showMaximized()
            else:
                self.showNormal()
                if self._concert_geometry is not None:
                    self.setGeometry(self._concert_geometry)
        self._sync_concert_button()

    def _sync_concert_button(self) -> None:
        button = getattr(self, "console_concert_button", None)
        if button is not None and button.isChecked() != self._concert_mode:
            blocked = button.blockSignals(True)
            button.setChecked(self._concert_mode)
            button.blockSignals(blocked)

    def _panic_registers(self) -> None:
        """Panic: Off on the wire at once, every register OFF in the model."""
        self.midi_service.panic_registers()
        self.midi_service.sync_couplers()  # the General Coupler went off
        self._reset_playing_aids()
        self._refresh(Panel.VOICES, Panel.KEYBOARDS, Panel.GENERALS,
                      Panel.CRESCENDO, Panel.CONTROLLERS)

    def _panic_keyboards(self) -> None:
        """Panic: Note Off on every keyboard channel and note."""
        self.midi_service.panic_keyboards()
        self._reset_playing_aids()

    def _ui_settings_or_default(self) -> UiSettings:
        if self._ui_settings is None:
            self._ui_settings = UiSettings()
        return self._ui_settings

    def _library_root(self) -> Path:
        return self._ui_settings_or_default().library_directory

    def _sampler_preferences(self):
        """(library folder, RAM limit percent) for the sound service."""
        if self._ui_settings is None:
            self._ui_settings = UiSettings()
        return self._ui_settings.library_directory, self._ui_settings.memory_limit_percent

    def _open_library(self) -> None:
        from organizer.ui.dialogs.library_dialog import LibraryDialog

        LibraryDialog(
            self._library_root(), self.organ_service.profile_store.directory, self,
            on_voices_changed=self._library_voices_changed,
            on_reverbs_changed=self._library_reverbs_changed,
        ).exec()

    def _library_reverbs_changed(self) -> None:
        """A reverb was added or removed: the Engine tab's list is rebuilt."""
        self._refresh(Panel.ENGINE)

    def _library_voices_changed(self, voice_ids: set[str]) -> None:
        """Generated pipes changed: reload the samples when the active profile uses them."""
        state = self.organ_service.state
        used = {voice.sample.library_voice_id
                for voice in (*state.voices.values(), *state.fixed_voices.values())
                if getattr(voice, "sample", None) is not None}
        if used & voice_ids:
            self.sound_service.reload_samples()

    def _open_preferences(self) -> None:
        if self._ui_settings is None:
            self._ui_settings = UiSettings()
        before = self._ui_settings.register_button_size
        PreferencesDialog(current_theme_manager(), self._ui_settings, self).exec()
        self.sound_service.sync_sampler_config()  # library folder / RAM limit
        self.midi_service.set_host_enabled(
            uses_external_host(self._ui_settings))
        if self._ui_settings.register_button_size is not before:
            with busy(self, "Changing button size..."):
                self._apply_register_button_size()

    def _connect_services(self) -> None:
        self.midi_service.scan_state_changed.connect(self._scan_state_changed)
        self.midi_service.devices_changed.connect(self._devices_changed)
        self.midi_service.status_changed.connect(self._application_status_changed)
        self.midi_service.error_occurred.connect(self._show_service_error)
        self.midi_service.virtual_midi_unavailable.connect(
            self._show_virtual_midi_unavailable
        )
        self.midi_service.message_received.connect(self._midi_message_received)
        self.midi_service.message_received.connect(self._console_refresh)
        self.midi_service.set_combination_set_state(
            lambda: self._combination_set_mode
        )
        self.midi_service.assignment_message_received.connect(
            self._assignment_message_received
        )
        self.midi_service.assignment_message_received.connect(
            self._console_refresh
        )
        self.midi_service.control_state_changed.connect(
            self._control_state_changed
        )
        self.midi_service.control_state_changed.connect(self._console_refresh)
        self.midi_service.device_detected.connect(self._device_detected)
        self.midi_service.scan_result.connect(self._scan_result)
        self.sound_service.error_occurred.connect(self._sound_error)
        self.sound_service.recording_changed.connect(
            lambda _active: self._sync_record_buttons())
        self._connect_engine()
        self.sound_service.driver_fallback.connect(self._driver_fallback)
        self.sound_service.sampler_status_changed.connect(
            lambda: self._refresh(
                Panel.VOICES, Panel.ENGINE, Panel.GENERALS, Panel.CRESCENDO))

    def _make_section(self, title: str, add_callback=None):
        section = QGroupBox()
        layout = QVBoxLayout(section)
        header = QHBoxLayout()
        label = QLabel(title)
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
        layout.addLayout(body, 1)
        return section, body

    def _sound_error(self, message: str) -> None:
        self._show_service_error(f"Sound engine: {message}")

    def _driver_fallback(self, reason: str) -> None:
        # Deferred: never open a modal dialog inside the service's poll slot.
        QTimer.singleShot(0, lambda: self._show_driver_fallback(reason))

    def _show_driver_fallback(self, reason: str) -> None:
        show_warning(
            self, "Sound engine",
            "The sound engine could not start in WASAPI exclusive mode: "
            f"{reason}.\n\nSwitched to Windows default (shared) mode.")
        self._refresh(Panel.ENGINE)

    def _combination_changed(self) -> None:
        self._update_combination_display()
        self._console_refresh()

    def reset_render_stats(self) -> None:
        self.render_stats = {}

    def _count_render(self, name: str) -> None:
        self.render_stats[name] = self.render_stats.get(name, 0) + 1

    def _console_active(self) -> bool:
        return self.tab_widget.currentWidget() is self.console_page

    def _refresh_non_ui(self) -> None:
        """Side effects of a render that are not widget work."""
        self.midi_service.refresh_engine_routes()
        self._close_stale_synth_dialogs()
        self._close_stale_tremolo_dialogs()
        # Incremental structure + drawn state; the sound service's own poll
        # tick catches applied changes that bypass ``_refresh``.
        self.sound_service.sync()
        self._sync_harmonizer()
        self._sync_virtual_keyboards()
        self._schedule_console_refresh()

    def _current_tab_key(self) -> str:
        return self.tab_widget.tabText(self.tab_widget.currentIndex())

    def _on_tab_changed(self, _index: int) -> None:
        if self._current_tab_key() == PANEL_TAB_KEYS[Panel.ENGINE]:
            self._engine_tab_shown()
        if self._console_active():
            self._console_show()
        elif self._widgets_stale:
            # A full render was deferred while the Console was shown.
            with busy(self, "Updating the window..."):
                self._render_widgets()
        else:
            for panel in self._sorted_panels(
                self._dirty.take_for_tab(self._current_tab_key())
            ):
                self._render_panel(panel)

    def _refresh(self, *panels: Panel) -> None:
        """Re-render ``panels``: now if on the current tab, else when shown.

        Engine routes are refreshed regardless; with the Console current only
        the Console is refreshed and every panel waits for its tab."""
        self._dirty.mark(*panels)
        self._refresh_non_ui()
        self._update_connection_status()
        if self._console_active():
            self._console_refresh()
            return
        for panel in self._sorted_panels(
            self._dirty.take_for_tab(self._current_tab_key())
        ):
            self._render_panel(panel)

    def _render_all(self) -> None:
        """Render every panel now (profile load/create/delete/import).

        With the Console current the widget work waits until it is left."""
        profile_id = self.organ_service.active_profile_id
        if profile_id != self._aids_profile_id:
            self._aids_profile_id = profile_id
            self._reset_playing_aids()
        self._dirty.mark_all()
        self._refresh_non_ui()
        if self.second_console is not None:
            # The widgets hold objects of the previous OrganState.
            self.second_console.view.rebuild()
        if self._console_active():
            self._widgets_stale = True
            self._console_refresh()
            return
        self._render_widgets()

    def _render_widgets(self) -> None:
        self._count_render("all")
        self._widgets_stale = False
        for panel in Panel:
            self._dirty.take_for_tab(PANEL_TAB_KEYS[panel])
            self._render_panel(panel)
        self._update_connection_status()

    @staticmethod
    def _sorted_panels(panels) -> list[Panel]:
        return sorted(panels, key=lambda panel: panel.value)

    def _panel_layouts(self, panel: Panel) -> tuple[QVBoxLayout, ...]:
        return {
            Panel.KEYBOARDS: (self.keyboard_body,),
            Panel.CONTROLLERS: (self.swell_body, self.general_swell_body),
            Panel.CRESCENDO: (self.crescendo_body,),
            Panel.GENERALS: (self.generals_body,),
            Panel.VOICES: (self.coupler_body, self.voices_body),
            Panel.COMBINATIONS: (self.combinations_body,),
            Panel.PROFILES: (),
            Panel.ENGINE: (),  # widgets built once; a render syncs them
            Panel.HARMONIZER: (),
        }[panel]

    def _panel_sections(self, panel: Panel) -> tuple[QWidget, ...]:
        return {
            Panel.CONTROLLERS: (self.swell_section, self.general_swell_section),
            Panel.CRESCENDO: (self.crescendo_section,),
        }.get(panel, ())

    def _panel_registries(self, panel: Panel) -> tuple[dict, ...]:
        if panel is Panel.VOICES:
            return (
                self._voice_toggles,
                self._width_controls,
                self._canceler_toggles,
                self._tremolo_toggles,
                self._aux_toggles,
                self._coupler_toggles,
            )
        return ()

    def _panel_renderers(self, panel: Panel) -> tuple[Callable[[], None], ...]:
        return {
            Panel.KEYBOARDS: (self._render_keyboards,),
            Panel.CONTROLLERS: (self._render_swells,),
            Panel.CRESCENDO: (self._render_crescendo,),
            Panel.GENERALS: (self._render_generals,),
            Panel.VOICES: (self._render_couplers, self._render_voices),
            Panel.COMBINATIONS: (self._render_combinations_device,),
            Panel.PROFILES: (self._render_instrument_profiles,),
            Panel.ENGINE: (self._render_engine,),
            Panel.HARMONIZER: (self._sync_harmonizer,),
        }[panel]

    def _drop_controller_views(self, sections: tuple[QWidget, ...]) -> None:
        """Forget slider views built inside ``sections`` (shared registry)."""
        if not sections:
            return
        for key, (slider, _label) in list(self._controller_views.items()):
            try:
                owned = any(section.isAncestorOf(slider) for section in sections)
            except RuntimeError:  # widget already deleted
                owned = True
            if owned:
                del self._controller_views[key]

    def _render_panel(self, panel: Panel) -> None:
        """Clear only ``panel``'s layouts and registries, then rebuild it."""
        self._count_render(panel.name)
        self._drop_controller_views(self._panel_sections(panel))
        for layout in self._panel_layouts(panel):
            self._clear_layout(layout)
        for registry in self._panel_registries(panel):
            registry.clear()
        for render in self._panel_renderers(panel):
            render()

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

    def _poll_midi(self) -> None:
        self.midi_recording.capture_registers()
        # Device feedback is the engine's job now; this only drains input.
        self.midi_service.poll_messages()
        # Coalesces the writes deferred by applied engine changes.
        self._perform(self.organ_service.flush)

    def _control_state_changed(
        self, control_id: str, value: int, external: bool
    ) -> None:
        """The engine applied a change to the model; refresh its widgets."""
        kind = control_id.partition(":")[0]
        state = self.organ_service.state
        if kind == "voice":
            voice_id = next(
                (
                    item for item in state.voices
                    if midi_control_id("voice", item) == control_id
                ),
                None,
            )
            if voice_id is not None:
                self._sync_voice_toggles(voice_id)
                if external:
                    self._mark_combination_modified()
        elif kind == "coupler":
            coupler = next(
                (
                    item for item in state.couplers
                    if midi_control_id("coupler", *item.key) == control_id
                ),
                None,
            )
            if coupler is not None:
                self._sync_coupler_toggles(coupler)
                self.midi_service.sync_couplers()
                if external:
                    self._mark_combination_modified()
        elif kind == "controller-value":
            changed = [
                item
                for kind_name, items in (
                    (
                        "Crescendo",
                        [state.crescendo] if state.crescendo is not None else [],
                    ),
                    ("Swell", state.swells),
                    ("General Swell", state.general_swells),
                )
                for item in items
                if midi_control_id("controller-value", kind_name, item.object_id)
                == control_id
            ]
            self._sync_controller_values(changed)
        elif kind in {"piston", "general-coupler", "sostenuto"}:
            # GC and Sostenuto change only what sounds: the driver follows.
            self.midi_service.sync_couplers()
            self._refresh(*self._control_panels(control_id))
        elif kind in {"general", "controller-active"}:
            self._refresh(*self._control_panels(control_id))
        elif kind == "canceler":
            self._sync_switch_routes(_switch_kind(control_id))
            self._sync_cancelers()
        # combination buttons: one-shot feedback, nothing to refresh

    def _assignment_message_received(
        self,
        device_id: str,
        message: list[int],
        enabled: bool,
        control_ids: list[str],
    ) -> None:
        # ``device_id``/``message`` are part of the signal; feedback to the
        # device is the engine's (and send_state_feedback's) job.
        before = self._crescendo_state_snapshot()
        changed = False
        panels: set[Panel] = set()
        for control_id in control_ids:
            if self._apply_combination_control(control_id, enabled):
                if enabled and control_id != COMBINATION_SET_CONTROL_ID:
                    self.midi_service.pulse_control_output(control_id)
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
                # A canceler only silences the host (done by the service); its
                # voice differences must not be flushed to devices as derived.
                if control_id.startswith("canceler:"):
                    if result[0]:
                        self._sync_switch_routes(_switch_kind(control_id))
                        self._sync_cancelers()
                elif result[0]:
                    changed = True
                    if control_id.startswith(("general-coupler:", "sostenuto:")):
                        self.midi_service.sync_couplers()
                    panels.update(self._control_panels(control_id))
        if changed:
            self._sync_crescendo_outputs(before)
            self._refresh(*panels)

    @staticmethod
    def _control_panels(control_id: str) -> tuple[Panel, ...]:
        """Panels showing the state an assignable control changes."""
        kind, _, parts = control_id.partition(":")
        if kind in {"voice", "coupler", "canceler", "tremolo", "aux"}:
            # Registers voice rows / coupler grid (coupler 'Crescendo'/
            # 'General' boxes).
            return (Panel.VOICES,)
        if kind in {"general-coupler", "sostenuto"}:
            # The Pistons card; register switches show no GC state.
            return (Panel.GENERALS,)
        if kind in {"general", "piston"}:
            # Active General in the matrix; Registers coupler 'General' boxes.
            return (Panel.GENERALS, Panel.VOICES)
        if kind == "controller-active":
            try:
                controller_kind = json.loads(parts)[0]
            except (ValueError, IndexError, TypeError):
                return tuple(Panel)
            if controller_kind == "Crescendo":
                # Its 'Active' box; Registers coupler 'Crescendo' boxes.
                return (Panel.CRESCENDO, Panel.VOICES)
            return (Panel.CONTROLLERS,)
        return tuple(Panel)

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

    def _show_error(self, message: str) -> None:
        show_warning(self, "ORGANizer", message)

    @property
    def _active_combination(self) -> int | None:
        return self._combination_controller.active

    @_active_combination.setter
    def _active_combination(self, value: int | None) -> None:
        self._combination_controller.active = value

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

    def closeEvent(self, event) -> None:
        self._message_timer.stop()
        self._shutdown_import()
        self._shutdown_second_console()
        self._shutdown_playing_aids()
        self._release_virtual_keys()  # the host gets the Note Offs
        self.midi_service.shutdown()
        self.sound_service.shutdown()
        # Persist a debounced Engine edit; after shutdown it cannot spawn.
        self._engine_flush()
        self._engine_flush_tuning()
        self._perform(self.organ_service.autosave)
        super().closeEvent(event)

    @staticmethod
    def _clear_layout(layout: QVBoxLayout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
