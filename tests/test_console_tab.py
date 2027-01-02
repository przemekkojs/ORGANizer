"""Console tab tests (offscreen Qt)."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

import pytest  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.ui.main_window import MainWindow  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402
from tests.qt_support import dispose_window  # noqa: E402


from organizer.models import VoiceType, midi_control_id  # noqa: E402
from organizer.ui.console_layout import coupler_cells  # noqa: E402
from organizer.ui.console_sizes import ButtonSize  # noqa: E402


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def make_window(tmp_path, populate=None):
    _app()
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(
        organ,
        rtmidi_module=FakeRtMidi(["Device", "ORGANizer-Input", "ORGANizer-Output"]),
    )
    organ.create_empty_profile("Smoke")
    if populate:
        populate(organ)
    window = MainWindow(organ, midi)
    return window, organ, midi


def close(window, midi):
    dispose_window(window, midi)


@pytest.fixture
def env(tmp_path):
    def populate(organ):
        great = organ.add_keyboard("Great", "Manual", "great")
        swell = organ.add_keyboard("Swell", "Manual", "swell")
        organ.add_voice(great.object_id, "Principal 8")
        organ.add_voice(swell.object_id, "Gedackt 8")
        organ.create_general("Tutti")

    window, organ, midi = make_window(tmp_path, populate)
    yield window, organ, midi
    close(window, midi)


def test_tab_count_is_9(env):
    window, _, _ = env
    assert window.tab_widget.count() == 10  # incl. Engine and About


def test_render_all_skips_widgets_while_console_active(env):
    window, _, midi = env
    calls = {"voices": 0, "routes": 0}
    window._render_voices = lambda: calls.__setitem__("voices", calls["voices"] + 1)
    original = midi.refresh_engine_routes
    midi.refresh_engine_routes = lambda: (
        calls.__setitem__("routes", calls["routes"] + 1), original()
    )[1]
    window.tab_widget.setCurrentWidget(window.console_page)
    assert window._console_active()
    window._render_all()
    assert calls["voices"] == 0
    assert calls["routes"] >= 1
    assert window._widgets_stale is True


def test_leaving_console_renders_stale_widgets(env):
    window, _, _ = env
    count = {"n": 0}
    window._render_voices = lambda: count.__setitem__("n", count["n"] + 1)
    window.tab_widget.setCurrentWidget(window.console_page)
    window._render_all()
    assert count["n"] == 0
    window.tab_widget.setCurrentIndex(0)
    assert count["n"] == 1
    assert window._widgets_stale is False


from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from organizer.ui.widgets.console_toggle import (  # noqa: E402
    ConsoleToggle,
    GroupSwitchTile,
    IndicatorRow,
)


def test_indicator_count_and_order():
    _app()
    row = IndicatorRow(2)
    names = [i.objectName() for i in row.indicators]
    assert names == [
        "indicator-reed", "indicator-mixture", "indicator-crescendo",
        "indicator-general-0", "indicator-general-1",
    ]


def test_indicators_have_no_text():
    _app()
    from PySide6.QtWidgets import QLabel
    row = IndicatorRow(3)
    assert not row.findChildren(QLabel)
    assert not hasattr(row.reed, "text")


def test_indicators_ignore_clicks():
    _app()
    toggle = ConsoleToggle("X", "voice", 1)
    toggle.set_scale(100, 100)
    toggle.show()
    got = []
    toggle.clicked_toggle.connect(lambda: got.append(1))
    ind = toggle.indicators.reed
    assert ind.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    centre = ind.mapTo(toggle, ind.rect().center())
    QTest.mouseClick(ind, Qt.MouseButton.LeftButton)
    assert not ind.isChecked()
    toggle.indicators.set_states(True, False, False, [False])
    assert toggle.indicators.reed.isChecked()
    assert centre is not None


def test_toggle_click_emits_once():
    _app()
    toggle = ConsoleToggle("Principal", "voice", 0)
    toggle.set_scale(90, 60)
    toggle.show()
    got = []
    toggle.clicked_toggle.connect(lambda: got.append(1))
    QTest.mouseClick(toggle, Qt.MouseButton.LeftButton, pos=QPoint(45, 40))
    assert got == [1]


def test_toggle_min_size_90x60():
    _app()
    toggle = ConsoleToggle("X", "coupler", 0)
    toggle.set_scale(10, 10)
    assert toggle.width() == 90 and toggle.height() == 60
    assert toggle.minimumWidth() == 90 and toggle.minimumHeight() == 60


def test_toggle_scale_keeps_three_to_two():
    _app()
    toggle = ConsoleToggle("X", "voice", 0)
    for width in (90, 100, 123, 150):
        toggle.set_scale(width, round(width * 2 / 3))
        assert toggle.width() == width
        assert toggle.height() == round(width * 2 / 3)


def test_checked_property_updates():
    _app()
    toggle = ConsoleToggle("X", "voice", 0)
    toggle.set_checked(True)
    assert toggle.property("checked") is True and toggle.isChecked()
    assert toggle.property("role") == "voice"
    assert toggle.objectName() == "console-voice"


# ---------------------------------------------------------------- Task 6
from PySide6.QtGui import QFont  # noqa: E402
from organizer.models import VoiceType  # noqa: E402
from PySide6.QtWidgets import QPushButton, QWidget  # noqa: E402


def show_console(window):
    window.tab_widget.setCurrentWidget(window.console_page)
    return window.console_page


def toggles(window, role):
    return window.console_page.findChildren(QWidget, f"console-{role}")


def test_console_builds_all_sections(env):
    window, _, _ = env
    page = show_console(window)
    for name in (
        "console-profile-name", "console-combinations", "console-generals",
        "console-couplers", "console-voices", "console-bottom",
    ):
        assert page.findChild(QWidget, name) is not None, name


def test_profile_name_shown(env):
    window, _, _ = env
    show_console(window)
    assert window.console_profile_label.text() == "Smoke"
    assert (
        window.console_profile_label.font().capitalization()
        == QFont.Capitalization.AllUppercase
    )


def _show_large(window):
    window.resize(2560, 1440)
    window.show()
    show_console(window)
    QApplication.processEvents()
    window._console_apply_scale()
    QApplication.processEvents()


def test_switch_tiles_keep_30x30_whatever_the_grid_size(tmp_path):
    def populate(organ):
        kb = organ.add_keyboard("Great", "Manual", "great")
        for i in range(4):
            organ.add_voice(kb.object_id, f"V{i}")

    window, organ, midi = make_window(tmp_path, populate)
    try:
        _show_large(window)
        plan = window._console_plan
        assert plan.scroll is False and plan.toggle_w > 90
        voice = next(iter(window._console_voice_toggles.values()))[0]
        assert voice.size().width() == plan.toggle_w
        # R/M/A/F are fixed 30x30 letter tiles, independent of the grid size.
        assert window._console_canceler_toggles
        for toggle in window._console_canceler_toggles.values():
            assert toggle.width() == 30 and toggle.height() == 30
    finally:
        close(window, midi)


def test_coupler_grid_uses_plan_columns(tmp_path):
    def populate(organ):
        for name in ("A", "B", "C"):
            organ.add_keyboard(name, "Manual", name)

    window, organ, midi = make_window(tmp_path, populate)
    try:
        _show_large(window)
        couplers = toggles(window, "coupler")
        assert len(couplers) == len(organ.state.couplers) > 10
        plan = window._console_plan
        assert plan.scroll is False
        columns = plan.coupler_columns
        blocks = window._console_coupler_blocks
        # No per-row cap in a wide window: the largest block fits one row.
        assert columns == max(len(items) for _, items in blocks)
        for (grid, items), groups in zip(blocks, window._console_coupler_counts):
            positions = [grid.getItemPosition(grid.indexOf(t))[:2] for t in items]
            assert positions == coupler_cells(groups, columns)
        for toggle in couplers:
            assert toggle.height() == round(toggle.width() * 2 / 3)
    finally:
        close(window, midi)


def test_coupler_toggles_get_octave_variants(tmp_path):
    def populate(organ):
        for name in ("A", "B"):
            organ.add_keyboard(name, "Manual", name)

    window, organ, midi = make_window(tmp_path, populate)
    try:
        show_console(window)
        expected = {12: "coupler-super", 0: "coupler", -12: "coupler-sub"}
        seen = set()
        for coupler in organ.state.couplers:
            for toggle in window._console_coupler_toggles[coupler.key]:
                assert toggle._variant == (
                    expected[coupler.octave_shift] if coupler.mode == "all"
                    else f"coupler-{coupler.mode}")
                seen.add(toggle._variant)
        assert seen == set(expected.values()) | {"coupler-bass", "coupler-melody"}
    finally:
        close(window, midi)


def test_voice_group_flows_row_by_row_in_console_order(tmp_path):
    def populate(organ):
        kb = organ.add_keyboard("Great", "Manual", "great")
        organ.add_voice(kb.object_id, "Trompete", voice_type=VoiceType.REED, footage="8")
        for i in range(29):
            organ.add_voice(kb.object_id, f"V{i}")

    window, organ, midi = make_window(tmp_path, populate)
    try:
        show_console(window)
        kb_id = organ.state.keyboards[0].object_id
        group = window.console_page.findChild(QWidget, f"console-group-{kb_id}")
        voice_toggles = group.findChildren(QWidget, "console-voice")
        assert len(voice_toggles) == 30
        grid = group.layout().itemAt(3).layout()  # header, cancelers, divisionals, grid
        _, columns = window._console_voice_grids[0][0], window._console_plan.columns[0]
        assert columns >= 1
        placed = []
        for index in range(grid.count()):
            row, col, _, _ = grid.getItemPosition(index)
            placed.append((row, col, grid.itemAt(index).widget()))
        placed.sort(key=lambda item: (item[0], item[1]))
        # Row-major, only wraps after `columns` registers.
        assert [(r, c) for r, c, _ in placed] == [
            (i // columns, i % columns) for i in range(30)
        ]
        # Reeds stay together at the very end.
        labels = [w.name_label.text() for _, _, w in placed]
        assert labels[-1].startswith("Trompete")
    finally:
        close(window, midi)


def test_toggle_widths_never_below_90_and_fit_all_general_lamps(tmp_path):
    def populate(organ):
        kb = organ.add_keyboard("Great", "Manual", "great")
        organ.add_voice(kb.object_id, "V")
        for i in range(8):
            organ.create_general(f"G{i}")

    window, organ, midi = make_window(tmp_path, populate)
    try:
        show_console(window)
        toggle = next(iter(window._console_voice_toggles.values()))[0]
        assert toggle.width() >= 90 and toggle.height() >= 60
        row = toggle.indicators
        assert len(row.indicators) == 3 + len(organ.state.generals)
        needed = sum(i.width() for i in row.indicators)
        assert needed + 3 * (len(row.indicators) - 1) <= toggle.width()
        assert all(i.width() >= 12 for i in row.indicators)
    finally:
        close(window, midi)


def test_voice_toggle_colors_follow_type(env):
    window, organ, _ = env
    show_console(window)
    from organizer.ui.theming.manager import current_theme_manager
    manager = current_theme_manager()
    kinds = {}
    for toggles in window._console_voice_toggles.values():
        kinds[toggles[0]._variant] = toggles[0].on_color().name()
    assert kinds
    for variant, name in kinds.items():
        assert name == manager.color(f"toggle_on_{variant}").name()


def test_group_order_buttons_reorder_display_only(env):
    window, organ, _ = env
    show_console(window)
    ids = [k.object_id for k in organ.state.keyboards]
    first = window.console_page.findChild(QWidget, f"console-group-{ids[0]}")
    last = window.console_page.findChild(QWidget, f"console-group-{ids[1]}")
    assert not first.findChild(QPushButton, "console-group-prev").isEnabled()
    assert last.findChild(QPushButton, "console-group-next").isEnabled() is False
    last.findChild(QPushButton, "console-group-prev").click()
    assert organ.console_keyboard_order() == [ids[1], ids[0]]
    assert [k.object_id for k in organ.state.keyboards] == ids
    first = window.console_page.findChild(QWidget, f"console-group-{ids[1]}")
    assert not first.findChild(QPushButton, "console-group-prev").isEnabled()


def test_hr_button_lit_without_general_and_turns_generals_off(env):
    window, organ, _ = env
    show_console(window)
    hr = window.console_page.findChild(QPushButton, "console-general-hr")
    g0 = window.console_page.findChild(QPushButton, "console-general-0")
    assert hr.isChecked() and not g0.isChecked()
    assert window.console_page.findChild(QWidget, "console-steering-hand") is None
    organ.active_general_id = organ.state.generals[0].general_id
    window._console_refresh()
    assert not hr.isChecked() and g0.isChecked()
    got = []
    window._trigger_general = lambda gid, enabled: got.append((gid, enabled))
    hr.click()
    assert got == [(organ.state.generals[0].general_id, False)]


def test_click_voice_toggles_model(env):
    window, organ, _ = env
    show_console(window)
    voice = next(iter(organ.state.voices.values()))
    toggle = window._console_voice_toggles[voice.voice_id][0]
    calls = []
    original = organ.set_voice_enabled
    organ.set_voice_enabled = lambda vid, enabled: (
        calls.append((vid, enabled)), original(vid, enabled)
    )[1]
    toggle.clicked_toggle.emit()
    # The model changes when the engine confirms; the request is what we assert.
    assert calls == [(voice.voice_id, True)]


def test_empty_organ_builds(tmp_path):
    window, organ, midi = make_window(tmp_path)
    try:
        show_console(window)
        assert window._console_built
        assert not toggles(window, "voice") and not toggles(window, "coupler")
    finally:
        close(window, midi)


def test_shared_voice_in_two_groups(tmp_path):
    def populate(organ):
        a = organ.add_keyboard("A", "Manual", "a")
        b = organ.add_keyboard("B", "Manual", "b")
        voice = organ.add_voice(a.object_id, "Shared")
        organ.assign_voice(b.object_id, voice.voice_id)

    window, organ, midi = make_window(tmp_path, populate)
    try:
        show_console(window)
        voice = next(iter(organ.state.voices.values()))
        assert len(window._console_voice_toggles[voice.voice_id]) == 2
    finally:
        close(window, midi)


def test_combination_buttons_present(env):
    window, _, _ = env
    page = show_console(window)
    names = {b.objectName() for b in page.findChildren(QPushButton)}
    for d in range(10):
        assert f"console-comb-digit-{d}" in names
        assert f"console-comb-tdigit-{d}" in names
    for step in (10, 100, 1000, -10, -100, -1000):
        assert f"console-comb-step-{step}" in names
    for divisor in (10, 100, 1000, 0):
        assert f"console-comb-truncate-{divisor}" in names
    for n in ("cancel", "reset", "trigger", "previous", "next"):
        assert f"console-comb-{n}" in names


def test_console_digit_selects_without_saving_when_set_is_off(env):
    # The Console now has its own Set button (test_console_combinations.py
    # covers Set + digit); with Set off a digit only selects.
    window, organ, _ = env
    page = show_console(window)
    voice = next(iter(organ.state.voices.values()))
    organ.set_voice_enabled(voice.voice_id, True)
    assert window._combination_set_mode is False
    before = dict(organ.combination_states(4).voice_states)
    page.findChild(QPushButton, "console-comb-digit-4").click()
    assert organ.combination_states(4).voice_states == before
    assert organ.state.selected_combination == 4


# ---------------------------------------------------------------- Task 7
def test_state_change_updates_button_without_rebuild(env):
    window, organ, _ = env
    show_console(window)
    voice = next(iter(organ.state.voices.values()))
    toggle = window._console_voice_toggles[voice.voice_id][0]
    voice.enabled = True
    voice.crescendo_enabled = True
    organ.state.generals[0].voice_states[voice.voice_id] = True
    window._console_refresh()
    assert window._console_voice_toggles[voice.voice_id][0] is toggle
    assert toggle.isChecked()
    assert toggle.indicators.crescendo.isChecked()
    # A General that includes the voice but is not active only hints (dim).
    assert not toggle.indicators.generals[0].isChecked()
    assert toggle.indicators.generals[0].isHint()
    organ.active_general_id = organ.state.generals[0].general_id
    window._console_refresh()
    assert toggle.indicators.generals[0].isChecked()
    assert not toggle.indicators.generals[0].isHint()


def test_added_voice_triggers_rebuild(env):
    window, organ, _ = env
    show_console(window)
    before = len(window._console_voice_toggles)
    organ.add_voice(organ.state.keyboards[0].object_id, "New")
    window._console_refresh()
    assert len(window._console_voice_toggles) == before + 1


def test_general_added_rebuilds_indicator_rows(env):
    window, organ, _ = env
    show_console(window)
    toggle = next(iter(window._console_voice_toggles.values()))[0]
    assert len(toggle.indicators.generals) == 1
    organ.create_general("Second")
    window._console_refresh()
    toggle = next(iter(window._console_voice_toggles.values()))[0]
    assert len(toggle.indicators.generals) == 2
    assert window.console_page.findChild(QPushButton, "console-general-1")


def test_refresh_ignored_when_console_inactive(env):
    window, organ, _ = env
    show_console(window)
    window.tab_widget.setCurrentIndex(0)
    built = window._console_fingerprint_value
    organ.add_voice(organ.state.keyboards[0].object_id, "New")
    window._console_refresh()
    assert window._console_fingerprint_value == built


def test_combination_number_display_follows_controller(env):
    window, _, _ = env
    show_console(window)
    window._combination_controller.adjust(42, trigger=False)
    assert window.console_comb_number.text() == "0042"
    window._combination_controller.trigger()
    assert "0042" in window.console_comb_active.text()


def test_active_general_checks_hr_and_general_button(env):
    window, organ, _ = env
    show_console(window)
    organ.active_general_id = organ.state.generals[0].general_id
    window._console_refresh()
    assert not window.console_page.findChild(QPushButton, "console-general-hr").isChecked()
    assert window.console_page.findChild(QPushButton, "console-general-0").isChecked()


# ---------------------------------------------------------------- Task 8
def test_console_end_to_end(env):
    window, organ, _ = env
    window.tab_widget.setCurrentWidget(window.console_page)
    page = window.console_page
    voice = next(iter(organ.state.voices.values()))
    calls = []
    original = organ.set_voice_enabled
    organ.set_voice_enabled = lambda vid, enabled: (
        calls.append((vid, enabled)), original(vid, enabled)
    )[1]
    page.findChild(QPushButton, "console-comb-tdigit-3").click()
    assert organ.state.selected_combination == 3
    assert window._combination_controller.active == 3
    assert window.console_comb_number.text() == "0003"
    window._console_voice_toggles[voice.voice_id][0].clicked_toggle.emit()
    assert calls == [(voice.voice_id, True)]
    window.tab_widget.setCurrentIndex(0)
    assert window._widgets_stale is False
    window.tab_widget.setCurrentWidget(window.console_page)
    assert window._console_built
    assert window.console_comb_number.text() == "0003"


# ------------------------------------------------------------ Console fixes
def test_big_toggle_follows_hand_register_only(env):
    window, organ, _ = env
    show_console(window)
    voice = next(iter(organ.state.voices.values()))
    voice.enabled = False
    voice.crescendo_enabled = True  # effective on, hand off
    window._console_refresh()
    toggle = window._console_voice_toggles[voice.voice_id][0]
    assert not toggle.isChecked()
    assert toggle.indicators.crescendo.isChecked()
    calls = []
    original = organ.set_voice_enabled
    organ.set_voice_enabled = lambda vid, enabled: (
        calls.append((vid, enabled)), original(vid, enabled)
    )[1]
    toggle.clicked_toggle.emit()
    assert calls == [(voice.voice_id, True)]


def test_general_switches_trigger_generals(env):
    window, organ, _ = env
    page = show_console(window)
    switch = page.findChild(QPushButton, "console-general-0")
    assert switch is not None and not switch.isChecked()
    got = []
    window._trigger_general = lambda gid, enabled: got.append((gid, enabled))
    switch.click()
    assert got == [(organ.state.generals[0].general_id, True)]
    organ.active_general_id = organ.state.generals[0].general_id
    window._console_refresh()
    assert switch.isChecked()


def test_console_sliders_send_values(tmp_path):
    def populate(organ):
        organ.add_keyboard("G", "Manual", "g")
        organ.add_controller("Swell", "Swell Pedal", "g", 11)

    window, organ, midi = make_window(tmp_path, populate)
    try:
        page = show_console(window)
        cell = page.findChild(QWidget, "console-swell-0")
        from PySide6.QtWidgets import QSlider
        slider = cell.findChild(QSlider)
        assert slider.isEnabled()
        slider.setValue(64)
        assert organ.state.swells[0].value == 64
    finally:
        close(window, midi)


def test_console_shows_current_state_when_returning_to_tab(env):
    window, organ, _ = env
    show_console(window)
    window.tab_widget.setCurrentIndex(0)
    voice = next(iter(organ.state.voices.values()))
    voice.enabled = True
    voice.crescendo_enabled = True
    show_console(window)
    toggle = window._console_voice_toggles[voice.voice_id][0]
    assert toggle.isChecked()
    assert toggle.indicators.crescendo.isChecked()


# --- cancelers -------------------------------------------------------------

@pytest.fixture
def canceler_env(tmp_path):
    from organizer.models import VoiceType

    def populate(organ):
        great = organ.add_keyboard("Great", "Manual", "great")
        organ.add_voice(great.object_id, "Trompete", VoiceType.REED, "8")
        organ.add_voice(great.object_id, "Mixtur", VoiceType.MIXTURE)

    window, organ, midi = make_window(tmp_path, populate)
    yield window, organ, midi
    close(window, midi)


def test_console_general_canceler_row_sits_between_couplers_and_voices(canceler_env):
    window, _, _ = canceler_env
    page = show_console(window)
    root = page.findChild(QWidget, "console-content").layout()
    names = [root.itemAt(i).widget().objectName() for i in range(root.count()) if root.itemAt(i).widget()]
    assert names.index("console-couplers") + 1 == names.index("console-floating")
    assert names.index("console-floating") + 1 == names.index("console-cancelers-general")
    assert names.index("console-cancelers-general") + 1 == names.index("console-voices")
    assert toggles(window, "canceler-general-reed")
    assert toggles(window, "canceler-general-mixture")
    assert toggles(window, "canceler-general-anches")
    assert toggles(window, "canceler-general-fonds")


def test_console_group_canceler_row_is_above_voice_grid(canceler_env):
    window, organ, _ = canceler_env
    page = show_console(window)
    great = organ.state.keyboards[0]
    group = page.findChild(QWidget, f"console-group-{great.object_id}")
    reed = group.findChild(QWidget, "console-canceler-reed")
    voice = group.findChild(QWidget, "console-voice")
    assert reed is not None and voice is not None
    layout = group.layout()
    row_index = next(
        i for i in range(layout.count())
        if layout.itemAt(i).widget() is not None
        and layout.itemAt(i).widget().findChild(QWidget, "console-canceler-reed")
    )
    grid_index = next(
        i for i in range(layout.count())
        if layout.itemAt(i).layout() is not None
        and layout.itemAt(i).layout().indexOf(voice) >= 0
    )
    assert row_index == 1 and grid_index == 3  # header, cancelers, divisionals, grid


def test_console_canceler_toggle_engages_and_lights_reed_indicator(canceler_env):
    window, organ, _ = canceler_env
    show_console(window)
    great = organ.state.keyboards[0]
    reed = next(v for v in organ.state.voices.values() if v.voice_type.value == "reed")
    mixture = next(v for v in organ.state.voices.values() if v.voice_type.value == "mixture")
    window._console_canceler_toggles[("reed", great.object_id)].clicked_toggle.emit()
    assert organ.canceler_state("reed", great.object_id) is True
    assert window._console_canceler_toggles[("reed", great.object_id)].isChecked()
    reed_toggle = window._console_voice_toggles[reed.voice_id][0]
    mixture_toggle = window._console_voice_toggles[mixture.voice_id][0]
    assert reed_toggle.indicators.reed.isChecked()
    assert not reed_toggle.indicators.mixture.isChecked()
    assert not mixture_toggle.indicators.reed.isChecked()
    assert reed_toggle.isChecked() == reed.enabled


def test_console_group_row_has_four_letter_tiles_without_dots(canceler_env):
    window, organ, _ = canceler_env
    page = show_console(window)
    great = organ.state.keyboards[0]
    row = page.findChild(QWidget, f"console-cancelers-{great.object_id}")
    tiles = row.findChildren(GroupSwitchTile)
    assert [t.text() for t in tiles] == ["R", "M", "A", "F", "C", "O", "S"]
    assert not row.findChildren(ConsoleToggle)
    general = page.findChild(QWidget, "console-cancelers-general-row")
    assert [t.text() for t in general.findChildren(GroupSwitchTile)] == [
        "R", "M", "A", "F", "C", "O", "RV"  # RV: Random Voices, apart
    ]


def test_console_anches_tile_calls_set_group_and_updates_voice(tmp_path):
    from organizer.models import VoiceType

    def populate(organ):
        great = organ.add_keyboard("Great", "Manual", "great")
        organ.add_voice(great.object_id, "Prinzipal", VoiceType.PRINCIPAL, "8")
        organ.add_voice(great.object_id, "Oboe", VoiceType.REED, "8", anches=True)

    window, organ, midi = make_window(tmp_path, populate)
    try:
        show_console(window)
        great = organ.state.keyboards[0]
        oboe = next(v for v in organ.state.voices.values() if v.anches)
        tile = window._console_canceler_toggles[("anches", great.object_id)]
        fonds = window._console_canceler_toggles[("fonds", great.object_id)]
        assert tile.isChecked() and fonds.isChecked()  # checked = group sounds
        calls = []
        real = organ.set_group
        organ.set_group = lambda *a: calls.append(a) or real(*a)
        tile.clicked_toggle.emit()
        assert calls == [("anches", great.object_id, False)]
        assert organ.group_state("anches", great.object_id) is False
        assert not tile.isChecked() and fonds.isChecked()
        assert oboe.cancelled is True
        assert window._console_voice_toggles[oboe.voice_id][0].isChecked() == oboe.enabled
        window._console_canceler_toggles[("anches", "general")].clicked_toggle.emit()
        assert organ.group_state("anches", "general") is False
    finally:
        close(window, midi)


def test_reed_lamp_ignores_group_switches_and_follows_the_r_canceler(tmp_path):
    from organizer.models import VoiceType

    def populate(organ):
        great = organ.add_keyboard("Great", "Manual", "great")
        organ.add_voice(great.object_id, "Oboe", VoiceType.REED, "8", anches=True)

    window, organ, midi = make_window(tmp_path, populate)
    try:
        show_console(window)
        great = organ.state.keyboards[0]
        oboe = next(iter(organ.state.voices.values()))
        lamp = window._console_voice_toggles[oboe.voice_id][0].indicators.reed
        organ.set_group("anches", great.object_id, False)
        window._console_refresh()
        assert oboe.cancelled and not lamp.isChecked()
        organ.set_canceler("reed", great.object_id, True)
        window._console_refresh()
        assert lamp.isChecked()
    finally:
        close(window, midi)


def test_one_voice_groups_fit_their_canceler_rows_side_by_side(tmp_path):
    # Every keyboard group is headed by a row of seven 30px switches (246 px),
    # so a group with one register must still be planned that wide: groups must not
    # overlap or run past the viewport in a narrow window.
    names = ["Great", "Swell", "Choir", "Solo", "Echo"]

    def populate(organ):
        for name in names:
            kb = organ.add_keyboard(name, "Manual", name.lower())
            organ.add_voice(kb.object_id, f"{name} 8")

    window, organ, midi = make_window(tmp_path, populate)
    try:
        # Tall enough not to scroll: with "I B" / "I M" a coupler block of five
        # keyboards no longer fits two lines at this width.
        window.resize(1400, 3600)
        window.show()
        show_console(window)
        QApplication.processEvents()
        window._console_apply_scale()
        QApplication.processEvents()
        plan = window._console_plan
        assert plan.scroll is False
        groups = [
            window.console_page.findChild(QWidget, f"console-group-{kb.object_id}")
            for kb in organ.state.keyboards
        ]
        rows = [
            window.console_page.findChild(
                QWidget, f"console-cancelers-{kb.object_id}"
            )
            for kb in organ.state.keyboards
        ]
        for row in rows:
            tiles = row.findChildren(GroupSwitchTile)
            assert len(tiles) == 7
            assert all(t.width() == 30 and t.height() == 30 for t in tiles)
        spans = sorted(
            (g.mapTo(window.console_page, QPoint(0, 0)).x(), g.width())
            for g in groups
        )
        for (x, w), (next_x, _w) in zip(spans, spans[1:]):
            assert x + w <= next_x
        for group, row in zip(groups, rows):
            assert row.sizeHint().width() <= group.width()
        viewport = window._console_scroll.viewport()
        last_x, last_w = spans[-1]
        right = window.console_page.mapTo(
            viewport, QPoint(last_x + last_w, 0)
        ).x()
        assert right <= viewport.width()
    finally:
        close(window, midi)


# --- Fonds / Anches / Accessoires groups and coupler blocks ----------------

from PySide6.QtWidgets import QGridLayout, QLabel  # noqa: E402


def _grid(window, name):
    return window.console_page.findChild(QGridLayout, name)


def _grid_toggles(grid):
    return [grid.itemAt(i).widget() for i in range(grid.count())]


def _fixed_spacers(column):
    return [
        column.itemAt(i) for i in range(column.count())
        if column.itemAt(i).spacerItem() is not None
        and column.itemAt(i).spacerItem().sizeHint().height() > 0
    ]


@pytest.fixture
def groups_env(tmp_path):
    from organizer.models import VoiceType

    def populate(organ):
        great = organ.add_keyboard("Great", "Manual", "great")
        organ.add_keyboard("Swell", "Manual", "swell")
        organ.add_voice(great.object_id, "Prinzipal", VoiceType.PRINCIPAL, "8")
        organ.add_voice(great.object_id, "Trompete", VoiceType.REED, "8", anches=True)
        organ.add_voice(great.object_id, "Mixtur", VoiceType.MIXTURE)
        organ.create_general("Tutti")
        organ.create_general("Plenum")

    window, organ, midi = make_window(tmp_path, populate)
    yield window, organ, midi
    close(window, midi)


def _voice_named(organ, name):
    return next(v for v in organ.state.voices.values() if v.name == name)


def test_console_groups_split_fonds_anches_accessoires(groups_env):
    window, organ, _ = groups_env
    show_console(window)
    kid = organ.state.keyboards[0].object_id
    fonds = _grid(window, f"console-fonds-{kid}")
    anches = _grid(window, f"console-anches-{kid}")
    accessoires = _grid(window, f"console-accessoires-{kid}")
    assert fonds is not None and anches is not None and accessoires is not None
    toggles_by_name = {
        name: window._console_voice_toggles[_voice_named(organ, name).voice_id][0]
        for name in ("Prinzipal", "Trompete", "Mixtur")
    }
    assert _grid_toggles(fonds) == [toggles_by_name["Prinzipal"], toggles_by_name["Mixtur"]]
    assert _grid_toggles(anches) == [toggles_by_name["Trompete"]]
    tremolo = _grid_toggles(accessoires)[:1]  # the section's switches follow
    assert tremolo == window._console_tremolo_toggles[kid]
    assert tremolo[0].name_label.text() == "Tremolo"
    # Stacked under the header and the R/M/A/F row, in this order.
    column = window.console_page.findChild(QWidget, f"console-group-{kid}").layout()
    order = [column.indexOf(g) for g in (fonds, anches, accessoires)]
    assert 1 < order[0] < order[1] < order[2]
    assert len(_fixed_spacers(column)) == 2  # Fonds | Anches | Accessoires


def test_console_shows_no_group_labels(groups_env):
    window, _, _ = groups_env
    show_console(window)
    texts = {
        label.text().strip().lower()
        for label in window.console_page.findChildren(QLabel)
    }
    assert not texts & {"fonds", "anches", "accessoires"}


def test_empty_anches_group_is_omitted_without_a_gap(groups_env):
    window, organ, _ = groups_env
    show_console(window)
    swell = organ.state.keyboards[1].object_id
    assert _grid(window, f"console-anches-{swell}") is None
    assert _grid(window, f"console-fonds-{swell}") is None  # no voices at all
    assert _grid(window, f"console-accessoires-{swell}") is not None
    column = window.console_page.findChild(QWidget, f"console-group-{swell}").layout()
    assert _fixed_spacers(column) == []


def test_anches_change_moves_the_voice_between_groups(groups_env):
    window, organ, _ = groups_env
    show_console(window)
    kid = organ.state.keyboards[0].object_id
    prinzipal = _voice_named(organ, "Prinzipal")
    organ.update_voice(prinzipal.voice_id, anches=True)
    window._console_refresh()
    toggle = window._console_voice_toggles[prinzipal.voice_id][0]
    assert toggle in _grid_toggles(_grid(window, f"console-anches-{kid}"))
    assert toggle not in _grid_toggles(_grid(window, f"console-fonds-{kid}"))


def test_console_tremolo_tile_toggles_the_model_and_shows_lamps(groups_env):
    window, organ, _ = groups_env
    show_console(window)
    kid = organ.state.keyboards[0].object_id
    tile = window._console_tremolo_toggles[kid][0]
    assert not tile.isChecked()
    tile.clicked_toggle.emit()
    assert organ.tremolo_enabled(kid) is True
    assert tile.isChecked()
    assert all(t.isChecked() for t in window._tremolo_toggles.get(kid, []))
    tile.clicked_toggle.emit()
    assert organ.tremolo_enabled(kid) is False and not tile.isChecked()

    organ.state.tremolos[kid].crescendo_enabled = True
    tutti, plenum = organ.state.generals
    organ.set_general_tremolo_state(tutti.general_id, kid, True)
    organ.set_general_tremolo_state(plenum.general_id, kid, True)
    organ.active_general_id = tutti.general_id
    window._console_refresh()
    tile = window._console_tremolo_toggles[kid][0]
    lamps = tile.indicators
    assert lamps.crescendo.isChecked()
    assert lamps.generals[0].isChecked() and not lamps.generals[0].isHint()
    assert not lamps.generals[1].isChecked() and lamps.generals[1].isHint()
    assert not lamps.reed.isChecked() and not lamps.mixture.isChecked()
    swell = organ.state.keyboards[1].object_id
    other = window._console_tremolo_toggles[swell][0].indicators
    assert not other.crescendo.isChecked()
    assert not any(g.isChecked() or g.isHint() for g in other.generals)


def test_tremolo_tile_scales_with_the_plan(groups_env):
    window, organ, _ = groups_env
    _show_large(window)
    plan = window._console_plan
    assert window._console_tremolo_toggles
    for tiles in window._console_tremolo_toggles.values():
        for tile in tiles:
            assert tile.width() == plan.toggle_w
    # Short groups start at the left edge like the first one (not spread).
    kid = organ.state.keyboards[0].object_id
    page = window.console_page
    lefts = [
        _grid_toggles(_grid(window, f"console-{key}-{kid}"))[0].mapTo(page, QPoint(0, 0)).x()
        for key in ("fonds", "anches", "accessoires")
    ]
    assert len(set(lefts)) == 1


_SHIFTS = (0, 12, -12)


def _expected_blocks(organ):
    order = organ.console_keyboard_order()
    rank = {kid: i for i, kid in enumerate(order)}
    blocks = []
    for destination in order:
        block = [c for c in organ.state.couplers if c.destination_id == destination]
        # Plain couplers by octave then source, then melody/bass per source.
        block.sort(key=lambda c: (
            (0, _SHIFTS.index(c.octave_shift), rank[c.source_id])
            if c.mode == "all"
            else (1, rank[c.source_id], c.mode == "bass")))
        if block:
            blocks.append((destination, [c.key for c in block]))
    return blocks


def _shown_blocks(window, organ):
    shown = []
    for kid in organ.console_keyboard_order():
        grid = _grid(window, f"console-coupler-block-{kid}")
        if grid is None:
            continue
        keys = [
            next(
                key for key, items in window._console_coupler_toggles.items()
                if toggle in items
            )
            for toggle in _grid_toggles(grid)
        ]
        shown.append((kid, keys))
    return shown


@pytest.fixture
def coupler_env(tmp_path):
    def populate(organ):
        for name in ("I", "II", "P"):
            organ.add_keyboard(name, "Manual", name.lower())

    window, organ, midi = make_window(tmp_path, populate)
    yield window, organ, midi
    close(window, midi)


def test_coupler_blocks_follow_the_console_keyboard_order(coupler_env):
    window, organ, _ = coupler_env
    show_console(window)
    ids = [k.object_id for k in organ.state.keyboards]
    shown = _shown_blocks(window, organ)
    assert [kid for kid, _ in shown] == ids
    assert shown == _expected_blocks(organ)
    assert sum(len(keys) for _, keys in shown) == len(organ.state.couplers)
    window.console_page.findChild(
        QWidget, f"console-group-{ids[2]}"
    ).findChild(QPushButton, "console-group-prev").click()
    assert organ.console_keyboard_order() == [ids[0], ids[2], ids[1]]
    shown = _shown_blocks(window, organ)
    assert [kid for kid, _ in shown] == [ids[0], ids[2], ids[1]]
    assert shown == _expected_blocks(organ)


def test_each_coupler_block_starts_a_new_row(coupler_env):
    window, organ, _ = coupler_env
    _show_large(window)
    plan = window._console_plan
    assert plan.scroll is False
    page = window.console_page
    columns = plan.coupler_columns
    assert columns >= 1
    previous_bottom = None
    for kid, groups in zip(organ.console_keyboard_order(),
                           window._console_coupler_counts):
        grid = _grid(window, f"console-coupler-block-{kid}")
        tiles = _grid_toggles(grid)
        positions = [grid.getItemPosition(grid.indexOf(t))[:2] for t in tiles]
        assert positions == coupler_cells(groups, columns)
        tops = [t.mapTo(page, QPoint(0, 0)).y() for t in tiles]
        if previous_bottom is not None:
            assert min(tops) > previous_bottom
        previous_bottom = max(top + t.height() for top, t in zip(tops, tiles))


def test_console_tiles_follow_the_saved_button_size(tmp_path):
    from organizer.ui.console_sizes import ButtonSize
    from organizer.ui.theming.settings import UiSettings

    _app()
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(
        organ,
        rtmidi_module=FakeRtMidi(["Device", "ORGANizer-Input", "ORGANizer-Output"]),
    )
    organ.create_empty_profile("Sizes")
    great = organ.add_keyboard("Great", "Manual", "great")
    organ.add_voice(great.object_id, "Principal 8")
    settings = UiSettings(tmp_path / "ui.json")
    settings.save_register_button_size(ButtonSize.COMPACT)
    window = MainWindow(organ, midi, ui_settings=settings)
    try:
        window.tab_widget.setCurrentWidget(window.console_page)
        window.resize(1400, 900)
        window._console_build()
        toggle = next(iter(window._console_voice_toggles.values()))[0]
        assert (toggle.width(), toggle.height()) == (45, 45)
        before = window._console_fingerprint()
        settings.save_register_button_size(ButtonSize.LARGE)
        assert window._console_fingerprint() != before
        window._apply_register_button_size()
        toggle = next(iter(window._console_voice_toggles.values()))[0]
        assert (toggle.width(), toggle.height()) == (90, 90)
    finally:
        close(window, midi)


def test_console_c_tile_silences_couplers_and_resyncs_routes(tmp_path):
    def populate(organ):
        organ.add_keyboard("Great", "Manual", "great")
        organ.add_keyboard("Swell", "Manual", "swell")

    window, organ, midi = make_window(tmp_path, populate)
    try:
        show_console(window)
        coupler = next(c for c in organ.state.couplers
                       if c.switch_kind == "couplers" and c.mode == "all")
        coupler.enabled = True
        synced = []
        midi.sync_couplers = lambda state=None: synced.append(True)
        tile = toggles(window, "canceler-general-couplers")[0]
        tile.click()
        assert organ.group_state("couplers", "general") is False
        assert tile.isChecked() is False
        assert coupler.enabled and coupler.cancelled
        assert synced
    finally:
        close(window, midi)


@pytest.mark.parametrize("kind,resyncs", [
    ("couplers", True), ("octaves", True), ("anches", False),
    ("fonds", False), ("reed", False), ("mixture", False)])
def test_only_coupler_switches_resync_routes(tmp_path, kind, resyncs):
    def populate(organ):
        organ.add_keyboard("Great", "Manual", "great")
        organ.add_keyboard("Swell", "Manual", "swell")

    window, organ, midi = make_window(tmp_path, populate)
    try:
        show_console(window)
        synced = []
        midi.sync_couplers = lambda state=None: synced.append(True)
        toggles(window, f"canceler-general-{kind}")[0].click()
        assert bool(synced) is resyncs
        # the same switch pressed on a MIDI button
        synced.clear()
        control_id = midi_control_id("canceler", kind, "general")
        window._assignment_message_received(
            "pad", [0x90, 1, 127],
            not organ.midi_control_states()[control_id], [control_id])
        assert bool(synced) is resyncs
    finally:
        close(window, midi)


@pytest.mark.parametrize("size", list(ButtonSize))
def test_console_switch_tiles_stay_inside_a_one_register_group(tmp_path, size):
    def populate(organ):
        great = organ.add_keyboard("Great", "Manual", "great")
        organ.add_voice(great.object_id, "Gamba", VoiceType.STRING, "8")

    window, organ, midi = make_window(tmp_path, populate)
    try:
        window._ui_settings.save_register_button_size(size)
        window._apply_register_button_size()
        window.resize(1200, 800)
        window.show()
        show_console(window)
        QApplication.processEvents()
        group = toggles(window, f"group-{organ.state.keyboards[0].object_id}")[0]
        tiles = group.findChildren(GroupSwitchTile)
        assert len(tiles) == 7
        for tile in tiles:
            right = tile.mapTo(group, tile.rect().topRight()).x()
            assert right < group.width()
    finally:
        close(window, midi)


def test_coupler_groups_are_set_apart(tmp_path):
    def populate(organ):
        organ.add_keyboard("Great", "Manual", "great")
        organ.add_keyboard("Swell", "Manual", "swell")

    window, organ, midi = make_window(tmp_path, populate)
    try:
        window.resize(1900, 1000)
        window.show()
        show_console(window)
        QApplication.processEvents()
        window._console_apply_scale()
        QApplication.processEvents()
        great = organ.state.keyboards[0]
        couplers = [c for c in organ.state.couplers
                    if c.destination_id == great.object_id]
        def left(shift, source_is_great):
            coupler = next(
                c for c in couplers
                if c.mode == "all" and c.octave_shift == shift
                and (c.source_id == great.object_id) is source_is_great)
            toggle = window._console_coupler_toggles[coupler.key][0]
            return toggle.x(), toggle.x() + toggle.width()

        first_unison, second_unison = left(0, True), left(0, False)
        first_super = left(12, True)
        assert second_unison[0] - first_unison[1] == 4
        assert first_super[0] - second_unison[1] == 8
    finally:
        close(window, midi)

def test_group_switch_tile_is_accent_when_checked():
    _app()
    from organizer.ui.theming.manager import current_theme_manager
    tile = GroupSwitchTile("R")
    tile.set_checked(True)
    assert tile.fill_color() == QColor(current_theme_manager().color("accent"))


def test_menu_bar_buttons_and_controller_switches_use_accent():
    styles = Path(__file__).parents[1] / "organizer" / "styles" / "components"
    chrome = (styles / "chrome.qss").read_text(encoding="utf-8")
    console = (styles / "console.qss").read_text(encoding="utf-8")
    blocks = [chrome.split(f'QToolButton[role="{role}"]{state} {{')[1].split("\n}")[0]
              for role in ("panic", "rescan") for state in ("", ":hover")]
    blocks.append(console.split(
        "QPushButton#console-controller-toggle:checked {")[1].split("\n}")[0])
    for block in blocks:
        assert "{{accent}}" in block
        assert "{{error}}" not in block and "{{toggle_on}}" not in block
