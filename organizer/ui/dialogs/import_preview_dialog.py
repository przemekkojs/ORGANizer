"""Editable preview of the voices to import, with estimates and profile limits."""
from __future__ import annotations

import shutil
from pathlib import Path

import psutil
import edition
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QPushButton, QRadioButton, QTableWidget, QTableWidgetItem, QWidget)

from organizer.models.voice_types import VoiceType
from organizer.services import import_rules as rules
from organizer.ui.dialogs.base_dialog import BaseDialog
from organizer.ui.theming.manager import current_theme_manager
from voicelib import features
from voicelib.worker_protocol import PreviewSummary
from organizer.ui.widgets.safe_inputs import SafeComboBox

COLUMNS = ("", "Name", "Type", "Footage", "Anches", "Keyboard", "Keys", "Extend compass",
           "RAM", "Problems")
_SEL, _NAME, _TYPE, _FOOT, _ANCH, _KEYB, _KEYS, _EXT, _RAM, _PROB = range(10)
_MIB = 2 ** 20


def disk_free_bytes(path: Path) -> int:
    """Free space of the first existing parent of ``path``."""
    probe = Path(path).absolute()
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        return shutil.disk_usage(probe).free
    except OSError:
        return 0


def ram_total_bytes() -> int:
    return int(psutil.virtual_memory().total)


def _compass() -> bool:
    return edition.SAMPLER and features.COMPASS_EXTENSION


