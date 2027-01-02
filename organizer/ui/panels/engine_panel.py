"""Engine tab: sound engine settings, status and the startup dialog.

Mixed into MainWindow; methods operate on the window's state and
widgets so they stay callable as ``MainWindow.<method>``.

Widgets are built once (``_build_engine_section``); a render only syncs them
from ``sound_service.settings`` with signals blocked, so syncing never applies
settings back. Audio devices are listed lazily the first time the tab is
shown (or on Refresh) through the injected ``_device_lister``. Status slots
only update widgets: they never call ``sound_service.sync*`` or ``_refresh``.
"""

from __future__ import annotations

import math

from dataclasses import replace

import edition
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QVBoxLayout,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QSpinBox,
    QWidget,
)

from organizer.models.engine_options import (
    DEFAULT_TEMPERAMENT,
    DEFAULT_TUNING_A4,
    MAX_TUNING_A4,
    MIN_TUNING_A4,
    SELECTABLE_TEMPERAMENTS,
    selectable_modes,
)
from organizer.ui.dialogs.busy_dialog import busy, paint_now
from organizer.ui.dialogs.engine_startup_dialog import EngineStartupDialog
from organizer.ui.render_scope import Panel
from sound.settings import (
    DRIVER_SHARED,
    DRIVER_WASAPI_EXCLUSIVE,
    MIN_POLYPHONY,
    SAMPLE_BITS,
    SAMPLE_RATES,
)
from organizer.ui.widgets.spectrum_view import SpectrumView
from organizer.ui.widgets.stereo_meter import StereoMeter
from organizer.ui.widgets.visibility_box import VisibilityBox
from organizer.ui.widgets.safe_inputs import SafeComboBox, SafeDoubleSpinBox, SafeSlider, SafeSpinBox

DEFAULT_DEVICE = "Default"
_NOT_YET = "Not available yet: arrives with the new sound engine."
_MODE_LABELS = (("Synthesizer", "synth"), ("Sampler", "sampler"), ("Off", "off"))
_ABSENT_MODE = {"synth": "This edition has no synthesizer.",
                "sampler": "This edition has no sampler."}
_SAMPLED_ONLY = "Only for sampled voices."
_TEMPERAMENT_LABELS = (
    ("Equal", "equal"),
    ("Original (from samples)", "original"),
    ("Werckmeister III", "werckmeister3"),
    ("Kirnberger III", "kirnberger3"),
    ("Vallotti", "vallotti"),
    ("Quarter-comma meantone", "meantone4"),
)
_STATUS_TEXT = {
    "stopped": "Stopped",
    "starting": "Starting...",
    "running": "Running",
    "error": "Error",
}


_VOLUME_MUTE = -120     # the master slider's bottom, in half decibels


def _volume_position(volume: float) -> int:
    if volume <= 0:
        return _VOLUME_MUTE
    return max(_VOLUME_MUTE + 1, min(0, round(40 * math.log10(volume))))


