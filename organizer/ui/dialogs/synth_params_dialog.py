"""Live synth parameters of one voice: heard at once, also on held notes."""
from __future__ import annotations

import math
from collections.abc import Callable

import edition
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QGridLayout,
    QLabel,
    QPushButton,
    QSlider,
    QWidget,
)

from organizer.models.synth_fit import applied_overrides
from organizer.models.voice_types import footage_value, voice_label
from organizer.ui.dialogs.base_dialog import BaseDialog
from sound.synth import mixture
from sound.synth.params import PARAM_SPECS, resolved
from sound.synth.presets import effective_params, suggest
from organizer.ui.widgets.rank_editor import RankEditor

# name -> (minimum, maximum, slider value -> parameter, parameter -> slider value, label text)
_SLIDERS: dict[str, tuple[int, int, Callable[[int], float], Callable[[float], int],
                          Callable[[float], str]]] = {
    "aggression": (0, 100, lambda v: v / 100, lambda x: round(x * 100), lambda x: f"{x * 100:.0f} %"),
    "brightness": (0, 100, lambda v: v / 100, lambda x: round(x * 100), lambda x: f"{x * 100:.0f} %"),
    "width": (0, 100, lambda v: v / 100, lambda x: round(x * 100), lambda x: f"{x * 100:.0f} %"),
    "volume_db": (-48, 12, lambda v: v / 2, lambda x: round(x * 2), lambda x: f"{x:+.1f} dB"),
    "noise": (0, 100, lambda v: v / 100, lambda x: round(x * 100), lambda x: f"{x * 100:.0f} %"),
    "attack": (-200, 200, lambda v: 2 ** (v / 100), lambda x: round(100 * math.log2(x)),
               lambda x: f"x{x:.2f}"),
    "release": (-200, 200, lambda v: 2 ** (v / 100), lambda x: round(100 * math.log2(x)),
                lambda x: f"x{x:.2f}"),
    "detune_cents": (-30, 30, float, round, lambda x: f"{x:+.0f} ct"),
    "quint": (0, 100, lambda v: v / 100, lambda x: round(x * 100), lambda x: f"{x * 100:.0f} %"),
    "nasal": (0, 100, lambda v: v / 100, lambda x: round(x * 100), lambda x: f"{x * 100:.0f} %"),
    "progression": (-100, 100, lambda v: v / 100, lambda x: round(x * 100), lambda x: f"{x * 100:+.0f} %"),
}
_MAIN = ("aggression", "brightness", "width", "volume_db")
_ADVANCED = ("noise", "attack", "release", "progression", "detune_cents", "quint", "nasal")