class ImportPreviewDialog(BaseDialog):
    def __init__(self, session, summary: PreviewSummary, purpose: str, library_root: Path,
                 sample_bits: int, parent: QWidget | None = None, *,
                 memory_limit_percent: int = 75) -> None:
        super().__init__("Import preview", parent)
        self.setMinimumWidth(900)
        self._session = session
        self._purpose = purpose
        self._library_root = Path(library_root)
        self._bits = sample_bits
        self._limit = memory_limit_percent
        self._summary = summary
        self._edits = rules.initial_edits(summary)
        self._invalid: set[int] = set()
        self._building = False
        self._loading = False
        self._preview_request: int | None = None
        self._totals = (summary.disk_bytes, summary.ram_16, summary.ram_24, 0, 0)
        self._rows: list[int] = []

        self.header = QLabel("", self.surface)
        self.header.setObjectName("dialog-message")
        self.perspective_combo = SafeComboBox(self.surface)
        self.perspective_combo.setObjectName("import-perspective")
        top = QHBoxLayout()
        top.addWidget(self.header, 1)
        top.addWidget(QLabel("Microphones:", self.surface))
        top.addWidget(self.perspective_combo)
        self.content_layout.addLayout(top)

        self.tuning_label = QLabel("", self.surface)
        self.tuning_label.setObjectName("import-tuning")
        self.content_layout.addWidget(self.tuning_label)

        buttons = QHBoxLayout()
        self.select_all_button = QPushButton("Select all", self.surface)
        self.select_none_button = QPushButton("Select none", self.surface)
        self.hide_noise_button = QPushButton("Hide noise", self.surface)
        self.hide_noise_button.setCheckable(True)
        for button in (self.select_all_button, self.select_none_button,
                       self.hide_noise_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        self.content_layout.addLayout(buttons)

        self.table = QTableWidget(0, len(COLUMNS), self.surface)
        self.table.setObjectName("import-voices")
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.setColumnHidden(_EXT, not edition.SAMPLER)
        self.table.verticalHeader().hide()
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setMinimumHeight(260)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.content_layout.addWidget(self.table, 1)

        self.problems_list = QListWidget(self.surface)
        self.problems_list.setObjectName("import-problems")
        self.problems_list.setMaximumHeight(80)
        self.content_layout.addWidget(self.problems_list)

        self.totals_label = QLabel("", self.surface)
        self.totals_label.setObjectName("import-totals")
        self.totals_label.setWordWrap(True)
        self.content_layout.addWidget(self.totals_label)

        self.releases_check = QCheckBox("Import multiple releases", self.surface)
        self.releases_check.setObjectName("import-multiple-releases")
        self.releases_check.setChecked(True)
        self.releases_check.setToolTip(
            "Also import the releases of short notes, where the set has them. "
            "They need more disk space and RAM.")
        self.content_layout.addWidget(self.releases_check)
        self.tremmed_check = QCheckBox("Import recorded tremulant", self.surface)
        self.tremmed_check.setObjectName("import-tremmed")
        self.tremmed_check.setChecked(True)
        self.tremmed_check.setToolTip(
            "Also import the pipes recorded with the tremulant running, where the set "
            "has them. They need much more disk space and RAM.")
        self.content_layout.addWidget(self.tremmed_check)
        self.noises_check = QCheckBox("Import noises", self.surface)
        self.noises_check.setObjectName("import-noises")
        self.noises_check.setChecked(True)
        self.noises_check.setToolTip(
            "Blower, stop action and key action noises, where the set has them.")
        self.content_layout.addWidget(self.noises_check)

        self.new_version_radio = QRadioButton("Add as a new version", self.surface)
        self.new_version_radio.setObjectName("import-new-version")
        self.replace_radio = QRadioButton("", self.surface)
        self.replace_radio.setObjectName("import-replace")
        self.new_version_radio.setChecked(True)
        self.content_layout.addWidget(self.new_version_radio)
        self.content_layout.addWidget(self.replace_radio)

        self.error_label = QLabel("", self.surface)
        self.error_label.setObjectName("dialog-error")
        self.error_label.setWordWrap(True)
        self.content_layout.addWidget(self.error_label)

        self.cancel_button = self.add_button("Cancel", "default",
                                             result=QDialog.DialogCode.Rejected)
        self.action_button = self.add_button(
            "Create profile" if purpose == "create" else "Import", "confirm", default=True)
        self.action_button.clicked.connect(self.accept)

        self.select_all_button.clicked.connect(lambda: self._select_all(True))
        self.select_none_button.clicked.connect(lambda: self._select_all(False))
        self.hide_noise_button.toggled.connect(self._apply_noise_filter)
        self.perspective_combo.currentIndexChanged.connect(self._perspective_changed)
        self.new_version_radio.toggled.connect(lambda _c: self._update_state())
        self.table.itemChanged.connect(self._item_changed)
        self.releases_check.toggled.connect(self._releases_toggled)
        self.tremmed_check.toggled.connect(lambda _c: self._recompute())
        self.noises_check.toggled.connect(self._noises_toggled)
        session.preview_ready.connect(self._preview_ready)
        session.totals_ready.connect(self._totals_ready)
        for name in ("failed", "cancelled"):
            signal = getattr(session, name, None)
            if signal is not None:
                signal.connect(self._request_ended)
        self._show_summary(summary)

    # -- filling -------------------------------------------------------

    def _show_summary(self, summary: PreviewSummary) -> None:
        self._summary = summary
        fresh = rules.initial_edits(summary)
        old_defaults = getattr(self, "_defaults", {})
        self._defaults = fresh
        shown_before = bool(old_defaults)
        # keep what the user changed; untouched rows take the new perspective's default
        self._edits = {
            stop: (self._edits[stop] if stop in self._edits
                   and self._edits[stop] != old_defaults.get(stop) else edit)
            for stop, edit in fresh.items()}
        for row in summary.voices:
            if row.layer_count == 0:
                self._edits[row.stop_id].selected = False
        self._invalid.clear()
        self._building = True
        self.header.setText(" · ".join(filter(None, (
            summary.organ, summary.builder, summary.supplier))))
        self.perspective_combo.blockSignals(True)
        self.perspective_combo.clear()
        self.perspective_combo.addItems(list(summary.perspectives))
        if summary.perspective in summary.perspectives:
            self.perspective_combo.setCurrentIndex(
                summary.perspectives.index(summary.perspective))
        self.perspective_combo.setEnabled(len(summary.perspectives) > 1)
        self.perspective_combo.blockSignals(False)
        tuning = summary.tuning
        text = f"Source tuning: A = {tuning.a4_hz:.2f} Hz ({tuning.source})"
        if tuning.source == "unknown":
            text += " - unknown: the voices play uncorrected"
        self.tuning_label.setText(text)
        self.problems_list.clear()
        for problem in summary.problems:
            self.problems_list.addItem(f"{problem.severity}: {problem.message}")
        self._fill_table()
        existing = summary.existing_imports
        self.new_version_radio.setVisible(bool(existing))
        self.replace_radio.setVisible(bool(existing))
        if existing:
            self._latest = max(existing, key=lambda item: item[1])[0]
            self.replace_radio.setText(
                f"Replace {self._latest} (profiles that use it keep working)")
        else:
            self._latest = None
        self.new_version_radio.setChecked(True)
        self._totals = (summary.disk_bytes, summary.ram_16, summary.ram_24, 0, 0)
        self._building = False
        self.noises_check.setEnabled(any(row.noise_role for row in summary.voices))
        if not self.noises_check.isChecked():  # a new perspective ticks them again
            self._noises_toggled(False)
        self._apply_noise_filter(self.hide_noise_button.isChecked())
        if shown_before:  # new perspective: totals follow the merged selection
            self._recompute()
        self._update_state()

    def _extend_stops(self) -> frozenset[int]:
        if not edition.SAMPLER:  # generated pipes are samples
            return frozenset()
        return rules.extend_stops(self._summary, self._edits)

    def _fill_table(self) -> None:
        manager = current_theme_manager()
        self.table.setRowCount(0)
        self.table.setRowCount(len(self._summary.voices))
        keyboards = {k.keyboard_id: k.name for k in self._summary.keyboards}
        self._rows = []
        for index, row in enumerate(self._summary.voices):
            edit = self._edits[row.stop_id]
            self._rows.append(row.stop_id)
            select = QTableWidgetItem()
            select.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            select.setCheckState(Qt.CheckState.Checked if edit.selected
                                 else Qt.CheckState.Unchecked)
            self.table.setItem(index, _SEL, select)
            name = QTableWidgetItem(edit.name)
            name.setFlags(Qt.ItemFlag.ItemIsEditable | Qt.ItemFlag.ItemIsEnabled)
            if row.noise:
                name.setForeground(manager.color("text_secondary"))
            self.table.setItem(index, _NAME, name)
            combo = SafeComboBox()
            for voice_type in VoiceType:
                combo.addItem(voice_type.value, voice_type.value)
            combo.setCurrentIndex(max(0, combo.findData(edit.voice_type)))
            combo.currentIndexChanged.connect(
                lambda _i, stop=row.stop_id, box=combo: self._type_changed(stop, box))
            self.table.setCellWidget(index, _TYPE, combo)
            footage = QLineEdit(edit.footage or "")
            footage.textChanged.connect(
                lambda text, stop=row.stop_id, box=footage: self._footage_changed(
                    stop, box, text))
            self.table.setCellWidget(index, _FOOT, footage)
            anches = QTableWidgetItem()
            anches.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            anches.setCheckState(Qt.CheckState.Checked if edit.anches
                                 else Qt.CheckState.Unchecked)
            self.table.setItem(index, _ANCH, anches)
            keyboard = QTableWidgetItem(
                keyboards.get(row.keyboard_id, "-") if row.keyboard_id is not None else "-")
            if row.keyboard_id is None:
                keyboard.setToolTip("No keyboard plays its division: library only.")
            self.table.setItem(index, _KEYB, keyboard)
            keys = row.keys
            self.table.setItem(index, _KEYS, QTableWidgetItem(
                f"{len(keys)} ({keys[0]}-{keys[-1]})" if keys else "0"))
            extend = QTableWidgetItem()
            flags = Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
            missing = rules.missing_keys(row)
            if _compass() and missing:
                extend.setCheckState(Qt.CheckState.Checked if edit.extend
                                     else Qt.CheckState.Unchecked)
                extend.setToolTip(
                    f"Adds keys {missing[0]}-{missing[-1]} from the octave below.")
            else:
                flags = Qt.ItemFlag.NoItemFlags
                extend.setCheckState(Qt.CheckState.Unchecked)
                if _compass():
                    extend.setToolTip("Nothing to add: the voice reaches the top.")
                else:
                    extend.setToolTip("Arrives with compass extension.")
            extend.setFlags(flags)
            self.table.setItem(index, _EXT, extend)
            self.table.setItem(index, _RAM, QTableWidgetItem(self._ram_text(row)))
            problems = QTableWidgetItem(str(len(row.problems)) if row.problems else "")
            if row.problems:
                problems.setToolTip("\n".join(p.message for p in row.problems))
                worst = ("error" if any(p.severity == "error" for p in row.problems)
                         else "warning")
                problems.setForeground(manager.color(worst))
            self.table.setItem(index, _PROB, problems)
        self.table.resizeColumnsToContents()

    def _ram_text(self, row) -> str:
        if self.releases_check.isChecked():
            ram = row.bytes_24 if self._bits == 24 else row.bytes_16
        else:
            ram = row.single_bytes_24 if self._bits == 24 else row.single_bytes_16
        return f"{ram / _MIB:.0f} MB"

    def _releases_toggled(self, _checked: bool) -> None:
        self._building = True
        for index, row in enumerate(self._summary.voices):
            self.table.item(index, _RAM).setText(self._ram_text(row))
        self._building = False
        self._recompute()

    def _recompute(self) -> None:
        self._session.recompute(self._selected_stops(), self._extend_stops(),
                                self.releases_check.isChecked(), self.tremmed_check.isChecked())

    # -- editing -------------------------------------------------------

    def _stop_at(self, row: int) -> int:
        return self._rows[row]

    def _item_changed(self, item: QTableWidgetItem) -> None:
        if self._building:
            return
        edit = self._edits[self._stop_at(item.row())]
        checked = item.checkState() == Qt.CheckState.Checked
        column = item.column()
        if column == _SEL:
            edit.selected = checked
            self._selection_changed()
        elif column == _NAME:
            edit.name = item.text()
        elif column == _ANCH:
            edit.anches = checked
        elif column == _EXT:
            edit.extend = checked
            self._recompute()

    def _type_changed(self, stop: int, box: QComboBox) -> None:
        self._edits[stop].voice_type = box.currentData()

    def _footage_changed(self, stop: int, box: QLineEdit, text: str) -> None:
        try:
            self._edits[stop].footage = rules.validate_footage(text)
        except ValueError as error:
            self._invalid.add(stop)
            box.setProperty("invalid", "true")
            box.setToolTip(str(error))
        else:
            self._invalid.discard(stop)
            box.setProperty("invalid", "false")
            box.setToolTip("")
        box.style().unpolish(box)
        box.style().polish(box)
        self._update_state()

    def _select_all(self, value: bool) -> None:
        self._building = True
        for index, row in enumerate(self._summary.voices):
            can = value and row.layer_count > 0
            self._edits[row.stop_id].selected = can
            self.table.item(index, _SEL).setCheckState(
                Qt.CheckState.Checked if can else Qt.CheckState.Unchecked)
        self._building = False
        self._selection_changed()

    def _noises_toggled(self, value: bool) -> None:
        """Tick or untick the noise voices; other noise rows stay as they are."""
        self._building = True
        for index, row in enumerate(self._summary.voices):
            if not row.noise_role:
                continue
            can = value and row.layer_count > 0
            self._edits[row.stop_id].selected = can
            self.table.item(index, _SEL).setCheckState(
                Qt.CheckState.Checked if can else Qt.CheckState.Unchecked)
        self._building = False
        self._selection_changed()

    def _apply_noise_filter(self, hidden: bool) -> None:
        for index, row in enumerate(self._summary.voices):
            self.table.setRowHidden(index, bool(hidden and row.noise))

    def _selected_stops(self) -> frozenset[int]:
        return frozenset(s for s, e in self._edits.items() if e.selected)

    def _selection_changed(self) -> None:
        self._recompute()
        self._update_state()

    # -- replies -------------------------------------------------------

    def _perspective_changed(self, index: int) -> None:
        if self._building or index < 0:
            return
        self._loading = True
        self.table.setEnabled(False)
        self.error_label.setText("Reading the set...")
        self._preview_request = self._session.build_preview(
            self._summary.definition, self.perspective_combo.currentText(),
            self._library_root)
        self._update_state()

    def _preview_ready(self, message) -> None:
        if not self._loading:
            return
        self._loading = False
        self.table.setEnabled(True)
        self._show_summary(message.summary)

    def _request_ended(self, *args) -> None:
        """A failed or cancelled request (or a dead worker): never stay blocked."""
        if not self._loading:
            return
        self._loading = False
        self.table.setEnabled(True)
        text = args[-1] if args and isinstance(args[-1], str) else "The request was cancelled."
        self._update_state()
        self.error_label.setText(f"{text}\n{self.error_label.text()}".strip())

    def _totals_ready(self, message) -> None:
        self._totals = (message.disk_bytes, message.ram_16, message.ram_24,
                        message.extension_ram_16, message.extension_ram_24)
        self._update_state()

    # -- state ---------------------------------------------------------

    def _update_state(self) -> None:
        disk, ram_16, ram_24, ext_16, ext_24 = self._totals
        text, state = rules.totals_text(
            disk, ram_16, ram_24, self._bits, ram_total_bytes(), self._limit,
            disk_free_bytes(self._library_root), ext_24 if self._bits == 24 else ext_16)
        self.totals_label.setText(text)
        self.totals_label.setProperty("state", state)
        self.totals_label.style().unpolish(self.totals_label)
        self.totals_label.style().polish(self.totals_label)
        messages: list[str] = []
        if self._loading:
            messages.append("Reading the set...")
        if self._purpose == "create":
            messages += rules.create_blockers(self._summary, self._edits)
        if state == "error":
            messages.append("There is not enough free disk space for this selection.")
        if not self._selected_stops():
            messages.append("Select at least one voice.")
        if self._invalid:
            messages.append("Fix the footage fields marked red.")
        if self._purpose == "create":
            only = rules.library_only_rows(self._summary, self._edits)
            if only:
                messages.append(f"{len(only)} voices have no keyboard and stay library only.")
        blocking = [m for m in messages if not m.endswith("library only.")]
        self.error_label.setText("\n".join(messages))
        self.action_button.setEnabled(not blocking)

    @property
    def summary(self) -> PreviewSummary:
        return self._summary

    def result_choices(self):
        replace = not self.replace_radio.isHidden() and self.replace_radio.isChecked()
        chosen, extend = rules.choices(
            self._summary, self._edits, mode="replace" if replace else "new",
            replace_folder=self._latest if replace else None,
            multiple_releases=self.releases_check.isChecked(),
            tremmed=self.tremmed_check.isChecked())
        return chosen, extend if edition.SAMPLER else frozenset()

    def done(self, code) -> None:  # noqa: N802
        for signal, slot in ((self._session.preview_ready, self._preview_ready),
                             (self._session.totals_ready, self._totals_ready),
                             *((getattr(self._session, n), self._request_ended)
                               for n in ("failed", "cancelled")
                               if hasattr(self._session, n))):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        super().done(code)
