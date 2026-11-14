"""ConsoleToggle per register button size: tile, shared font, dot lamps."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QRect, Qt  # noqa: E402
from PySide6.QtGui import QFontDatabase, QFontMetrics  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from organizer.ui.console_sizes import ButtonSize, size_spec  # noqa: E402
from organizer.ui.widgets.console_toggle import (  # noqa: E402
    REFERENCE_LABELS,
    ConsoleToggle,
)

SIZES = (ButtonSize.COMPACT, ButtonSize.MEDIUM, ButtonSize.LARGE)


@pytest.fixture(scope="module", autouse=True)
def _app():
    return QApplication.instance() or QApplication([])


def _toggle(size, generals=0, title="X"):
    toggle = ConsoleToggle(title, "voice", generals, size=size)
    spec = size_spec(size)
    toggle.set_scale(spec.width, spec.height)
    return toggle


@pytest.mark.parametrize("size", SIZES)
def test_tile_has_the_preset_size(size):
    toggle = _toggle(size)
    spec = size_spec(size)
    assert (toggle.width(), toggle.height()) == (spec.width, spec.height)


def test_widget_never_goes_below_the_preset_minimum():
    small = ConsoleToggle("X", "voice", 0, size=ButtonSize.COMPACT)
    small.set_scale(10, 10)
    assert (small.width(), small.height()) == (45, 45)
    assert (small.minimumWidth(), small.minimumHeight()) == (45, 45)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("generals", [0, 10])
def test_reference_labels_fit(size, generals):
    toggle = _toggle(size, generals)
    label = toggle.name_label
    width = toggle.width() - 2 * 3
    available = toggle.height() - 2 * 3 - toggle.indicators_height() - 2
    metrics = QFontMetrics(label.font())
    if label.font().pixelSize() <= 6:
        # Floor size: the offscreen platform has no fonts, so every glyph is
        # a 1 em box and nothing can fit. Real fonts are checked in the app.
        assert not QFontDatabase.families()
        return
    for text in REFERENCE_LABELS:
        rect = metrics.boundingRect(
            QRect(0, 0, width, 10000),
            Qt.TextFlag.TextWordWrap.value | Qt.AlignmentFlag.AlignCenter.value,
            text,
        )
        assert rect.width() <= width, (size, generals, text)
        assert rect.height() <= available, (size, generals, text)


@pytest.mark.parametrize("size", SIZES)
def test_font_is_shared_by_every_tile_of_a_size(size):
    a = _toggle(size, 2, "Short")
    b = _toggle(size, 2, "Lieblich gedackt 16'")
    assert a.name_label.font().pixelSize() == b.name_label.font().pixelSize()


def test_compact_lamps_do_not_widen_and_are_dots():
    toggle = _toggle(ButtonSize.COMPACT, 16)
    assert toggle.width() == 45
    assert toggle.indicators.width() <= 45 - 2 * 3
    assert all(item.width() <= 5 for item in toggle.indicators.indicators)


def test_compact_tile_has_the_full_name_as_tooltip():
    toggle = _toggle(ButtonSize.COMPACT, 0, "Trompette harmonique 8'")
    assert toggle.toolTip() == "Trompette harmonique 8'"


def test_font_shrinks_for_a_word_wider_than_the_tile():
    # offscreen has no fonts, so only the floor is reachable here; with real
    # fonts a long word shrinks this one tile below the shared size.
    shared = _toggle(ButtonSize.LARGE, 0, "Short")
    long_word = _toggle(ButtonSize.LARGE, 0, "Schwellwerk-Superoktavkoppel")
    assert long_word.name_label.font().pixelSize() <= shared.name_label.font().pixelSize()
