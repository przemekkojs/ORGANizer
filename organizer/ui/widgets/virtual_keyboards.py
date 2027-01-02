"""On-screen keyboards that play like the organ's own keys
(``MidiDriver.press_virtual_key``) and light up with what sounds."""
from __future__ import annotations

import threading
from dataclasses import dataclass, replace

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QCheckBox, QHBoxLayout, QLabel, QSizePolicy,
                               QVBoxLayout, QWidget)

from midi.keyboard_options import KeyOptions, map_key
from organizer.models import manual_order
from organizer.models.organ_objects import DEFAULT_SPLIT_KEY, clamp_split_key
from organizer.ui.theming.manager import current_theme_manager

MANUAL_RANGE = (36, 96)  # C .. c4
PEDAL_RANGE = (36, 67)  # C .. g1
_BLACK = (1, 3, 6, 8, 10)
_BLACK_WIDTH = 0.6  # of a white key
_BLACK_HEIGHT = 0.62
_ROW_HEIGHT = 64
_REFRESH_MS = 30


@dataclass(frozen=True)
class KeyboardSpec:
    object_id: str
    name: str
    channel: int
    low: int
    high: int
    mute: frozenset[int] = frozenset()
    split: int | None = None  # first discant key


def keyboard_spec(keyboard) -> KeyboardSpec:
    low, high = (PEDAL_RANGE if keyboard.keyboard_type == "Pedal"
                 else MANUAL_RANGE)
    if keyboard.key_low is not None:
        low = keyboard.key_low
        high = max(high, low)
    if keyboard.key_high is not None:
        high = keyboard.key_high
        low = min(low, high)
    options = KeyOptions(keyboard.key_low, keyboard.key_high,
                         keyboard.short_octave, keyboard.no_cis,
                         keyboard.inverted)
    mute = frozenset(n for n in range(low, high + 1)
                     if map_key(options, n) is None)
    split = None
    if keyboard.split_enabled:
        split = keyboard.split_key
        if split is None:
            split = clamp_split_key(
                DEFAULT_SPLIT_KEY, keyboard.key_low, keyboard.key_high)
    return KeyboardSpec(keyboard.object_id, keyboard.name, keyboard.channel,
                        low, high, mute, split)


def keyboard_specs(keyboards) -> list[KeyboardSpec]:
    """Manuals from the highest down, the pedal at the bottom."""
    ordered = [*reversed(manual_order(keyboards)),
               *(k for k in keyboards if k.keyboard_type == "Pedal")]
    return [keyboard_spec(k) for k in ordered]


class PianoKeyboard(QWidget):
    """One keyboard: geometry, painting and the mouse, which the owner plays."""

    def __init__(self, owner: "VirtualKeyboards", spec: KeyboardSpec) -> None:
        super().__init__()
        self._owner = owner
        self.spec = spec
        self.setObjectName(f"virtual-keyboard-{spec.object_id}")
        self.setFixedHeight(_ROW_HEIGHT)
        self.setMinimumWidth(240)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Fixed)

    def _layout(self) -> dict[int, QRectF]:
        units: dict[int, tuple[float, float]] = {}  # note -> (x, width)
        x = _BLACK_WIDTH / 2 if self.spec.low % 12 in _BLACK else 0.0
        end = x
        for note in range(self.spec.low, self.spec.high + 1):
            if note % 12 in _BLACK:
                units[note] = (x - _BLACK_WIDTH / 2, _BLACK_WIDTH)
                end = x + _BLACK_WIDTH / 2
            else:
                units[note] = (x, 1.0)
                x += 1.0
                end = x
        scale = (self.width() - 1) / max(end, 1.0)
        height = self.height() - 1
        return {
            note: QRectF(left * scale, 0, width * scale,
                         height * (_BLACK_HEIGHT if note % 12 in _BLACK else 1))
            for note, (left, width) in units.items()
        }

    def key_center(self, note: int) -> QPoint:
        """A point that hits ``note`` and no other key."""
        rect = self._layout()[note]
        y = rect.height() * (0.5 if note % 12 in _BLACK else 0.85)
        return QPointF(rect.center().x(), y).toPoint()

    def note_at(self, position: QPointF) -> int | None:
        layout = self._layout()
        for black in (True, False):  # black keys lie on top
            for note, rect in layout.items():
                if (note % 12 in _BLACK) is black and rect.contains(position):
                    return note
        return None

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt API)
        if event.button() == Qt.MouseButton.LeftButton:
            self._owner.mouse_press(self.spec, self.note_at(event.position()))

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802 (Qt API)
        self.mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (Qt API)
        self._owner.mouse_drag(self.spec, self.note_at(event.position()))

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt API)
        if event.button() == Qt.MouseButton.LeftButton:
            self._owner.mouse_release()

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt API)
        colors = current_theme_manager()
        ivory, ebony = sorted(
            (colors.color("text_primary"), colors.color("background")),
            key=QColor.lightness, reverse=True)
        own, coupled = self._owner.lit(self.spec.channel)
        layout = self._layout()
        painter = QPainter(self)
        painter.setPen(QPen(colors.color("border"), 1))
        for black in (False, True):
            for note, rect in layout.items():
                if (note % 12 in _BLACK) is not black:
                    continue
                if note in own:
                    fill = colors.color("toggle_on_mixture")
                elif note in coupled:
                    fill = colors.color("toggle_on_reed")
                else:
                    fill = ebony if black else ivory
                    if note in self.spec.mute:
                        fill = _blend(fill, colors.color("disabled_text"))
                painter.setBrush(fill)
                painter.drawRect(rect)
        split = self.spec.split
        if split in layout:
            painter.setPen(QPen(colors.color("error"), 3))
            x = layout[split].left()
            painter.drawLine(QPointF(x, 0), QPointF(x, self.height()))