class SynthParamsDialog(BaseDialog):
    def __init__(self, voice, organ_service, sound_service, parent=None) -> None:
        super().__init__(f"Parameters: {voice_label(voice)}", parent, modal=False)
        self.voice_id = voice.voice_id
        self.voice = voice
        self._organ = organ_service
        self._sound = sound_service
        self._opening = dict(applied_overrides(voice))
        self._sliders: dict[str, QSlider] = {}
        self._labels: dict[str, QLabel] = {}
        self.ranks: RankEditor | None = None

        found = suggest(voice.name, voice.voice_type.value, None)
        self.from_name = QLabel()
        self.from_name.setObjectName("synth-from-name")
        if found:
            self.from_name.setText("From name: " + ", ".join(filter(None, (found.family, found.suffix))))
        self.content_layout.addWidget(self.from_name)
        self.from_name.setVisible(found is not None)
        self.fitted = QLabel()
        self.fitted.setObjectName("synth-fitted")
        self.content_layout.addWidget(self.fitted)

        grid = QGridLayout()
        grid.setColumnStretch(1, 1)
        self.content_layout.addLayout(grid)
        row = 0
        for name in _MAIN:
            self._add_slider(grid, row, name)
            row += 1

        if voice.voice_type.value == "mixture":
            self.ranks = RankEditor()
            self.ranks.setEnabled(not organ_service.state.locked)
            self.ranks.ranks_edited.connect(
                lambda ranks: self._set_ranks(ranks, self._current().repeats))
            self.ranks.repeats_edited.connect(
                lambda repeats: self._set_ranks(self._current().ranks, repeats))
            self.ranks.reset_requested.connect(lambda: self._set_ranks((), None))
            self.content_layout.addWidget(self.ranks)

        self.advanced_toggle = QPushButton("Advanced")
        self.advanced_toggle.setObjectName("synth-advanced")
        self.advanced_toggle.setCheckable(True)
        self.content_layout.addWidget(self.advanced_toggle)
        self.advanced = QWidget()
        self.advanced.setObjectName("synth-advanced-section")
        advanced_grid = QGridLayout(self.advanced)
        advanced_grid.setContentsMargins(0, 0, 0, 0)
        advanced_grid.setColumnStretch(1, 1)
        row = 0
        for name in _ADVANCED:
            self._add_slider(advanced_grid, row, name)
            row += 1
        self.advanced.setVisible(False)
        self.content_layout.addWidget(self.advanced)
        self.advanced_toggle.toggled.connect(self.advanced.setVisible)

        self.reset_button = self.add_button("Reset to suggestion")
        self.reset_button.setObjectName("synth-reset")
        self.reset_button.clicked.connect(lambda: self._apply({}))
        self.revert_button = self.add_button("Revert")
        self.revert_button.setObjectName("synth-revert")
        self.revert_button.clicked.connect(lambda: self._apply(self._opening))
        self.add_button("Close", result=BaseDialog.DialogCode.Rejected, default=True)
        self.reload()

    def reload(self) -> None:
        """Show the voice as it is now; Revert returns to this (after a fit too)."""
        voice = self._current()
        self._opening = dict(applied_overrides(voice))
        fit = voice.fit if edition.FIT else None  # without it the fit is not played
        self.fitted.setText(f"Fitted to {fit.source}" if fit else "")
        self.fitted.setVisible(fit is not None)
        # Reset would drop the measured values and keep the correction; "Remove fit" undoes both.
        self.reset_button.setEnabled(fit is None)
        self._load(self._opening)

    # -- building --------------------------------------------------------
    def _add_slider(self, grid: QGridLayout, row: int, name: str) -> None:
        low, high, _to_param, _to_slider, _text = _SLIDERS[name]
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setObjectName(f"synth-{name.removesuffix('_db')}")
        slider.setRange(low, high)
        label = QLabel()
        label.setMinimumWidth(64)
        slider.valueChanged.connect(lambda _v, n=name: self._changed(n))
        grid.addWidget(QLabel(PARAM_SPECS[name].label), row, 0)
        grid.addWidget(slider, row, 1)
        grid.addWidget(label, row, 2)
        self._sliders[name] = slider
        self._labels[name] = label

    # -- values ----------------------------------------------------------
    def _value(self, name: str) -> float:
        return _SLIDERS[name][2](self._sliders[name].value())

    def _current(self):
        """The voice as the state holds it now: loading a config or a profile replaces the objects."""
        return self._organ.state.voices.get(self.voice_id, self.voice)

    def _load(self, overrides) -> None:
        """Show what the voice sounds like with ``overrides``, without sending anything."""
        voice = self._current()
        full = resolved(effective_params(voice.name, voice.voice_type.value, None, overrides))
        for name, slider in self._sliders.items():
            slider.blockSignals(True)
            slider.setValue(_SLIDERS[name][3](full[name]))
            slider.blockSignals(False)
        self._show_ranks()
        self._update_labels()

    def _show_ranks(self) -> None:
        """The ranks as they are played: hand set, or the ones the name gives."""
        if self.ranks is None:
            return
        voice = self._current()
        params = effective_params(voice.name, "mixture", None, applied_overrides(voice))
        ranks = voice.ranks or mixture.default_ranks(
            voice.name, footage_value(voice.footage),
            int(params.get("choruses", 0)) or None)
        repeats = (mixture.default_repeats(voice.name) if voice.repeats is None
                   else voice.repeats)
        self.ranks.set_ranks(ranks, repeats)

    def _set_ranks(self, ranks, repeats) -> None:
        self._organ.set_voice_ranks(self.voice_id, ranks, repeats)
        self._sound.sync_structure()
        self._show_ranks()

    def _update_labels(self) -> None:
        for name, slider in self._sliders.items():
            self._labels[name].setText(_SLIDERS[name][4](_SLIDERS[name][2](slider.value())))

    def _changed(self, name: str) -> None:
        """Store the one parameter that was touched; the rest keep following the name."""
        self._update_labels()
        self._commit({**applied_overrides(self._current()), name: self._value(name)})

    def _apply(self, overrides) -> None:
        self._load(overrides)
        self._commit(dict(overrides))

    def _commit(self, overrides: dict[str, float]) -> None:
        self._organ.set_voice_synth(self.voice_id, overrides)
        self._sound.sync_structure()
