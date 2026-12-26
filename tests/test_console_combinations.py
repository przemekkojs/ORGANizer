"""Console Combinations panel: digit squares | number + actions | step grid."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QGroupBox, QPushButton, QWidget  # noqa: E402

from organizer.models import midi_control_id  # noqa: E402
from organizer.ui.console_layout import digit_square_side  # noqa: E402
from tests.test_console_tab import close, make_window  # noqa: E402


def test_digit_square_side():
    # Two rows of squares fill half of the block height.
    assert digit_square_side(120, 10_000, 4) == 28
    # Width cap: ten squares plus nine gaps must fit.
    assert digit_square_side(120, 300, 4) == (300 - 9 * 4) // 10  # 26
    # Never below 20.
    assert digit_square_side(20, 10_000, 4) == 20
    assert digit_square_side(120, 50, 4) == 20


@pytest.fixture
def env(tmp_path):
    def populate(organ):
        organ.add_keyboard("Great", "Manual", "great")

    window, organ, midi = make_window(tmp_path, populate)
    window.resize(1500, 900)
    window.tab_widget.setCurrentWidget(window.console_page)
    window._console_build()
    window.show()
    _settle()
    yield window, organ, midi
    close(window, midi)


def _settle() -> None:
    """The digit sizes follow the viewport over a few event-loop turns."""
    QTest.qWait(50)


def _button(window, name) -> QPushButton:
    return window.findChildren(QPushButton, name)[-1]


def _x(window, widget) -> int:
    box = window.findChildren(QGroupBox, "console-combinations")[-1]
    return widget.mapTo(box, widget.rect().topLeft()).x()


def _y(window, widget) -> int:
    box = window.findChildren(QGroupBox, "console-combinations")[-1]
    return widget.mapTo(box, widget.rect().topLeft()).y()


def test_digits_are_squares_on_two_rows(env):
    window, _, _ = env
    digits = [_button(window, f"console-comb-digit-{d}") for d in range(10)]
    tdigits = [_button(window, f"console-comb-tdigit-{d}") for d in range(10)]
    for button in digits + tdigits:
        assert button.width() == button.height()
    assert len({button.width() for button in digits + tdigits}) == 1
    assert len({_y(window, b) for b in digits}) == 1
    assert len({_y(window, b) for b in tdigits}) == 1
    assert _y(window, tdigits[0]) > _y(window, digits[0])
    xs = [_x(window, b) for b in digits]
    assert xs == sorted(xs)


def test_columns_are_digits_then_number_then_steps(env):
    window, _, _ = env
    number = window.console_comb_number
    last_digit = _button(window, "console-comb-digit-9")
    plus = _button(window, "console-comb-next")
    assert _x(window, last_digit) + last_digit.width() <= _x(window, number)
    assert _x(window, number) + number.width() <= _x(window, plus)
    # + and - share a column; step and truncate rows are right of the number
    minus = _button(window, "console-comb-previous")
    assert _x(window, plus) == _x(window, minus)
    assert _y(window, minus) > _y(window, plus)
    for name in ("console-comb-step-1000", "console-comb-truncate-10"):
        assert _x(window, _button(window, name)) > _x(window, number)


def test_actions_span_the_number_bar_width(env):
    window, _, _ = env
    number = window.console_comb_number
    cancel = _button(window, "console-comb-cancel")
    reset = _button(window, "console-comb-reset")
    trigger = _button(window, "console-comb-trigger")
    assert _x(window, cancel) == _x(window, number)
    set_button = _button(window, "console-comb-set")
    assert (
        _x(window, set_button) + set_button.width()
        == _x(window, number) + number.width()
    )
    assert _y(window, cancel) > _y(window, window.console_comb_active)
    assert (_x(window, cancel) < _x(window, reset) < _x(window, trigger)
            < _x(window, set_button))


def test_left_panel_is_half_the_height_of_the_right_block(env):
    window, _, _ = env
    digits_top = _y(window, _button(window, "console-comb-digit-0"))
    tdigit = _button(window, "console-comb-tdigit-0")
    digits_bottom = _y(window, tdigit) + tdigit.height()
    steps_top = _y(window, _button(window, "console-comb-next"))
    cancel = _button(window, "console-comb-cancel")
    right_bottom = _y(window, cancel) + cancel.height()
    left = digits_bottom - digits_top
    right = right_bottom - steps_top
    assert abs(left * 2 - right) <= 8


def test_digit_click_still_calls_controller_and_pulses(env, monkeypatch):
    window, _, midi = env
    calls = []
    monkeypatch.setattr(
        window._combination_controller, "digit",
        lambda value, allow_save=True: calls.append(("digit", value, allow_save)),
    )
    pulses = []
    monkeypatch.setattr(
        midi, "pulse_control_output", lambda control_id: pulses.append(control_id)
    )
    _button(window, "console-comb-digit-3").click()
    assert calls == [("digit", 3, False)]
    assert pulses == [midi_control_id("combination", "digit", 3)]


def test_console_set_button_exists_and_is_checkable(env):
    window, _, _ = env
    set_button = _button(window, "console-comb-set")
    assert set_button.isCheckable() and set_button.text() == "Set"
    # Fourth in the Cancel / Reset / Trigger row.
    trigger = _button(window, "console-comb-trigger")
    assert _y(window, set_button) == _y(window, trigger)
    assert _x(window, set_button) >= _x(window, trigger) + trigger.width()
    number = window.console_comb_number
    assert (_x(window, set_button) + set_button.width()
            == _x(window, number) + number.width())


def test_set_then_digit_saves_combination(env, monkeypatch):
    window, organ, _ = env
    saved = []
    monkeypatch.setattr(organ, "save_combination", lambda n: saved.append(n))
    set_button = _button(window, "console-comb-set")
    set_button.click()
    assert window._combination_set_mode is True
    assert window.combination_set_checkbox.isChecked()
    _button(window, "console-comb-digit-7").click()
    assert saved == [7]
    assert not set_button.isChecked()
    assert not window.combination_set_checkbox.isChecked()
    assert window._combination_set_mode is False
    # Without Set a digit only selects.
    _button(window, "console-comb-digit-2").click()
    assert saved == [7]


def test_set_then_digit_reports_the_saved_slot(env, monkeypatch):
    window, organ, _ = env
    messages = []
    monkeypatch.setattr(window, "_application_status_changed", messages.append)
    window._combination_controller.adjust(1234, trigger=False)
    _button(window, "console-comb-set").click()
    _button(window, "console-comb-digit-7").click()
    assert 1237 in organ.state.combination_presets
    assert organ.state.selected_combination == 1237
    assert "Combination 1237 saved" in messages


def test_set_state_is_shared_between_tabs(env):
    window, _, _ = env
    set_button = _button(window, "console-comb-set")
    window.combination_set_checkbox.setChecked(True)
    assert set_button.isChecked() and window._combination_set_mode
    window.combination_set_checkbox.setChecked(False)
    assert not set_button.isChecked()
    set_button.setChecked(True)
    assert window.combination_set_checkbox.isChecked()
    # A rebuilt Console starts in the current state.
    window._console_build()
    assert _button(window, "console-comb-set").isChecked()


def test_number_field_is_centred(env):
    window, _, _ = env
    box = window.findChildren(QGroupBox, "console-combinations")[-1]
    number = window.console_comb_number
    number_centre = number.mapTo(box, number.rect().center()).x()
    assert abs(number_centre - box.rect().center().x()) <= 1


@pytest.mark.parametrize("width,low,high", [(1010, 26, 34), (1600, 35, 35)])
def test_digits_shrink_so_the_console_fits(env, width, low, high):
    window = env[0]
    window.resize(width, 800)
    window.show()
    _settle()
    side = _button(window, "console-comb-digit-0").width()
    assert low <= side <= high
    scroll = window._console_scroll
    assert scroll.widget().width() <= scroll.viewport().width()
    button = window.console_page.findChild(QPushButton, "concert-mode")
    right = button.mapTo(window.console_page, button.rect().topRight()).x()
    assert right < window.console_page.width()


@pytest.mark.parametrize("width", [640, 800, 960, 1600])
def test_narrow_second_window_keeps_the_whole_panel_visible(env, width):
    window = env[0]
    window._set_second_console(True)
    second = window.second_console
    view = second.view
    second.resize(width, 800)
    _settle()
    scroll = view._console_scroll
    assert scroll.widget().width() <= scroll.viewport().width()
    box = view.findChildren(QGroupBox, "console-combinations")[-1]

    def place(widget):
        point = widget.mapTo(box, widget.rect().topLeft())
        return point.x(), point.y()

    number = view.findChildren(QWidget, "console-comb-number")[-1]
    digit = view.findChildren(QPushButton, "console-comb-digit-0")[-1]
    plus = view.findChildren(QPushButton, "console-comb-next")[-1]
    for widget in (number, digit, plus,
                   view.findChildren(QPushButton, "console-comb-truncate-0")[-1]):
        assert 0 <= place(widget)[0]
        assert place(widget)[0] + widget.width() <= box.width()
    if width < 960 + 1:  # too narrow for one row: the number goes on top
        assert place(number)[1] + number.height() <= place(digit)[1]
        assert place(number)[1] + number.height() <= place(plus)[1]
    else:
        assert place(digit)[0] < place(number)[0] < place(plus)[0]


def test_panel_returns_to_one_row_when_widened(env):
    window = env[0]
    window.resize(800, 800)
    _settle()
    window.resize(1500, 900)
    _settle()
    number = window.console_comb_number
    digit = _button(window, "console-comb-digit-0")
    assert _x(window, digit) < _x(window, number)
    assert _y(window, digit) < _y(window, number) + number.height()
