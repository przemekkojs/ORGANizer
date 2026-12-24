"""Live Tremolo rate and depth of one keyboard: heard while dragging."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QLabel, QSlider

from organizer.ui.dialogs.base_dialog import BaseDialog
from sound.expression import DEFAULT_TREMOLO

# The sliders' own units: the rate in tenths of a Hz, the depth in cents.
_RATE_RANGE = (5, 150)
_DEPTH_RANGE = (1, 100)


class TremoloParamsDialog(BaseDialog):
    def __init__(self, keyboard, organ_service, sound_service, parent=None) -> None:
        super().__init__(f"Tremolo: {keyboard.name}", parent, modal=False)
        self.keyboard_id = keyboard.object_id
        self._organ = organ_service
        self._sound = sound_service
        organ_service.tremolo_enabled(self.keyboard_id)  # makes sure it exists
        # The object the dialog opened on: a loaded state has another one.
        self.tremolo = organ_service.state.tremolos[self.keyboard_id]

        grid = QGridLayout()
        grid.setColumnStretch(1, 1)
        self.content_layout.addLayout(grid)
        self.rate, self._rate_label = self._add_slider(
            grid, 0, "Rate", "tremolo-rate", _RATE_RANGE)
        self.depth, self._depth_label = self._add_slider(
            grid, 1, "Depth", "tremolo-depth", _DEPTH_RANGE)
        self._load()
        self.rate.valueChanged.connect(self._rate_changed)
        self.depth.valueChanged.connect(self._depth_changed)

        reset = self.add_button("Reset")
        reset.setObjectName("tremolo-reset")
        reset.clicked.connect(self._reset)
        self.add_button("Close", result=BaseDialog.DialogCode.Rejected, default=True)

    @property
    def stale(self) -> bool:
        """The keyboard is gone, or another state was loaded."""
        return self._organ.state.tremolos.get(self.keyboard_id) is not self.tremolo

    def _add_slider(self, grid, row, text, name, limits):
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setObjectName(name)
        slider.setRange(*limits)
        label = QLabel()
        label.setMinimumWidth(64)
        grid.addWidget(QLabel(text), row, 0)
        grid.addWidget(slider, row, 1)
        grid.addWidget(label, row, 2)
        return slider, label

    def _load(self) -> None:
        """Show the stored values (or the defaults) without writing them back:
        an imported rate may lie between the slider's steps."""
        rate = self.tremolo.rate_hz
        depth = self.tremolo.depth_cents
        for slider, value in (
            (self.rate, round((DEFAULT_TREMOLO.rate_hz if rate is None else rate) * 10)),
            (self.depth, round(DEFAULT_TREMOLO.pitch_cents if depth is None else depth)),
        ):
            slider.blockSignals(True)
            slider.setValue(value)
            slider.blockSignals(False)
        self._update_labels()

    def _update_labels(self) -> None:
        self._rate_label.setText(f"{self.rate.value() / 10:.1f} Hz")
        self._depth_label.setText(f"{self.depth.value()} ct")

    def _rate_changed(self, value: int) -> None:
        self._update_labels()
        if not self.stale:
            self._organ.set_tremolo_rate(self.keyboard_id, value / 10)
            self._sound.sync_modulation()

    def _depth_changed(self, value: int) -> None:
        self._update_labels()
        if not self.stale:
            self._organ.set_tremolo_depth(self.keyboard_id, float(value))
            self._sound.sync_modulation()

    def _reset(self) -> None:
        if self.stale:
            return
        self._organ.set_tremolo_rate(self.keyboard_id, None)
        self._organ.set_tremolo_depth(self.keyboard_id, None)
        self._load()
        self._sound.sync_modulation()
