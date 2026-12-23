"""Create from samples / Import library: the window side of the import."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QDialog

from organizer.ui.dialogs.busy_dialog import busy
from organizer.services.import_session import ImportSession
from organizer.services.instrument_builder import build_instrument_plan
from organizer.ui.dialogs.assign_devices_dialog import AssignDevicesDialog
from organizer.ui.dialogs.import_preview_dialog import ImportPreviewDialog
from organizer.ui.dialogs.import_progress_dialog import ImportProgressDialog
from organizer.ui.dialogs.import_report_dialog import ImportReportDialog
from organizer.ui.dialogs.import_source_dialog import ImportSourceDialog
from organizer.ui.dialogs.messages import ask_text, confirm, show_error
from organizer.ui.theming.settings import UiSettings

_TITLE = "Import samples"


class ImportFlow:
    """Mixin for ``MainWindow``."""

    _import_session: ImportSession | None = None

    def _ui_settings_or_default(self) -> UiSettings:
        if self._ui_settings is None:
            self._ui_settings = UiSettings()
        return self._ui_settings

    def _library_root(self) -> Path:
        return self._ui_settings_or_default().library_directory

    def _start_import(self, purpose: str) -> None:
        if self._import_session is not None:
            return  # one import at a time
        session = self._import_session = ImportSession(parent=self)
        try:
            self._run_import_flow(session, purpose)
        finally:
            session.shutdown()
            self._import_session = None
            session.deleteLater()

    def _shutdown_import(self) -> None:
        if self._import_session is not None:
            self._import_session.shutdown()

    def _fail(self, kind: str, message: str) -> None:
        show_error(self, _TITLE, message)

    def _run_import_flow(self, session, purpose: str) -> None:
        settings = self._ui_settings_or_default()
        root = self._library_root()

        source = ImportSourceDialog(session, settings, self)
        accepted = source.exec() == QDialog.DialogCode.Accepted
        chosen = source.result_spec() if accepted else None
        source.deleteLater()
        if chosen is None:
            return
        _spec, definition = chosen

        reading = ImportProgressDialog(session, self, title="Reading the set")
        session.build_preview(definition, None, root)
        reading.exec()
        outcome = reading.outcome
        reading.deleteLater()
        if outcome is None or outcome[0] == "cancelled":
            return
        if outcome[0] == "failed":
            self._fail(*outcome[1])
            return
        summary = outcome[1]

        preview = ImportPreviewDialog(
            session, summary, purpose, root, self.sound_service.settings.sample_bits,
            self, memory_limit_percent=settings.memory_limit_percent)
        accepted = preview.exec() == QDialog.DialogCode.Accepted
        if not accepted:
            preview.deleteLater()
            return
        choices, extend = preview.result_choices()
        summary = preview.summary
        preview.deleteLater()

        importing = ImportProgressDialog(session, self)
        session.run_import(choices, root, extend)
        importing.exec()
        outcome = importing.outcome
        importing.deleteLater()
        if outcome is None or outcome[0] == "cancelled":
            return
        if outcome[0] == "failed":
            self._fail(*outcome[1])
            return
        report = outcome[1]

        if purpose == "library":
            ImportReportDialog(report, self).exec()
            return
        self._create_profile_from(summary, report)

    def _create_profile_from(self, summary, report) -> None:
        if self._import_session is not None:
            self._import_session.shutdown()  # the worker is not needed any more
        default = f"{summary.organ} ({summary.perspective or 'all'})"
        name, accepted = ask_text(self, "New profile", "Profile name", text=default)
        if not accepted or not name.strip():
            return
        try:
            plan = build_instrument_plan(summary, report)
        except ValueError as exc:
            show_error(self, _TITLE, str(exc))
            return
        state = self.organ_service.state
        if self.organ_service.active_profile_id is not None or state.keyboards or state.voices:
            if not confirm(
                    self, "Create from samples",
                    "This creates a new profile and replaces the current instrument "
                    "configuration. Save the current setup as a profile first if you "
                    "want to keep it. Continue?",
                    confirm_text="Continue", default_cancel=True):
                return
        old_voice_states = {voice_id: voice.is_enabled
                            for voice_id, voice in state.voices.items()}
        with busy(self, "Creating profile..."):
            created = self._perform(
                lambda: self.organ_service.create_profile_from_plan(name.strip(), plan))
            if created:
                for voice_id, was_enabled in old_voice_states.items():
                    if was_enabled:
                        self.midi_service.release_voice(voice_id)
                self._active_combination = None
                self._combination_set_mode = False
                self.midi_service.reload_profile_devices()
                self._render_all()
                self.sound_service.sync_registry()
            else:
                # the importer put the previous profile back: bring the UI and devices along
                self.midi_service.reload_profile_devices()
                self._render_all()
                self.sound_service.sync_registry()
        if not created:
            return
        ImportReportDialog(report, self, notes=plan.notes).exec()
        AssignDevicesDialog(self.organ_service, self.midi_service, self._assign_keyboard,
                            self).exec()
