"""Combo and spin boxes never react to the mouse wheel."""
import os
import re
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QWheelEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QScrollArea, QVBoxLayout, QWidget  # noqa: E402

import organizer  # noqa: E402
from organizer.ui.widgets.safe_inputs import (  # noqa: E402
    SafeComboBox,
    SafeDoubleSpinBox,
    SafeSpinBox,
)

PACKAGE = Path(organizer.__file__).parent


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _wheel(widget, delta=-120):
    pos = QPointF(widget.width() / 2, widget.height() / 2)
    return QWheelEvent(
        pos, widget.mapToGlobal(pos), QPoint(0, 0), QPoint(0, delta),
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase, False,
    )


def test_combo_ignores_wheel_even_when_focused(app):
    combo = SafeComboBox()
    combo.addItems(["a", "b", "c"])
    combo.show()
    combo.setFocus()
    event = _wheel(combo)
    app.sendEvent(combo, event)
    assert combo.currentIndex() == 0
    assert not event.isAccepted()


@pytest.mark.parametrize("cls", [SafeSpinBox, SafeDoubleSpinBox])
def test_spin_boxes_ignore_wheel_even_when_focused(app, cls):
    spin = cls()
    spin.setRange(0, 100)
    spin.setValue(5)
    spin.show()
    spin.setFocus()
    event = _wheel(spin, 120)
    app.sendEvent(spin, event)
    assert spin.value() == 5
    assert not event.isAccepted()


def test_wheel_reaches_parent_scroll_area(app):
    from PySide6.QtTest import QTest

    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    content = QWidget()
    layout = QVBoxLayout(content)
    combo = SafeComboBox()
    combo.addItems(["a", "b", "c"])
    layout.addWidget(combo)
    layout.addSpacing(2000)
    scroll.setWidget(content)
    scroll.resize(300, 200)
    scroll.show()
    app.processEvents()
    bar = scroll.verticalScrollBar()
    assert bar.maximum() > 0 and bar.value() == 0
    combo.setFocus()
    # A real window-system wheel event over the combo (propagation to the
    # parent only happens for spontaneous events).
    pos = combo.mapTo(scroll, QPoint(5, 5))
    QTest.wheelEvent(scroll.windowHandle(), QPointF(pos), QPoint(0, -120))
    app.processEvents()
    assert bar.value() > 0
    assert combo.currentIndex() == 0


RAW = re.compile(r"\b(QComboBox|QSpinBox|QDoubleSpinBox)\(")


def test_no_raw_inputs_in_source():
    offenders = []
    for path in PACKAGE.rglob("*.py"):
        if path.name == "safe_inputs.py":
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
            if RAW.search(line) and not line.lstrip().startswith("class "):
                offenders.append(f"{path.relative_to(PACKAGE)}:{number}: {line.strip()}")
    assert not offenders, "\n".join(offenders)
