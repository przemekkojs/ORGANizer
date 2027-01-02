"""The "Harmonizer" tab and its two Console buttons. Widgets are built once and
synced from the profile by `_sync_harmonizer` after every change."""
from __future__ import annotations

import shiboken6
from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from organizer.models.harmonizer_settings import (
    MODES,
    PHRASE_CONTROL_ID,
    harmonizer_controls,
)
from organizer.ui.widgets.safe_inputs import SafeComboBox

_KEYS = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")


class HarmonizerPanel:
    def _build_harmonizer_section(self) -> None:
        self.harmonizer_section = box = QWidget()
        outer = QVBoxLayout(box)
        form = QFormLayout()
        outer.addLayout(form)
        self.harmonizer_enabled = QCheckBox("Enabled")
        self.harmonizer_enabled.setObjectName("harmonizer-enabled")
        self.harmonizer_enabled.toggled.connect(self._harmonizer_switched)
        form.addRow(self.harmonizer_enabled)
        self.harmonizer_problem = QLabel()
        self.harmonizer_problem.setObjectName("harmonizer-problem")
        form.addRow(self.harmonizer_problem)
        self._harmonizer_combos = {}
        for field, label in (("solo", "Solo:"), ("chords", "Chords:"), ("bass", "Bass:")):
            combo = self._harmonizer_combo(form, label, f"harmonizer-{field}")
            combo.currentIndexChanged.connect(
                lambda _index, field=field, combo=combo:
                    self._harmonizer_set(**{field: combo.currentData()}))
            self._harmonizer_combos[field] = combo
        self.harmonizer_key = self._harmonizer_combo(form, "Key:", "harmonizer-key")
        self.harmonizer_key.addItems(_KEYS)
        self.harmonizer_key.currentIndexChanged.connect(
            lambda index: self._harmonizer_set(tonic=index))
        self.harmonizer_mode = self._harmonizer_combo(form, "Mode:", "harmonizer-mode")
        self.harmonizer_mode.addItems(MODES)
        self.harmonizer_mode.currentIndexChanged.connect(
            lambda index: self._harmonizer_set(mode=MODES[index]))
        row = QHBoxLayout()
        row.addWidget(self._harmonizer_phrase_button("harmonizer-phrase"))
        assign = QPushButton("Assign MIDI...")
        assign.setObjectName("harmonizer-assign")
        assign.clicked.connect(
            lambda _checked=False: self._open_midi_assignment(
                PHRASE_CONTROL_ID, harmonizer_controls()[PHRASE_CONTROL_ID]))
        row.addWidget(assign)
        row.addStretch(1)
        outer.addLayout(row)
        outer.addStretch(1)

    @staticmethod
    def _harmonizer_combo(form: QFormLayout, label: str, name: str) -> SafeComboBox:
        combo = SafeComboBox()
        combo.setObjectName(name)
        form.addRow(label, combo)
        return combo

    def _harmonizer_phrase_button(self, name: str) -> QPushButton:
        button = QPushButton("End of phrase")
        button.setObjectName(name)
        button.clicked.connect(
            lambda _checked=False: self.midi_service.accompaniment.end_phrase())
        self._make_midi_assignable(
            button, PHRASE_CONTROL_ID, harmonizer_controls()[PHRASE_CONTROL_ID])
        return button

    def _console_build_harmonizer(self) -> QWidget:
        """A row of its own (the aids row is full), shown once it is set up."""
        if getattr(self, "harmonizer_section", None) is None:
            return None
        row = QWidget()
        row.setObjectName("console-harmonizer-row")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addStretch(1)
        button = QPushButton("Harmonizer")
        button.setObjectName("console-harmonizer")
        button.setCheckable(True)
        button.clicked.connect(self._harmonizer_switched)
        layout.addWidget(button)
        layout.addWidget(self._harmonizer_phrase_button("console-harmonizer-phrase"))
        problem = self.midi_service.accompaniment.problem()
        layout.addStretch(1)
        self._console_harmonizer_button = button
        button.setEnabled(problem is None)
        button.setChecked(self.midi_service.accompaniment.enabled)
        button.setToolTip(problem or "")
        # Hidden only: showing a parentless row would open it as a window.
        if problem is not None:
            row.hide()
        return row

    def _harmonizer_set(self, **changes) -> None:
        self.organ_service.set_harmonizer(**changes)
        self.midi_service.accompaniment.sync()
        self._sync_harmonizer_switches()

    def _harmonizer_switched(self, on: bool) -> None:
        self.midi_service.accompaniment.set_enabled(on)
        self._sync_harmonizer_switches()

    def _sync_harmonizer(self) -> None:
        """Keyboards, settings and switches, as the profile has them now."""
        if getattr(self, "harmonizer_section", None) is None:
            return
        self.midi_service.accompaniment.sync()
        state = self.organ_service.state
        settings = state.harmonizer
        for field, combo in self._harmonizer_combos.items():
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("(none)", "")
            for keyboard in state.keyboards:
                combo.addItem(keyboard.name, keyboard.object_id)
            combo.setCurrentIndex(max(0, combo.findData(getattr(settings, field))))
            combo.blockSignals(False)
        for combo, index in ((self.harmonizer_key, settings.tonic),
                             (self.harmonizer_mode, MODES.index(settings.mode))):
            combo.blockSignals(True)
            combo.setCurrentIndex(index)
            combo.blockSignals(False)
        self._sync_harmonizer_switches()

    def _sync_harmonizer_switches(self) -> None:
        accompaniment = self.midi_service.accompaniment
        problem = accompaniment.problem()
        switches = [self.harmonizer_enabled]
        console = getattr(self, "_console_harmonizer_button", None)
        if console is not None and shiboken6.isValid(console):
            switches.append(console)
            row = console.parentWidget()
            if row.parentWidget() is not None:
                row.setVisible(problem is None)
        for switch in switches:
            switch.blockSignals(True)
            switch.setEnabled(problem is None)
            switch.setChecked(accompaniment.enabled)
            switch.blockSignals(False)
        self.harmonizer_problem.setText(problem or "")
