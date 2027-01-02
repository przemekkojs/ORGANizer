"""The organ's facade: a section of pipes per keyboard, lit while it plays.

Reads the model on a timer and listens to notes only while it is visible."""
from __future__ import annotations

import queue

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QApplication, QSizePolicy, QWidget

from organizer.models.aux_registers import ALL_KEYBOARDS, couple_key, stop_key
from organizer.ui import aux_labels
from organizer.ui.facade_layout import (
    FLOATING, PIPES, FacadeItem, Section, balustrade_top, drop_position,
    layout_sections, lit_pipes, section_at)
from organizer.ui.theming.manager import current_theme_manager
from sound.section import STOPS

_TICK_MS = 40
_OPACITY = {"near": 1.0, "middle": 0.85, "far": 0.6, "positiv": 1.0}
_SLATS = 5


class FacadeView(QWidget):
    keyboard_clicked = Signal(str)
    keyboard_dropped = Signal(str, dict)  # keyboard id, {axis: value}

    def __init__(self, organ_service, midi_service, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("facade-view")
        self.setMinimumHeight(240)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._organ = organ_service
        self._midi = midi_service
        # Filled on the MIDI input thread: (direct, channel, note, on).
        self._queue: queue.SimpleQueue = queue.SimpleQueue()
        self._held: dict[bool, set[tuple[int, int]]] = {False: set(), True: set()}
        self._removers: list = []
        self._press: tuple[Section, QPointF] | None = None
        self._drag: QPointF | None = None
        self._snapshot = None
        self._timer = QTimer(self)
        self._timer.setInterval(_TICK_MS)
        self._timer.timeout.connect(self.tick)
        reset = getattr(midi_service, "note_inputs_reset", None)
        if reset is not None:
            reset.connect(self.clear_notes)
        current_theme_manager().theme_changed.connect(self._theme_changed)

    # -- live state -------------------------------------------------------

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._removers:
            driver = self._midi.driver
            for name, direct in (("add_virtual_note_listener", False),
                                 ("add_direct_note_listener", True)):
                add = getattr(driver, name, None)
                if add is not None:
                    self._removers.append(add(
                        lambda channel, note, on, flag=direct:
                            self._queue.put((flag, channel, note, on))))
        self._timer.start()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._timer.stop()
        for remove in self._removers:
            remove()
        self._removers.clear()
        self.clear_notes()  # their Note Offs would be missed

    def clear_notes(self) -> None:
        while not self._queue.empty():
            self._queue.get()
        for held in self._held.values():
            held.clear()
        self.update()

    def tick(self) -> None:
        while not self._queue.empty():
            direct, channel, note, on = self._queue.get()
            if on:
                self._held[direct].add((channel, note))
            else:
                self._held[direct].discard((channel, note))
        snapshot = (
            tuple((s, self.section_state(s.keyboard_id)) for s in self.sections()),
            self._organ.state.locked,
        )
        if snapshot != self._snapshot:
            self._snapshot = snapshot
            self.update()

    def _keyboard(self, keyboard_id: str):
        return next((k for k in self._organ.state.keyboards
                     if k.object_id == keyboard_id), None)

    def section_state(self, keyboard_id: str):
        """(glowing, lit pipe numbers, swell openness or None without one)."""
        state = self._organ.state
        if keyboard_id == FLOATING:
            return self._floating_state()
        keyboard = self._keyboard(keyboard_id)
        if keyboard is None:
            return False, frozenset(), None
        notes = [n for c, n in self._held[False] if c == keyboard.channel]
        drawn = sum(
            1 for i in keyboard.voice_ids or []
            if i in state.voices and state.voices[i].is_enabled)
        pedal = keyboard.keyboard_type == "Pedal"
        low = 36 if keyboard.key_low is None else keyboard.key_low
        high = (67 if pedal else 96) if keyboard.key_high is None else keyboard.key_high
        swell = next((s for s in state.swells
                      if s.object_id == keyboard.swell_id), None)
        openness = None
        if swell is not None:
            openness = (swell.value / 127
                        if swell.active and swell.value_received else 1.0)
        return (bool(notes), frozenset(lit_pipes(notes, low, high, drawn)),
                openness)

    def _floating_state(self):
        aux = self._organ.state.aux

        def on(key: str) -> bool:
            return key in aux and aux[key].is_enabled

        channels = {k.channel for k in self._organ.state.keyboards
                    if on(couple_key(k.object_id)) or on(couple_key(ALL_KEYBOARDS))}
        drawn = sum(on(stop_key(stop.voice_id)) for stop in STOPS)
        notes = [n for c, n in self._held[True] if c in channels]
        return (bool(notes and drawn),
                frozenset(lit_pipes(notes, 36, 96, drawn)), None)

    # -- geometry and mouse ----------------------------------------------

    def sections(self) -> list[Section]:
        state = self._organ.state
        items = []
        for keyboard in state.keyboards:
            placement = keyboard.placement()
            items.append(FacadeItem(keyboard.object_id, placement.lr,
                                    placement.height, placement.depth))
        floating = (bool(items) and aux_labels.shown() and state.floating_enabled)
        return layout_sections(items, self.width(), self.height(), floating)

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        point = event.position()
        section = section_at(self.sections(), point.x(), point.y())
        self._drag = None
        self._press = None
        if section is not None and section.keyboard_id != FLOATING:
            self._press = section, point

    def mouseMoveEvent(self, event) -> None:
        if self._press is None:
            return
        moved = event.position() - self._press[1]
        if (self._drag is not None
                or moved.manhattanLength() >= QApplication.startDragDistance()):
            self._drag = event.position()
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._press is None:
            return
        section = self._press[0]
        dragged, self._press, self._drag = self._drag is not None, None, None
        self.update()
        if not dragged:
            self.keyboard_clicked.emit(section.keyboard_id)
        elif not self._organ.state.locked:
            point = event.position()
            if self.rect().contains(point.toPoint()):
                self.keyboard_dropped.emit(section.keyboard_id, drop_position(
                    point.x(), point.y(), self.width(), self.height(),
                    section.depth))

    # -- drawing ----------------------------------------------------------

    def _theme_changed(self, *_args) -> None:
        self.update()

    def paintEvent(self, _event) -> None:
        colors = current_theme_manager()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor(colors.color("surface")))
        rail = balustrade_top(self.height())
        painter.setPen(QPen(QColor(colors.color("border")), 2))
        painter.drawLine(QPointF(0, rail), QPointF(self.width(), rail))
        for section in self.sections():
            self._paint_section(painter, colors, section)
        if self._drag is not None and not self._organ.state.locked:
            section = self._press[0]
            ghost = QRectF(self._drag.x() - section.w / 2,
                           self._drag.y() - section.h / 2, section.w, section.h)
            painter.setOpacity(1.0)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(colors.color("accent")), 2,
                                Qt.PenStyle.DashLine))
            painter.drawRect(ghost)

    def _paint_section(self, painter: QPainter, colors, section: Section) -> None:
        glowing, lit, openness = self.section_state(section.keyboard_id)
        keyboard = self._keyboard(section.keyboard_id)
        title = aux_labels.FLOATING_TITLE if keyboard is None else keyboard.name
        area = QRectF(section.x, section.y, section.w, section.h)
        accent = QColor(colors.color("accent"))
        painter.setOpacity(1.0)
        # Opaque first: a dimmed section must still cover the ones behind it.
        painter.fillRect(area, QColor(colors.color("surface_elevated")))
        painter.setOpacity(_OPACITY[section.depth])
        if glowing:
            soft = QColor(accent)
            soft.setAlpha(70)
            painter.fillRect(area, soft)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(accent if glowing else QColor(colors.color("border")), 2))
        painter.drawRect(area)
        label = painter.fontMetrics().height() + 2
        pipes = area.adjusted(4, label, -4, -4)
        step = pipes.width() / PIPES
        painter.setPen(Qt.PenStyle.NoPen)
        for index in range(PIPES):
            # Longest pipes (the bass) on the left.
            height = pipes.height() * (1.0 - 0.5 * index / (PIPES - 1))
            painter.setBrush(accent if index in lit
                             else QColor(colors.color("text_secondary")))
            painter.drawRoundedRect(QRectF(
                pipes.left() + index * step + step * 0.15,
                pipes.bottom() - height, step * 0.7, height), 2, 2)
        if openness is not None:
            # Louvres: thick when closed, edge-on when open.
            gap = pipes.height() / _SLATS
            thickness = gap * (0.1 + 0.7 * (1.0 - openness))
            painter.setBrush(QColor(colors.color("border")))
            for index in range(_SLATS):
                painter.drawRect(QRectF(pipes.left(), pipes.top() + index * gap,
                                        pipes.width(), thickness))
        painter.setPen(QColor(colors.color("text_primary")))
        painter.drawText(
            QRectF(area.left() + 3, area.top(), area.width() - 6, label),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title)
