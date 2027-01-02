"""The collapsible facade at the top of the Keyboards tab.

Mixed into MainWindow. The widget is built once and lives in the section
above ``keyboard_body``, so a render of the tab does not lose its state."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QGroupBox, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from organizer.ui.render_scope import Panel
from organizer.ui.widgets.facade_view import FacadeView


class FacadePanel:
    _facade: QWidget | None = None

    def _place_facade(self) -> None:
        if self._facade is not None:
            return
        self._facade = QWidget()
        layout = QVBoxLayout(self._facade)
        layout.setContentsMargins(6, 0, 6, 0)
        self._facade_button = QPushButton()
        self._facade_button.setObjectName("facade-toggle")
        self._facade_view = FacadeView(self.organ_service, self.midi_service)
        self._facade_view.keyboard_clicked.connect(self._show_keyboard_card)
        self._facade_view.keyboard_dropped.connect(self._facade_dropped)
        layout.addWidget(self._facade_button, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self._facade_view)
        settings = self._ui_settings
        self._show_facade(settings is None or not settings.facade_collapsed)
        self._facade_button.clicked.connect(
            lambda _checked=False: self._toggle_facade())
        # Right under the section's title row.
        self.keyboard_section.layout().insertWidget(1, self._facade)

    def _show_facade(self, shown: bool) -> None:
        self._facade_open = shown
        self._facade_view.setVisible(shown)
        self._facade_button.setText("Hide facade" if shown else "Show facade")

    def _toggle_facade(self) -> None:
        self._show_facade(not self._facade_open)
        if self._ui_settings is not None:
            self._ui_settings.save_facade_collapsed(not self._facade_open)

    def _facade_dropped(self, keyboard_id: str, position: dict) -> None:
        keyboard = next((k for k in self.organ_service.state.keyboards
                         if k.object_id == keyboard_id), None)
        if keyboard is None or self.organ_service.state.locked:
            return
        for axis, value in position.items():
            self._change_keyboard_position(keyboard, axis, value)
        self._refresh(Panel.KEYBOARDS)  # the card's pickers

    def _keyboard_card(self, keyboard_id: str) -> QGroupBox | None:
        """The card of a keyboard: found by title, the n-th of equal names."""
        keyboards = self.organ_service.state.keyboards
        keyboard = next((k for k in keyboards if k.object_id == keyboard_id), None)
        if keyboard is None:
            return None
        twins = [k for k in keyboards if k.name == keyboard.name]
        cards = []
        for index in range(self.keyboard_body.count()):
            widget = self.keyboard_body.itemAt(index).widget()
            if isinstance(widget, QGroupBox) and widget.title() == keyboard.name:
                cards.append(widget)
        position = twins.index(keyboard)
        return cards[position] if position < len(cards) else None

    def _show_keyboard_card(self, keyboard_id: str) -> None:
        card = self._keyboard_card(keyboard_id)
        area = self.keyboard_section.parentWidget()
        while area is not None and not isinstance(area, QScrollArea):
            area = area.parentWidget()
        if card is None or area is None:
            return
        top = card.mapTo(area.widget(), card.rect().topLeft()).y()
        area.verticalScrollBar().setValue(top)
