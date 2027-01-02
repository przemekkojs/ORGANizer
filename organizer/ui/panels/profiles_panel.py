"""Instrument profiles, configuration import/export and MIDI device/connection status.

Mixed into MainWindow; methods operate on the window's state and
widgets so they stay callable as ``MainWindow.<method>``."""

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
)
from organizer.services import templates
from organizer.ui.dialogs.busy_dialog import busy
from organizer.ui.render_scope import Panel
from organizer.ui.dialogs.messages import (
    ask_item,
    ask_text,
    confirm,
    show_warning,
)
from organizer.ui.dialogs.midi_devices_dialog import MidiDevicesDialog
from organizer.ui.dialogs.setup_wizard import SetupWizard


class ProfilesPanel:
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
        self._show_instrument_summary()
        selected_profile = self.profile_selector.currentData() is not None
        self.load_profile_button.setEnabled(selected_profile)
        active = self.organ_service.active_profile_id is not None
        self.save_profile_button.setEnabled(active)
        self.rename_profile_button.setEnabled(selected_profile)
        self.delete_profile_button.setEnabled(selected_profile)
        self.profile_error_label.setText(
            "\n".join(self.organ_service.profile_storage_errors)
        )

    def _show_instrument_summary(self) -> None:
        organ = self.organ_service
        names = {key: info.name for key, info in organ.device_infos.items()}
        names.update(
            (info.device_id, info.name) for info in self.midi_service.device_infos)
        self.instrument_summary.show_instrument(
            organ.state, organ.active_profile_name,
            organ.active_profile_created(), names)

    def _devices_changed(self) -> None:
        # Device combos and endpoint status on every device card; Generals
        # marks registers unavailable while the host port is down (the
        # driver starts, and records virtual_midi_error, during a rescan).
        self._refresh(
            Panel.KEYBOARDS,
            Panel.CONTROLLERS,
            Panel.CRESCENDO,
            Panel.COMBINATIONS,
            Panel.GENERALS,
        )
        self._update_connection_status()
        self._show_instrument_summary()

    def _manage_midi_devices(self) -> None:
        MidiDevicesDialog(self.midi_service, self).exec()

    def _endpoint_status_text(self, device_id: str) -> str:
        if not device_id:
            return "No MIDI device"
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
        self._connection_text = f"{connected} connected; {available} available"
        self._refresh_idle_text()

    def _refresh_idle_text(self) -> None:
        self.statusBar().set_idle_text(
            f"MIDI: {self._connection_text}  |  {self._scan_text}"
        )

    def _scan_state_changed(self, active: bool, kind: str) -> None:
        self.rescan_button.setEnabled(not active)
        self._scan_text = kind.capitalize() if active else "Idle"
        self._refresh_idle_text()
        if not active:
            self._pending_scan_target = None

    def _application_status_changed(self, status: str) -> None:
        self.statusBar().showMessage(status, 5000)

    def _show_service_error(self, message: str) -> None:
        self.statusBar().showMessage(message, 10000)

    def _show_virtual_midi_unavailable(self, detail: str) -> None:
        if self.sound_service.plays_locally():
            # The built-in engine sounds without Hauptwerk: no modal warning.
            self.statusBar().showMessage(
                "Hauptwerk ports not found; the built-in sound engine plays "
                "on its own. " + detail,
                10000,
            )
            return
        missing = self.midi_service.missing_host_ports()
        names = " and ".join(f"'{name}'" for name in missing)
        noun, verb = ("port", "is") if len(missing) == 1 else ("ports", "are")
        show_warning(
            self,
            f"loopMIDI {noun} unavailable",
            f"The loopMIDI {noun} {names} {verb} missing or unavailable.\n\n"
            f"Create the {noun} {names} in loopMIDI and restart ORGANizer "
            "to enable communication with Hauptwerk.\n\n"
            f"Details: {detail}",
        )

    def _create_profile(self) -> None:
        name, accepted = ask_text(
            self, "Save as new profile", "Instrument profile name:"
        )
        if not accepted:
            return
        with busy(self, "Creating profile..."):
            created = self._perform(
                lambda: self.organ_service.create_profile(name)
            )
            if created:
                self.sound_service.sync_registry()
                self._render_all()
        if created:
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
            or state.swells
            or state.general_swells
            or state.couplers
            or state.crescendo_stages
            or state.combination_presets
            or state.generals
        )
        if has_current_configuration:
            confirmed = confirm(
                self,
                "Create empty profile",
                "This creates and loads a blank instrument profile, replacing "
                "the current instrument configuration. Save the current setup "
                "as a profile first if you want to keep it. Continue?",
                confirm_text="Continue",
                default_cancel=True,
            )
            if not confirmed:
                return

        name, accepted = ask_text(
            self, "Create empty profile", "Instrument profile name:"
        )
        if not accepted:
            return

        with busy(self, "Creating profile..."):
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
                    self.midi_service.release_voice(voice_id)
            self._active_combination = None
            self._combination_set_mode = False
            self.midi_service.reload_profile_devices()
            self.sound_service.sync_registry()
            self._render_all()
        self._application_status_changed(
            f"Empty profile '{name.strip()}' created"
        )

    def _create_from_template(self) -> None:
        offered = templates.load_templates(include_unavailable=True)
        loaded = {item.label: item for item in offered}
        chosen, accepted = ask_item(
            self, "Create from template", "Instrument:", list(loaded),
            disabled=[index for index, item in enumerate(offered)
                      if item.unavailable_reason])
        if accepted:
            template = loaded[chosen]
            self._create_from_plan(
                template.name, template.plan(), "Create from template")

    def offer_setup_wizard(self) -> None:
        """At the start of the app: once, when there is no profile yet."""
        settings = self._ui_settings_or_default()
        if settings.wizard_offered or self.organ_service.list_profiles():
            return
        settings.save_wizard_offered()
        if confirm(
                self, "Setup wizard",
                "Set up your instrument now? You pick a ready instrument and "
                "press keys on your MIDI keyboards. The wizard is also in the "
                "MIDI menu.", confirm_text="Set up"):
            self._run_setup_wizard()

    def _run_setup_wizard(self) -> None:
        wizard = SetupWizard(
            self.midi_service,
            templates.load_templates(include_unavailable=True), self)
        accepted = wizard.exec() == QDialog.DialogCode.Accepted
        template, inputs, swells = wizard.choices()
        wizard.deleteLater()
        if accepted:
            self._create_from_plan(
                template.name, template.plan(inputs), "Setup wizard",
                lambda: self._finish_setup(swells))

    def _finish_setup(self, swells: dict[str, tuple[str, int]]) -> None:
        """The wizard's devices and swell pedals, in the new profile."""
        organ = self.organ_service
        organ.set_device_infos(list(self.midi_service.device_infos))
        for keyboard in list(organ.state.keyboards):
            if keyboard.name in swells and keyboard.swell_id:
                device_id, cc = swells[keyboard.name]
                organ.update_controller(
                    "Swell", keyboard.swell_id, device_id=device_id, cc=cc)
        organ.save_profile()

    def _create_from_plan(self, name: str, plan, title: str, finish=None) -> bool:
        """A new profile from ``plan``, named ``name`` or the next free
        ``name N``; asks first when it replaces a configuration."""
        state = self.organ_service.state
        if (self.organ_service.active_profile_id is not None
                or state.keyboards or state.voices):
            if not confirm(
                    self, title,
                    "This creates a new profile and replaces the current "
                    "instrument configuration. Save the current setup as a "
                    "profile first if you want to keep it. Continue?",
                    confirm_text="Continue", default_cancel=True):
                return False
        name = templates.free_name(
            name, (p["name"] for p in self.organ_service.list_profiles()))
        with busy(self, "Creating profile..."):
            created = self._create_profile_from_instrument(name, plan, finish)
        if created:
            self._application_status_changed(f"Profile '{name}' created")
        return created

    def _create_profile_from_instrument(
            self, name: str, plan, finish=None) -> bool:
        """Create it, run ``finish`` on the new profile, and bring the window,
        devices and sound along."""
        old_voice_states = {
            voice_id: voice.is_enabled
            for voice_id, voice in self.organ_service.state.voices.items()
        }
        created = self._perform(
            lambda: self.organ_service.create_profile_from_plan(name, plan))
        if created:
            if finish is not None:
                self._perform(finish)
            for voice_id, was_enabled in old_voice_states.items():
                if was_enabled:
                    self.midi_service.release_voice(voice_id)
            self._active_combination = None
            self._combination_set_mode = False
        # On failure the importer put the previous profile back.
        self.midi_service.reload_profile_devices()
        self._render_all()
        self.sound_service.sync_registry()
        return created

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
            confirmed = confirm(
                self,
                "Load instrument profile",
                "Loading this profile replaces the current instrument "
                "configuration. Save the current configuration as a profile "
                "first if you want to keep it. Continue?",
                confirm_text="Continue",
                default_cancel=True,
            )
            if not confirmed:
                return
        with busy(self, "Loading profile..."):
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
                    self.midi_service.release_voice(voice_id)
            self._sync_crescendo_outputs(previous)
            self._active_combination = None
            self._combination_set_mode = False
            self.midi_service.reload_profile_devices()
            self.sound_service.sync_registry()
            self._render_all()
        self._application_status_changed(
            f"Loaded profile '{self.organ_service.active_profile_name}'"
        )

    def _rename_profile(self) -> None:
        profile_id = self.profile_selector.currentData()
        if not profile_id:
            return
        name, accepted = ask_text(
            self,
            "Rename instrument profile",
            "Profile name:",
            text=self.profile_selector.currentText(),
        )
        if accepted and self._perform(
            lambda: self.organ_service.rename_profile(profile_id, name)
        ):
            self._refresh(Panel.PROFILES)

    def _delete_profile(self) -> None:
        profile_id = self.profile_selector.currentData()
        if not profile_id:
            return
        name = self.profile_selector.currentText()
        confirmed = confirm(
            self,
            "Delete instrument profile",
            f'Delete profile "{name}" and all of its combinations, Crescendo, '
            "and General configurations? This cannot be undone.",
            destructive=True,
            confirm_text="Delete",
        )
        if not confirmed:
            return
        with busy(self, "Deleting profile..."):
            if self._perform(
                lambda: self.organ_service.delete_profile(profile_id)
            ):
                self.sound_service.sync_registry()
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
        with busy(self, "Importing configuration..."):
            if self._perform(lambda: self.midi_service.import_configuration(path)):
                self.sound_service.sync_registry()
                self._render_all()

    def _open_configuration_folder(self) -> None:
        path = self.organ_service.config_path
        if path is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))