def _blend(first: QColor, second: QColor) -> QColor:
    return QColor((first.red() + second.red()) // 2,
                  (first.green() + second.green()) // 2,
                  (first.blue() + second.blue()) // 2)


class VirtualKeyboards(QWidget):
    """The keyboards one under another, with "show" and "Hold" boxes."""

    def __init__(self, driver, *, shown: bool = False, on_shown=None,
                 parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("virtual-keyboards")
        self._driver = driver
        self._on_shown = on_shown
        self._specs: list[KeyboardSpec] = []
        self._pianos: list[PianoKeyboard] = []
        self._labels: list[QLabel] = []
        self._held: set[tuple[int, int]] = set()  # latched, (channel, note)
        self._mouse_down = False
        self._mouse_key: tuple[int, int] | None = None
        # What sounds, written on the MIDI threads: never touch Qt there.
        self._lock = threading.Lock()
        self._direct: set[tuple[int, int]] = set()
        self._sounding: set[tuple[int, int]] = set()
        self._dirty = False
        driver.add_direct_note_listener(self._on_direct)
        driver.add_virtual_note_listener(self._on_sounding)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 0, 6, 0)
        top = QHBoxLayout()
        self.show_box = QCheckBox("Show virtual keyboards")
        self.show_box.setObjectName("virtual-keyboards-show")
        self.show_box.setChecked(shown)
        self.hold_box = QCheckBox("Hold")
        self.hold_box.setObjectName("virtual-keyboards-hold")
        top.addWidget(self.show_box)
        top.addWidget(self.hold_box)
        top.addStretch(1)
        layout.addLayout(top)
        self._body = QWidget()
        self._rows = QVBoxLayout(self._body)
        self._rows.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._body)
        self._body.setVisible(shown)
        self.hold_box.setVisible(shown)
        self.show_box.toggled.connect(self._toggle_shown)
        self.hold_box.toggled.connect(self._toggle_hold)
        self._timer = QTimer(self)
        self._timer.setInterval(_REFRESH_MS)
        self._timer.timeout.connect(self.refresh)
        current_theme_manager().theme_changed.connect(self._theme_changed)

    # -- keyboards --------------------------------------------------------

    def set_keyboards(self, specs: list[KeyboardSpec]) -> None:
        """A changed layout lets every key go; a new name only relabels."""
        if specs == self._specs:
            return
        renamed = [replace(s, name="") for s in specs] == [
            replace(s, name="") for s in self._specs]
        self._specs = list(specs)
        if renamed:
            for label, spec in zip(self._labels, specs):
                label.setText(spec.name)
            return
        self.release_all()
        while self._rows.count():
            widget = self._rows.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        self._pianos, self._labels = [], []
        for spec in specs:
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            label = QLabel(spec.name)
            label.setFixedWidth(90)
            piano = PianoKeyboard(self, spec)
            row_layout.addWidget(label)
            row_layout.addWidget(piano, 1)
            self._rows.addWidget(row)
            self._pianos.append(piano)
            self._labels.append(label)

    def piano(self, object_id: str) -> PianoKeyboard:
        return next(p for p in self._pianos if p.spec.object_id == object_id)

    def pianos(self) -> list[PianoKeyboard]:
        return list(self._pianos)

    # -- playing ----------------------------------------------------------

    def _press(self, key: tuple[int, int], on: bool) -> None:
        self._driver.press_virtual_key(key[0], key[1], on)

    def mouse_press(self, spec: KeyboardSpec, note: int | None) -> None:
        self.mouse_release()
        self._mouse_down = True
        self._enter(spec, note)

    def mouse_drag(self, spec: KeyboardSpec, note: int | None) -> None:
        """Glissando: the key under the pointer replaces the last one."""
        if not self._mouse_down:
            return
        key = None if note is None or note in spec.mute else (spec.channel, note)
        if key == self._mouse_key:
            return
        if self._mouse_key is not None and not self.hold_box.isChecked():
            self._press(self._mouse_key, False)
        self._mouse_key = None
        self._enter(spec, note)

    def _enter(self, spec: KeyboardSpec, note: int | None) -> None:
        if note is not None and note not in spec.mute:
            key = (spec.channel, note)
            self._mouse_key = key
            if not self.hold_box.isChecked():
                self._press(key, True)
            elif key in self._held:
                self._held.discard(key)
                self._press(key, False)
            else:
                self._held.add(key)
                self._press(key, True)
        self._dirty = True
        self.refresh()

    def mouse_release(self) -> None:
        if self._mouse_key is not None and self._mouse_key not in self._held \
                and not self.hold_box.isChecked():
            self._press(self._mouse_key, False)
        self._mouse_down = False
        self._mouse_key = None
        self._dirty = True
        self.refresh()

    def release_all(self) -> None:
        self._held.clear()
        self._mouse_down = False
        self._mouse_key = None
        self._driver.release_virtual_keys()
        self._dirty = True
        self.refresh()

    def reset(self) -> None:
        """Panic or reopened inputs: no Note Offs will follow, forget all."""
        self.release_all()
        with self._lock:
            self._direct.clear()
            self._sounding.clear()
            self._dirty = True
        self.refresh()

    def _toggle_shown(self, shown: bool) -> None:
        if not shown:
            self.release_all()
        self._body.setVisible(shown)
        self.hold_box.setVisible(shown)
        if self._on_shown is not None:
            self._on_shown(shown)

    def _toggle_hold(self, on: bool) -> None:
        if not on:
            self.release_all()

    # -- lights -----------------------------------------------------------

    def _on_direct(self, channel: int, note: int, on: bool) -> None:
        self._note(self._direct, channel, note, on)

    def _on_sounding(self, channel: int, note: int, on: bool) -> None:
        self._note(self._sounding, channel, note, on)

    def _note(self, notes: set, channel: int, note: int, on: bool) -> None:
        with self._lock:
            (notes.add if on else notes.discard)((channel, note))
            self._dirty = True

    def lit(self, channel: int) -> tuple[set[int], set[int]]:
        """(the keyboard's own keys, those a coupler plays on it)."""
        with self._lock:
            own = self._direct | self._held
            if self._mouse_key is not None and not self.hold_box.isChecked():
                own.add(self._mouse_key)
            coupled = self._sounding - own
        return ({n for c, n in own if c == channel},
                {n for c, n in coupled if c == channel})

    def refresh(self) -> None:
        if self._dirty and self.isVisible():
            self._dirty = False
            for piano in self._pianos:
                piano.update()

    def _theme_changed(self, *_args) -> None:
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().showEvent(event)
        self._dirty = True
        self._timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802 (Qt API)
        # Another tab: the mouse key goes, latched keys keep sounding.
        self._timer.stop()
        if self._mouse_down:
            self.mouse_release()
        super().hideEvent(event)