class EnginePanel:
    # Device, buffer size and sample rate reopen the audio stream, so
    # their edits are collected and applied once after this quiet period.
    ENGINE_DEBOUNCE_MS = 400
    SAMPLE_DIALOG_DELAY_MS = 300

    # ---- construction (once, from _build_ui) -----------------------------
    def _build_engine_section(self) -> None:
        self._engine_pending: dict = {}
        self._engine_debounce = QTimer(self)
        self._engine_debounce.setSingleShot(True)
        self._engine_debounce.setInterval(self.ENGINE_DEBOUNCE_MS)
        self._engine_debounce.timeout.connect(self._engine_flush)
        # (active profile id,) of a pending A4 edit, else None.
        self._engine_tuning_pending: tuple[str | None] | None = None
        self._engine_tuning_debounce = QTimer(self)
        self._engine_tuning_debounce.setSingleShot(True)
        self._engine_tuning_debounce.setInterval(self.ENGINE_DEBOUNCE_MS)
        self._engine_tuning_debounce.timeout.connect(self._engine_flush_tuning)
        self._engine_devices_listed = False
        self._engine_error_text = ""
        self._engine_last_status = self.sound_service.status
        self._engine_dialog: EngineStartupDialog | None = None
        self._engine_dialog_dismissed = False
        self.engine_section, self.engine_body = self._make_section("Sound Engine")
        form_host = QWidget()
        form = QFormLayout(form_host)
        form.setContentsMargins(0, 0, 0, 0)

        self._engine_all_devices: list[str] = []
        self.engine_driver = SafeComboBox()
        self.engine_driver.setObjectName("engine-driver")
        self.engine_driver.addItem("Windows default (shared)", DRIVER_SHARED)
        self.engine_driver.addItem("WASAPI exclusive", DRIVER_WASAPI_EXCLUSIVE)
        form.addRow("Driver:", self.engine_driver)

        device_row = QHBoxLayout()
        self.engine_device = SafeComboBox()
        self.engine_device.setObjectName("engine-device")
        self.engine_device.addItem(DEFAULT_DEVICE, None)
        self.engine_refresh_devices = QPushButton("Refresh")
        self.engine_refresh_devices.setObjectName("engine-refresh-devices")
        device_row.addWidget(self.engine_device, 1)
        device_row.addWidget(self.engine_refresh_devices)
        form.addRow("Audio device:", device_row)

        self.engine_buffer = SafeSpinBox()
        self.engine_buffer.setObjectName("engine-buffer")
        self.engine_buffer.setRange(64, 4096)
        self.engine_buffer.setSuffix(" samples")
        self.engine_buffer.setKeyboardTracking(False)
        form.addRow("Buffer size:", self.engine_buffer)

        self.engine_rate = SafeComboBox()
        self.engine_rate.setObjectName("engine-rate")
        for rate in SAMPLE_RATES:
            self.engine_rate.addItem(f"{rate} Hz", rate)
        form.addRow("Sample rate:", self.engine_rate)

        self.engine_polyphony = SafeSpinBox()
        self.engine_polyphony.setObjectName("engine-polyphony")
        self.engine_polyphony.setRange(
            min(MIN_POLYPHONY, edition.MAX_POLYPHONY), edition.MAX_POLYPHONY)
        self.engine_polyphony.setSuffix(" pipes")
        self.engine_polyphony.setKeyboardTracking(False)
        form.addRow("Max polyphony:", self.engine_polyphony)

        volume_row = QHBoxLayout()
        self.engine_volume = QSlider(Qt.Orientation.Horizontal)
        self.engine_volume.setObjectName("engine-volume")
        self.engine_volume.setRange(_VOLUME_MUTE, 0)      # half decibels
        self.engine_volume_label = QLabel()
        self.engine_volume_label.setMinimumWidth(90)
        volume_row.addWidget(self.engine_volume, 1)
        volume_row.addWidget(self.engine_volume_label)
        self.engine_auto_volume = QPushButton("Auto volume")
        self.engine_auto_volume.setObjectName("engine-auto-volume")
        self.engine_auto_volume.setToolTip(
            "Plays a loud chord for 5 seconds and sets the master volume.")
        volume_row.addWidget(self.engine_auto_volume)
        form.addRow("Master volume:", volume_row)

        self._engine_build_output(form)

        self._engine_setting_sliders: list[tuple] = []
        self.engine_pedal = self._engine_setting_slider(
            form, "Pedal volume:", "engine-pedal-volume", (-24, 24), "pedal_volume_db",
            to_setting=lambda position: position / 2, to_position=lambda db: round(db * 2),
            text=lambda db: f"{db:+.1f} dB")
        self.engine_high_notes = self._engine_setting_slider(
            form, "High notes:", "engine-high-notes", (0, 60), "high_note_db",
            to_setting=lambda position: position / 10, to_position=lambda db: round(db * 10),
            text=lambda db: f"{-db:.1f} dB/oct", live=False)
        self.engine_treble_hz = self._engine_setting_slider(
            form, "Treble frequency:", "engine-treble-hz", (0, 100), "treble_hz",
            to_setting=lambda position: round(1000 * 10 ** (position / 100)),
            to_position=lambda hz: round(100 * math.log10(hz / 1000)),
            text=lambda hz: f"{hz / 1000:.1f} kHz")
        self.engine_treble_cut = self._engine_setting_slider(
            form, "Treble cut:", "engine-treble-cut", (0, 36), "treble_cut_db",
            to_setting=lambda position: position / 2, to_position=lambda db: round(db * 2),
            text=lambda db: f"{db:.1f} dB")
        self._engine_update_curve()

        self._build_engine_reverb(form)
        self._build_engine_profile_options(form)

        self.engine_status = QLabel()
        self.engine_status.setObjectName("engine-status")
        self.engine_status.setWordWrap(True)
        self.engine_limiter = QLabel("Limiter")
        self.engine_limiter.setObjectName("engine-limiter")
        self.engine_limiter.setProperty("active", "false")
        status_row = QHBoxLayout()
        status_row.addWidget(self.engine_status, 1)
        status_row.addWidget(self.engine_limiter)
        form.addRow("Status:", status_row)
        self.engine_stats = QLabel()
        self.engine_stats.setObjectName("engine-stats")
        form.addRow("Activity:", self.engine_stats)
        self.engine_body.addWidget(form_host)

        self.engine_driver.currentIndexChanged.connect(self._engine_driver_changed)
        self.engine_device.currentIndexChanged.connect(
            lambda _i: self._engine_defer(device=self.engine_device.currentData()))
        self.engine_refresh_devices.clicked.connect(self._engine_list_devices)
        self.engine_buffer.valueChanged.connect(
            lambda value: self._engine_defer(buffer_size=int(value)))
        self.engine_rate.currentIndexChanged.connect(
            lambda _i: self._engine_defer(sample_rate=int(self.engine_rate.currentData())))
        self.engine_polyphony.valueChanged.connect(
            lambda value: self._engine_apply(max_polyphony=int(value)))
        self.engine_volume.valueChanged.connect(self._engine_volume_changed)
        self.engine_volume.sliderReleased.connect(self._engine_volume_released)
        self.engine_auto_volume.clicked.connect(self._engine_auto_volume_clicked)
        self.engine_mode.currentIndexChanged.connect(self._engine_mode_changed)
        self.engine_temperament.currentIndexChanged.connect(
            self._engine_temperament_changed)
        self.engine_tuning.valueChanged.connect(self._engine_tuning_edited)

    def _build_engine_reverb(self, form: QFormLayout) -> None:
        """Per-profile room and the Dry/Room levels (0..100)."""
        self.engine_reverb = SafeComboBox()
        self.engine_reverb.setObjectName("engine-reverb")
        form.addRow("Reverb:", self.engine_reverb)
        self.engine_reverb_dry, self.engine_reverb_dry_label = self._engine_level_slider(
            form, "Dry:", "engine-reverb-dry")
        self.engine_reverb_room, self.engine_reverb_room_label = self._engine_level_slider(
            form, "Room:", "engine-reverb-room")
        self.engine_reverb_width, self.engine_reverb_width_label = self._engine_level_slider(
            form, "Width:", "engine-reverb-width", 200)
        self._engine_fill_reverb()
        self.engine_reverb.currentIndexChanged.connect(self._engine_reverb_changed)
        for slider in (self.engine_reverb_dry, self.engine_reverb_room,
                       self.engine_reverb_width):
            slider.valueChanged.connect(self._engine_reverb_slider_moved)
            slider.sliderReleased.connect(self._engine_reverb_apply)

    def _engine_level_slider(self, form: QFormLayout, title: str, name: str,
                             maximum: int = 100):
        row = QHBoxLayout()
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setObjectName(name)
        slider.setRange(0, maximum)
        label = QLabel("0%")
        label.setObjectName(f"{name}-label")
        label.setMinimumWidth(40)
        row.addWidget(slider, 1)
        row.addWidget(label)
        form.addRow(title, row)
        return slider, label

    def _engine_fill_reverb(self) -> None:
        self.engine_reverb.clear()
        self.engine_reverb.addItem("None", "none")
        for entry in self.sound_service.reverb_entries():
            self.engine_reverb.addItem(entry.name, entry.id)

    def _build_engine_profile_options(self, form: QFormLayout) -> None:
        """Per-profile engine mode and tuning (sample memory: not yet)."""
        self.engine_mode = SafeComboBox()
        self.engine_mode.setObjectName("engine-mode")
        modes = selectable_modes()
        for label, value in _MODE_LABELS:
            if value in modes:
                self.engine_mode.addItem(label, value)
        form.addRow("Simulation:", self.engine_mode)

        self.engine_tuning = SafeDoubleSpinBox()
        self.engine_tuning.setObjectName("engine-tuning")
        self.engine_tuning.setRange(MIN_TUNING_A4, MAX_TUNING_A4)
        self.engine_tuning.setDecimals(1)
        self.engine_tuning.setSuffix(" Hz")
        self.engine_tuning.setKeyboardTracking(False)
        self.engine_tuning.setValue(DEFAULT_TUNING_A4)
        form.addRow("Tuning (A4):", self.engine_tuning)

        self.engine_temperament = SafeComboBox()
        self.engine_temperament.setObjectName("engine-temperament")
        for label, value in _TEMPERAMENT_LABELS:
            self.engine_temperament.addItem(label, value)
        form.addRow("Temperament:", self.engine_temperament)

        self._sample_dialog = None
        self._sample_job: int | None = None
        self._sample_job_finished = False
        self._sample_timer = QTimer(self)
        self._sample_timer.setSingleShot(True)
        self._sample_timer.setInterval(self.SAMPLE_DIALOG_DELAY_MS)
        self._sample_timer.timeout.connect(self._sample_dialog_open)
        if edition.SAMPLER:
            self._build_engine_samples(form)

    def _build_engine_samples(self, form: QFormLayout) -> None:
        self.engine_sample_bits = SafeComboBox()
        self.engine_sample_bits.setObjectName("engine-sample-bits")
        for bits in SAMPLE_BITS:
            self.engine_sample_bits.addItem(f"{bits} bit", bits)
        form.addRow("Sample memory:", self.engine_sample_bits)

        self.engine_sample_bits.setToolTip("Changing it reloads every sample.")
        self.engine_sample_bits.currentIndexChanged.connect(
            lambda _i: self._engine_apply(
                sample_bits=int(self.engine_sample_bits.currentData())))

        self.engine_samples = QLabel()
        self.engine_samples.setObjectName("engine-samples")
        self.engine_load_samples = QPushButton("Load samples")
        self.engine_load_samples.setObjectName("engine-load-samples")
        self.engine_load_samples.clicked.connect(
            lambda: self.sound_service.reload_samples())
        samples_row = QHBoxLayout()
        samples_row.addWidget(self.engine_samples, 1)
        samples_row.addWidget(self.engine_load_samples)
        form.addRow("Samples:", samples_row)
        self._sample_update()

    def _render_engine_reverb(self) -> None:
        """Sync the room and levels from the profile; a room the bank no
        longer has shows as None (the stored id is kept) with a message."""
        state = self.organ_service.state
        widgets = (self.engine_reverb, self.engine_reverb_dry, self.engine_reverb_room,
                   self.engine_reverb_width)
        for widget in widgets:
            widget.blockSignals(True)
        try:
            self._engine_fill_reverb()
            index = self.engine_reverb.findData(state.reverb_id)
            if index < 0:
                self.statusBar().showMessage(
                    f'Reverb "{state.reverb_id}" is not available; playing without reverb.',
                    8000)
            self.engine_reverb.setCurrentIndex(max(index, 0))
            self.engine_reverb_dry.setValue(state.reverb_dry)
            self.engine_reverb_room.setValue(state.reverb_room)
            self.engine_reverb_width.setValue(state.reverb_width)
        finally:
            for widget in widgets:
                widget.blockSignals(False)
                widget.setEnabled(not state.locked)
        self._engine_reverb_labels()

    def _render_engine_profile_options(self, settings) -> None:
        state = self.organ_service.state
        widgets = (self.engine_mode, self.engine_tuning, self.engine_temperament)
        for widget in widgets:
            widget.blockSignals(True)
        try:
            self._engine_enable_items(
                self.engine_temperament,
                SELECTABLE_TEMPERAMENTS[state.engine_mode], _SAMPLED_ONLY)
            # -1 (nothing chosen): the stored mode is not in this edition.
            self.engine_mode.setCurrentIndex(
                self.engine_mode.findData(state.engine_mode))
            self.engine_tuning.setValue(state.tuning_a4)
            self.engine_temperament.setCurrentIndex(
                max(self.engine_temperament.findData(state.temperament), 0))
        finally:
            for widget in widgets:
                widget.blockSignals(False)
        if not edition.SAMPLER:
            return
        self.engine_sample_bits.blockSignals(True)
        self.engine_sample_bits.setCurrentIndex(
            max(self.engine_sample_bits.findData(settings.sample_bits), 0))
        self.engine_sample_bits.blockSignals(False)
        self._sample_update()

    # ---- samples (Sampler mode) ------------------------------------------
    def _sample_update(self) -> None:
        if not edition.SAMPLER:
            return
        sampler = self.sound_service.engine_mode == "sampler"
        self.engine_samples.setVisible(sampler)
        self.engine_load_samples.setVisible(sampler)
        if not sampler:
            return
        loaded, locked, warning = self.sound_service.sampler_memory
        text = f"{loaded / 2 ** 30:.1f} GB in RAM, " + (
            "locked" if locked else "not locked")
        bad = loaded > 0 and not locked
        self.engine_samples.setText(text)
        self.engine_samples.setProperty("state", "warning" if bad else "ok")
        self.engine_samples.setToolTip(warning or "")
        style = self.engine_samples.style()
        style.unpolish(self.engine_samples)
        style.polish(self.engine_samples)

    def _sample_progress(self, progress) -> None:
        if progress.job != self._sample_job:
            self._sample_job = progress.job
            self._sample_job_finished = False
            if self._sample_dialog is not None:
                self._sample_dialog.reset()
            self._sample_timer.start()
        if self._sample_dialog is not None:
            self._sample_dialog.set_progress(progress)
        self._sample_last = progress

    def _sample_ensure_dialog(self):
        if self._sample_dialog is None:
            from organizer.ui.dialogs.sample_load_dialog import SampleLoadDialog
            dialog = SampleLoadDialog(self)
            dialog.load_cancel_button.clicked.connect(
                lambda: self.sound_service.cancel_load())
            self._sample_dialog = dialog
        return self._sample_dialog

    def _sample_dialog_open(self) -> None:
        if self._sample_job_finished:
            return
        dialog = self._sample_ensure_dialog()
        last = getattr(self, "_sample_last", None)
        if last is not None:
            dialog.set_progress(last)
        dialog.show()
        dialog.raise_()

    def _sample_finished(self, finished) -> None:
        self._sample_timer.stop()
        self._sample_job_finished = True
        if finished.status in ("ok", "cancelled"):
            if self._sample_dialog is not None:
                self._sample_dialog.show_result(finished)
            return
        dialog = self._sample_ensure_dialog()
        dialog.show_result(finished)
        dialog.show()
        dialog.raise_()

    @staticmethod
    def _engine_enable_items(combo: QComboBox, selectable, tooltip: str) -> None:
        """Grey out the items not in ``selectable`` (still shown if current)."""
        for index in range(combo.count()):
            enabled = combo.itemData(index) in selectable
            combo.model().item(index).setEnabled(enabled)
            combo.setItemData(index, None if enabled else tooltip,
                              Qt.ItemDataRole.ToolTipRole)

    def _connect_engine(self) -> None:
        if self.engine_section is None:
            return
        service = self.sound_service
        service.status_changed.connect(self._engine_status_changed)
        service.stage_changed.connect(self._engine_stage_changed)
        service.error_occurred.connect(self._engine_error)
        service.stats_changed.connect(self._engine_stats_changed)
        service.limiter_changed.connect(self._engine_limiter_changed)
        service.auto_volume_finished.connect(self._engine_auto_volume_finished)
        service.analysis.connect(self._engine_analysis)
        service.status_changed.connect(self._engine_clear_output)
        self._engine_watch()        # the tab may have been shown already
        service.load_progress.connect(self._sample_progress)
        service.load_finished.connect(self._sample_finished)
        service.sampler_status_changed.connect(self._sample_update)

    # ---- render (sync widgets from settings) -----------------------------
    def _render_engine(self) -> None:
        if self.engine_section is None:
            return
        self._engine_flush()  # widgets must not revert a pending edit
        self._engine_flush_tuning()
        settings = self.sound_service.settings
        self._render_engine_profile_options(settings)
        self._render_engine_reverb()
        widgets = (
            self.engine_driver, self.engine_device, self.engine_buffer,
            self.engine_rate, self.engine_polyphony, self.engine_volume,
        )
        for widget in widgets:
            widget.blockSignals(True)
        try:
            self.engine_driver.setCurrentIndex(
                max(self.engine_driver.findData(settings.driver), 0))
            self._engine_fill_devices()
            self._engine_select_device(settings.device)
            self.engine_buffer.setValue(settings.buffer_size)
            index = self.engine_rate.findData(settings.sample_rate)
            self.engine_rate.setCurrentIndex(max(index, 0))
            self.engine_polyphony.setValue(settings.max_polyphony)
            self.engine_volume.setValue(_volume_position(settings.master_volume))
        finally:
            for widget in widgets:
                widget.blockSignals(False)
        self._engine_volume_label_update()
        self._render_engine_setting_sliders(settings)
        self._engine_show_status(self._engine_last_status)

    def _engine_select_device(self, device: str | None) -> None:
        """Select ``device``; an unlisted saved device is kept as an item.

        A bare saved name (settings from before devices were named
        ``"<name>, <host API>"``) shows as its first listed match, which is
        also what the engine opens for it; it is saved in the new form once
        the user picks a device."""
        from organizer.ui.sound_part import migrate_device_name

        combo = self.engine_device
        if device is None:
            combo.setCurrentIndex(0)
            return
        listed = [combo.itemData(i) for i in range(1, combo.count())]
        device = migrate_device_name(device, [d for d in listed if d])
        index = combo.findData(device)
        if index < 0:
            combo.addItem(device, device)
            index = combo.count() - 1
        combo.setCurrentIndex(index)

    def _engine_tab_shown(self) -> None:
        if not self._engine_devices_listed:
            self._engine_list_devices()

    def _engine_list_devices(self) -> None:
        self._engine_devices_listed = True
        try:
            names = list(self._device_lister())
        except Exception:  # noqa: BLE001 - no audio stack: default only
            names = []
        self._engine_all_devices = names
        combo = self.engine_device
        combo.blockSignals(True)
        try:
            self._engine_fill_devices()
            self._engine_select_device(self.sound_service.settings.device)
        finally:
            combo.blockSignals(False)

    def _engine_fill_devices(self) -> None:
        """List the devices the selected driver can use (signals: caller)."""
        from organizer.ui.sound_part import filter_devices

        combo = self.engine_device
        combo.clear()
        combo.addItem(DEFAULT_DEVICE, None)
        for name in filter_devices(self._engine_all_devices,
                                   self.engine_driver.currentData()):
            combo.addItem(name, name)

    def _engine_driver_changed(self, _index: int) -> None:
        from organizer.ui.sound_part import device_for_driver

        driver = self.engine_driver.currentData()
        current = self.engine_device.currentData()
        device = device_for_driver(current, self._engine_all_devices, driver)
        self.engine_device.blockSignals(True)
        try:
            self._engine_fill_devices()
            self._engine_select_device(device)
        finally:
            self.engine_device.blockSignals(False)
        self._engine_defer(driver=driver, device=device)

    # ---- widget -> settings ----------------------------------------------
    def _engine_apply(self, **changes) -> None:
        current = self.sound_service.settings
        updated = replace(current, **changes)
        if updated != current:
            self.sound_service.apply_settings(updated)

    def _engine_defer(self, **changes) -> None:
        """Restart-class edit: apply once the widgets have been quiet."""
        self._engine_pending.update(changes)
        self._engine_debounce.start()

    def _engine_flush(self) -> None:
        """Apply a pending restart-class edit now (timer, render, close)."""
        if self.engine_section is None:
            return
        self._engine_debounce.stop()
        pending, self._engine_pending = self._engine_pending, {}
        if pending:
            self._engine_apply(**pending)

    def _engine_build_output(self, form: QFormLayout) -> None:
        """The L/R meter and the spectrum; analysed only while in view."""
        box = VisibilityBox()
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        self.engine_meter = StereoMeter()
        self.engine_meter.setObjectName("engine-meter")
        self.engine_spectrum = SpectrumView()
        self.engine_spectrum.setObjectName("engine-spectrum")
        self.engine_spectrum_wet = QCheckBox("Wet (reverb)")
        self.engine_spectrum_wet.setObjectName("engine-spectrum-wet")
        for widget in (self.engine_meter, self.engine_spectrum, self.engine_spectrum_wet):
            layout.addWidget(widget)
        form.addRow("Output:", box)
        self._engine_output_visible = False
        box.visibility_changed.connect(self._engine_output_shown)
        self.engine_spectrum_wet.toggled.connect(lambda _on: self._engine_watch())

    def _engine_output_shown(self, visible: bool) -> None:
        self._engine_output_visible = visible
        self._engine_watch()

    def _engine_watch(self) -> None:
        service = getattr(self, "sound_service", None)
        if service is not None:
            service.watch_analysis(
                self._engine_output_visible, self.engine_spectrum_wet.isChecked())

    def _engine_analysis(self, message) -> None:
        wet = message.wet if self.engine_spectrum_wet.isChecked() else ()
        self.engine_spectrum.set_data(message.dry, wet)
        self.engine_meter.set_levels(message.left, message.right)

    def _engine_clear_output(self, status: str) -> None:
        if status != "running":
            self.engine_spectrum.clear()
            self.engine_meter.clear()

    def _engine_update_curve(self) -> None:
        settings = self.sound_service.settings
        cut = self.engine_treble_cut.value() / 2
        if self.organ_service.state.engine_mode == "sampler":
            cut = 0.0
        self.engine_spectrum.set_filter(
            round(1000 * 10 ** (self.engine_treble_hz.value() / 100)), cut,
            settings.sample_rate)

    def _engine_setting_slider(self, form: QFormLayout, title: str, name: str, span,
                               field: str, *, to_setting, to_position, text, live: bool = True):
        """A slider for one sound setting: saved on release; ``live`` is also
        heard while dragging."""
        row = QHBoxLayout()
        slider = SafeSlider(Qt.Orientation.Horizontal)
        slider.setObjectName(name)
        slider.setRange(*span)
        label = QLabel()
        label.setObjectName(f"{name}-value")
        label.setMinimumWidth(90)
        row.addWidget(slider, 1)
        row.addWidget(label)
        form.addRow(title, row)

        def value():
            return to_setting(slider.value())

        def changed(_position: int) -> None:
            label.setText(text(value()))
            if field.startswith("treble"):
                self._engine_update_curve()
            if not slider.isSliderDown():
                self._engine_apply(**{field: value()})
            elif live:
                self.sound_service.preview_settings(
                    replace(self.sound_service.settings, **{field: value()}))

        slider.valueChanged.connect(changed)
        slider.sliderReleased.connect(lambda: self._engine_apply(**{field: value()}))
        self._engine_setting_sliders.append((slider, label, field, to_position, to_setting, text))
        return slider

    def _render_engine_setting_sliders(self, settings) -> None:
        for slider, label, field, to_position, to_setting, text in self._engine_setting_sliders:
            if slider.isSliderDown():
                continue
            slider.blockSignals(True)
            slider.setValue(to_position(getattr(settings, field)))
            slider.blockSignals(False)
            label.setText(text(to_setting(slider.value())))
        self._engine_update_curve()

    def _engine_master(self) -> float:
        position = self.engine_volume.value()
        return 0.0 if position <= _VOLUME_MUTE else 10.0 ** (position / 40)

    def _engine_volume_changed(self, value: int) -> None:
        self._engine_volume_label_update()
        if not self.engine_volume.isSliderDown():  # drag applies on release
            self._engine_apply(master_volume=self._engine_master())

    def _engine_volume_released(self) -> None:
        self._engine_apply(master_volume=self._engine_master())

    def _engine_volume_label_update(self) -> None:
        position = self.engine_volume.value()
        self.engine_volume_label.setText(
            "Mute" if position <= _VOLUME_MUTE else f"{position / 2:.1f} dB")

    def _engine_auto_volume_clicked(self) -> None:
        service = self.sound_service
        if service.measuring_volume:
            service.cancel_auto_volume()
            return
        self._engine_flush()
        if service.start_auto_volume():
            self.engine_auto_volume.setText("Stop measuring")
        else:
            self.statusBar().showMessage(
                "Auto volume needs the built-in sound engine to be running", 5000)

    def _engine_auto_volume_finished(self, master) -> None:
        self.engine_auto_volume.setText("Auto volume")
        self.engine_volume.blockSignals(True)
        self.engine_volume.setValue(
            _volume_position(self.sound_service.settings.master_volume))
        self.engine_volume.blockSignals(False)
        self._engine_volume_label_update()
        self.statusBar().showMessage(
            "Auto volume: master unchanged" if master is None
            else f"Auto volume: master set to {self.engine_volume_label.text()}", 5000)

    # ---- reverb ------------------------------------------------------------
    def _engine_reverb_labels(self) -> None:
        self.engine_reverb_dry_label.setText(f"{self.engine_reverb_dry.value()}%")
        self.engine_reverb_room_label.setText(f"{self.engine_reverb_room.value()}%")
        self.engine_reverb_width_label.setText(f"{self.engine_reverb_width.value()}%")

    def _engine_reverb_changed(self, _index: int) -> None:
        self._engine_reverb_apply()

    def _engine_reverb_slider_moved(self, _value: int) -> None:
        self._engine_reverb_labels()
        if not (self.engine_reverb_dry.isSliderDown()
                or self.engine_reverb_room.isSliderDown()
                or self.engine_reverb_width.isSliderDown()):  # drag applies on release
            self._engine_reverb_apply()

    def _engine_reverb_apply(self) -> None:
        reverb_id = self.engine_reverb.currentData() or "none"
        dry, room = self.engine_reverb_dry.value(), self.engine_reverb_room.value()
        width = self.engine_reverb_width.value()
        self._perform(lambda: self.organ_service.set_reverb(reverb_id, dry, room, width))
        self.sound_service.sync_reverb()

    # ---- widget -> profile -----------------------------------------------
    def _engine_mode_changed(self, _index: int) -> None:
        mode = self.engine_mode.currentData()
        if mode is None:
            return
        # Turning on has its own popup; turning off waits for the process to end.
        message = "Stopping the sound engine..." if mode == "off" else "Changing mode..."
        with busy(self, message):
            self._perform(lambda: self.organ_service.set_engine_mode(mode))
            self._engine_replace_unselectable_temperament()
            self.sound_service.sync_registry()
            # Register availability depends on whether this app plays.
            self._refresh(Panel.CRESCENDO, Panel.GENERALS, Panel.ENGINE,
                          Panel.VOICES)

    def _engine_replace_unselectable_temperament(self) -> None:
        """After a mode change only: a stored one stays shown on profile load."""
        self._engine_flush_tuning()
        state = self.organ_service.state
        if state.temperament not in SELECTABLE_TEMPERAMENTS[state.engine_mode]:
            self._engine_set_tuning(state.tuning_a4, DEFAULT_TEMPERAMENT)

    def _engine_temperament_changed(self, _index: int) -> None:
        temperament = self.engine_temperament.currentData()
        self._engine_flush_tuning()
        self._engine_set_tuning(self.organ_service.state.tuning_a4, temperament)

    def _engine_tuning_edited(self, _value: float) -> None:
        self._engine_tuning_pending = (self.organ_service.active_profile_id,)
        self._engine_tuning_debounce.start()

    def _engine_flush_tuning(self) -> None:
        """Apply a pending A4 edit now (timer, render, close). An edit made
        in a profile that is no longer the active one is dropped."""
        if self.engine_section is None:
            return
        self._engine_tuning_debounce.stop()
        pending, self._engine_tuning_pending = self._engine_tuning_pending, None
        if pending == (self.organ_service.active_profile_id,):
            self._engine_set_tuning(
                self.engine_tuning.value(), self.organ_service.state.temperament)

    def _engine_set_tuning(self, a4: float, temperament: str) -> None:
        self._perform(lambda: self.organ_service.set_tuning(a4, temperament))
        self.sound_service.sync_tuning()

    # ---- service -> widgets ----------------------------------------------
    def _engine_show_status(self, status: str) -> None:
        text = _STATUS_TEXT.get(status, status)
        if status == "error" and self._engine_error_text:
            text = f"Error: {self._engine_error_text}"
        if self.sound_service.engine_mode == "off":
            text = "Off for this profile"
            stored = self.organ_service.state.engine_mode
            if stored not in selectable_modes():
                text = _ABSENT_MODE.get(stored, text)
        self.engine_status.setText(text)
        self.engine_status.setProperty("state", status)
        style = self.engine_status.style()
        style.unpolish(self.engine_status)
        style.polish(self.engine_status)
        if status != "running":
            self.engine_stats.setText("-")

    def _engine_status_changed(self, status: str) -> None:
        self._engine_last_status = status
        if status == "starting":
            self._engine_error_text = ""
        self._engine_show_status(status)
        if status == "starting":
            self._engine_open_dialog()
        elif status in ("running", "stopped"):
            self._engine_close_dialog()
        elif status == "error" and self._engine_error_text:
            # Normally the text arrives next via ``error_occurred``, which
            # shows it; never flash a placeholder in between.
            dialog = self._engine_visible_dialog()
            if dialog is not None:
                dialog.show_error(self._engine_error_text)

    def _engine_stage_changed(self, text: str, fraction: float) -> None:
        dialog = self._engine_visible_dialog()
        if dialog is not None:
            dialog.set_stage(text, fraction)

    def _engine_error(self, message: str) -> None:
        self._engine_error_text = message
        # ``error_occurred`` follows ``status_changed("error")``.
        if self._engine_last_status == "error":
            self._engine_show_status("error")
            dialog = self._engine_visible_dialog()
            if dialog is not None:
                dialog.show_error(message)

    def _engine_stats_changed(self, active_pipes: int, underruns: int) -> None:
        self.engine_stats.setText(
            f"{active_pipes} pipes sounding, {underruns} underruns")

    def _engine_limiter_changed(self, active: bool) -> None:
        self.engine_limiter.setProperty("active", "true" if active else "false")
        style = self.engine_limiter.style()
        style.unpolish(self.engine_limiter)
        style.polish(self.engine_limiter)

    # ---- startup dialog --------------------------------------------------
    def _engine_open_dialog(self) -> None:
        """A new start attempt: show the (reset) dialog, never blocking."""
        if self._engine_dialog is None:
            dialog = EngineStartupDialog(self)
            dialog.finished.connect(self._engine_dialog_finished)
            self._engine_dialog = dialog
        self._engine_dialog_dismissed = False
        self._engine_dialog.reset()
        self._engine_dialog.show()
        self._engine_dialog.raise_()
        paint_now()  # starting the process blocks the UI thread for a moment

    def _engine_visible_dialog(self) -> EngineStartupDialog | None:
        dialog = self._engine_dialog
        if dialog is None or self._engine_dialog_dismissed or not dialog.isVisible():
            return None
        return dialog

    def _engine_close_dialog(self) -> None:
        dialog = self._engine_dialog
        if dialog is not None and dialog.isVisible():
            self._engine_dialog_dismissed = True
            dialog.done(EngineStartupDialog.DialogCode.Accepted)

    def _engine_dialog_finished(self, _result: int) -> None:
        # Closed by the user (or by us): not reopened for this start attempt.
        self._engine_dialog_dismissed = True
