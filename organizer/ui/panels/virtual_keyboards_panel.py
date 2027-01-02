"""The virtual keyboards at the top of the Keyboards tab.

Mixed into MainWindow. One widget lives as long as the window: it stands in
the section above the body that a render clears, so held keys survive."""
from organizer.ui.widgets.virtual_keyboards import VirtualKeyboards, keyboard_specs


class VirtualKeyboardsPanel:
    _virtual_keyboards = None

    def _virtual_keyboards_widget(self) -> VirtualKeyboards:
        widget = self._virtual_keyboards
        if widget is None:
            settings = self._ui_settings_or_default()
            widget = VirtualKeyboards(
                self.midi_service.driver,
                shown=settings.virtual_keyboards_shown,
                on_shown=settings.save_virtual_keyboards_shown)
            self._virtual_keyboards = widget
            self.midi_service.note_inputs_reset.connect(widget.reset)
        return widget

    def _render_virtual_keyboards(self) -> None:
        widget = self._virtual_keyboards_widget()
        layout = self.keyboard_section.layout()
        if layout.indexOf(widget) < 0:
            # Just above the cards (anything placed earlier stays above).
            index = next(i for i in range(layout.count())
                         if layout.itemAt(i).layout() is self.keyboard_body)
            layout.insertWidget(index, widget)
        self._sync_virtual_keyboards()

    def _sync_virtual_keyboards(self) -> None:
        """Follow the keyboards, also while another tab is shown."""
        if self._virtual_keyboards is not None:  # made by the first render
            self._virtual_keyboards.set_keyboards(
                keyboard_specs(self.organ_service.state.keyboards))

    def _release_virtual_keys(self) -> None:
        if self._virtual_keyboards is not None:
            self._virtual_keyboards.release_all()
