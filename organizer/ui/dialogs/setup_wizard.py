"""The setup wizard: pick a ready instrument, then press the lowest and highest
key of each keyboard and move the swell pedal. It only collects the choices."""

from __future__ import annotations

from PySide6.QtWidgets import QLabel

from midi.constants import STATUS_CHANNEL_MASK
from organizer.models import KeyboardInput
from organizer.ui.dialogs.base_dialog import BaseDialog
from organizer.ui.widgets.safe_inputs import SafeComboBox, disable_item

_TEMPLATE_PAGE = -1


class SetupWizard(BaseDialog):
    """While it is open, what devices send operates nothing and sounds
    nothing. ``choices()`` is valid once the dialog was accepted."""

    def __init__(self, midi_service, templates, parent=None) -> None:
        super().__init__("Setup wizard", parent)
        self.setObjectName("setup-wizard")
        self.midi_service = midi_service
        self._templates = list(templates)
        self._steps: list[tuple[str, str]] = []  # ("keyboard"|"swell", name)
        self._step = _TEMPLATE_PAGE
        self._armed = False  # a scan of ours waits for a message
        self._presses: list[tuple[str, int, int]] = []  # device, channel, key
        self._keyboards: dict[str, KeyboardInput] = {}
        self._swells: dict[str, tuple[str, int]] = {}
        self.first_press_device: str | None = None
        self._closed = False

        self.prompt = QLabel("Which instrument do you want?", self.surface)
        self.prompt.setObjectName("setup-wizard-prompt")
        self.prompt.setWordWrap(True)
        self.content_layout.addWidget(self.prompt)
        self.template_combo = SafeComboBox(self.surface)
        self.template_combo.setObjectName("setup-wizard-template")
        self.template_combo.setAccessibleName("Instrument")
        for template in self._templates:
            self.template_combo.addItem(template.label, template)
            if template.unavailable_reason:
                disable_item(self.template_combo,
                             self.template_combo.count() - 1)
        self.content_layout.addWidget(self.template_combo)
        self.status = QLabel("", self.surface)
        self.status.setObjectName("setup-wizard-status")
        self.status.setWordWrap(True)
        self.content_layout.addWidget(self.status)

        self.add_button("Cancel", "default", "action-cancel").clicked.connect(
            self.reject)
        self.retry_button = self.add_button("Retry")
        self.retry_button.clicked.connect(lambda _checked=False: self._arm())
        self.skip_button = self.add_button("Skip")
        self.skip_button.clicked.connect(lambda _checked=False: self._skip())
        self.next_button = self.add_button("Next", "confirm", default=True)
        self.next_button.clicked.connect(lambda _checked=False: self._start())
        self.create_button = self.add_button("Create", "confirm")
        self.create_button.clicked.connect(self.accept)
        for button in (self.retry_button, self.skip_button, self.create_button):
            button.hide()

        midi_service.scan_result.connect(self._scan_result)
        midi_service.scan_state_changed.connect(self._scan_state_changed)
        midi_service.set_input_capture(True)

    def choices(self):
        """(template, {keyboard name: input}, {keyboard name: swell (device,
        CC)}); skipped keyboards and pedals are absent."""
        return (self.template_combo.currentData(), dict(self._keyboards),
                dict(self._swells))

    # -- steps ------------------------------------------------------------

    def _start(self) -> None:
        keyboards = self.template_combo.currentData().keyboards
        ordered = sorted(keyboards, key=lambda item: item.keyboard_type == "Pedal")
        self._steps = [("keyboard", item.name) for item in ordered] + [
            ("swell", item.name) for item in ordered if item.swell_name]
        self.template_combo.hide()
        self.next_button.hide()
        self._go_to(0)

    def _go_to(self, step: int) -> None:
        self._step = step
        self._presses = []
        if step >= len(self._steps):
            self._finish()
            return
        kind, name = self._steps[step]
        self.skip_button.setText(
            "Skip keyboard" if kind == "keyboard" else "Skip pedal")
        self.skip_button.show()
        self._show_prompt()
        self._arm()

    def _show_prompt(self) -> None:
        kind, name = self._steps[self._step]
        if kind == "swell":
            self.prompt.setText(f"Move the swell pedal of {name}.")
        else:
            end = "highest" if self._presses else "lowest"
            self.prompt.setText(f"{name}: press its {end} key.")

    def _finish(self) -> None:
        self.skip_button.hide()
        self.retry_button.hide()
        lines = []
        for kind, name in self._steps:
            if kind == "keyboard":
                item = self._keyboards.get(name)
                lines.append(
                    f"{name}: channel {item.channel}, keys {item.low}-{item.high}"
                    if item else f"{name}: no keyboard")
            else:
                swell = self._swells.get(name)
                lines.append(f"Swell pedal: CC {swell[1]}" if swell
                             else "Swell pedal: none")
        self.prompt.setText("\n".join(lines))
        self.status.setText("")
        self.create_button.show()
        self.create_button.setDefault(True)
        self.create_button.setFocus()

    def _skip(self) -> None:
        running, self._armed = self._armed, False
        self.status.setText("")
        if running:
            # The next scan starts when this one has ended.
            self.midi_service.cancel_automatic_scan()
        self._go_to(self._step + 1)

    # -- scanning ---------------------------------------------------------

    def _waiting_for_input(self) -> bool:
        return 0 <= self._step < len(self._steps)

    def _arm(self) -> None:
        if self._armed or not self._waiting_for_input():
            return
        self.retry_button.hide()
        if self.midi_service.scanning:
            return  # ``_scan_state_changed`` arms when it has ended
        kind = self._steps[self._step][0]
        scan = (self.midi_service.scan_for_note if kind == "keyboard"
                else self.midi_service.scan_for_cc)
        self._armed = bool(scan())

    def _scan_state_changed(self, active: bool, _kind: str) -> None:
        if active or self.midi_service.scanning or not self._waiting_for_input():
            return
        if self._armed:  # ended without a message: cancelled elsewhere, failed
            self._armed = False
            self.status.setText("The MIDI scan stopped. Press Retry.")
            self.retry_button.show()
            return
        self._arm()

    def _scan_result(self, kind: str, info, message) -> None:
        if not self._armed or not self._waiting_for_input():
            return
        step_kind, name = self._steps[self._step]
        if kind != ("note scan" if step_kind == "keyboard" else "CC scan"):
            return
        self._armed = False
        if step_kind == "swell":
            self._swells[name] = (info.device_id, message[1])
            self.status.setText("")
            self._go_to(self._step + 1)
            return
        self._key_pressed(
            name, (info.device_id, (message[0] & STATUS_CHANNEL_MASK) + 1,
                   message[1]))

    def _key_pressed(self, name: str, press: tuple[str, int, int]) -> None:
        self.status.setText("")
        if not self._presses:
            self.first_press_device = press[0]
            self._presses.append(press)
        elif press[:2] != self._presses[0][:2]:
            self.status.setText("Press both keys on the same keyboard.")
        elif press != self._presses[0]:
            self._presses.append(press)
        if len(self._presses) < 2:
            self._show_prompt()
            self._arm()
            return
        device_id, channel, _ = self._presses[0]
        low, high = sorted(key for _, _, key in self._presses)
        taken = next(
            (other for other, item in self._keyboards.items()
             if (item.device_id, item.channel) == (device_id, channel)
             and item.low <= high and low <= item.high), None)
        if taken is not None:
            self.status.setText(
                f"Those keys already play {taken}. Use another keyboard or "
                "channel, or skip this one.")
            self._presses = []
            self._show_prompt()
            self._arm()
            return
        self._keyboards[name] = KeyboardInput(device_id, channel, low, high)
        self._go_to(self._step + 1)

    def done(self, code) -> None:  # noqa: N802
        if self._closed:
            return
        self._closed = True
        if self._armed:
            self._armed = False
            self.midi_service.cancel_automatic_scan()
        for signal, slot in (
                (self.midi_service.scan_result, self._scan_result),
                (self.midi_service.scan_state_changed, self._scan_state_changed)):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self.midi_service.set_input_capture(False)
        super().done(code)
