"""The Floating Division panel and the accessories on the Console."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QWidget  # noqa: E402

import edition  # noqa: E402
from organizer.models.aux_registers import accessory_key, couple_key, stop_key  # noqa: E402
from organizer.ui.panels import aux_menu  # noqa: E402
from organizer.ui.widgets.console_toggle import ConsoleToggle  # noqa: E402
from tests.test_console_tab import close, make_window  # noqa: E402

STOP_IDS = (256, 257, 258, 259, 260)


def _populate(organ):
    great = organ.add_keyboard("Great", "Manual", "great")
    organ.add_keyboard("Swell", "Manual", "swell")
    organ.add_keyboard("Pedal", "Pedal", "pedal")
    organ.add_voice(great.object_id, "Principal 8")
    organ.create_general("Tutti")


@pytest.fixture
def env(tmp_path):
    window, organ, midi = make_window(tmp_path, _populate)
    organ.state.engine_mode = "synth"
    window.tab_widget.setCurrentWidget(window.console_page)
    yield window, organ, midi
    close(window, midi)


def _kid(organ, name):
    return next(k.object_id for k in organ.state.keyboards if k.name == name)


def _tile(window, name) -> ConsoleToggle:
    return window._console_view.findChild(ConsoleToggle, name)


def _click(window, name):
    _tile(window, name).clicked_toggle.emit()


def test_the_panel_has_the_stops_and_a_coupler_per_keyboard(env):
    window, organ, _ = env
    panel = window._console_view.findChild(QWidget, "console-floating")
    assert panel.title() == "Floating Division"
    assert [_tile(window, f"console-stop-{i}").name_label.text() for i in STOP_IDS] == [
        "Chamade 16'", "Chamade 8'", "Chamade 4'", "Tuba 8'", "Tuba 4'"]
    for name in ("Great", "Swell", "Pedal"):
        tile = panel.findChild(ConsoleToggle, f"console-couple-{_kid(organ, name)}")
        assert tile.name_label.text() == name
    assert any(label.text() == "Couple to"
               for label in panel.findChildren(QWidget) if hasattr(label, "text"))
    assert panel.findChild(
        ConsoleToggle, "console-couple-all").name_label.text() == "All keyboards"
    assert _tile(window, "console-floating-b").name_label.text() == "B"
    assert _tile(window, "console-floating-m").name_label.text() == "M"
    assert len(panel.findChildren(ConsoleToggle)) == 11


def test_accessories_follow_the_tremolo_and_fit_the_keyboard(env):
    window, organ, _ = env

    def names(keyboard):
        kid = _kid(organ, keyboard)
        grid = window._console_view.findChild(
            QWidget, f"console-group-{kid}").findChild(
            object, f"console-accessoires-{kid}")
        return [grid.itemAt(i).widget().name_label.text() for i in range(grid.count())]

    assert names("Great") == [
        "Tremolo", "Zimbelstern", "Glocken", "Celesta", "Xylophone", "Tubular bells"]
    assert names("Pedal") == [
        "Tremolo", "Zimbelstern", "Orage", "Grancassa", "Tubular bells"]
    assert _tile(window, f"console-acc-glocken-{_kid(organ, 'Pedal')}") is None


def test_clicking_toggles_the_model(env):
    window, organ, _ = env
    great = _kid(organ, "Great")
    for name, key in (
        ("console-stop-257", stop_key(257)),
        (f"console-couple-{great}", couple_key(great)),
        (f"console-acc-glocken-{great}", accessory_key("glocken", great)),
    ):
        _click(window, name)
        assert organ.aux_enabled(key) and _tile(window, name).isChecked()
        _click(window, name)
        assert not organ.aux_enabled(key) and not _tile(window, name).isChecked()


def test_general_and_crescendo_lamps(env):
    window, organ, _ = env
    key = stop_key(257)
    general = organ.state.generals[0]
    organ.set_general_aux_state(general.general_id, key, True)
    organ.set_aux_enabled(key, False)
    organ.state.aux[key].crescendo_enabled = True
    window._console_refresh()
    lamps = _tile(window, "console-stop-257").indicators
    assert lamps.crescendo.isChecked()
    assert lamps.generals[0].isHint() and not lamps.generals[0].isChecked()
    other = _tile(window, "console-stop-256").indicators
    assert not other.crescendo.isChecked() and not other.generals[0].isHint()
    window._console_trigger_general(general.general_id)
    assert _tile(window, "console-stop-257").indicators.generals[0].isChecked()
    assert not _tile(window, "console-stop-257").isChecked()  # hand state only


def test_unavailable_tiles_say_so(env):
    window, organ, _ = env
    organ.state.engine_mode = "off"
    window._console_refresh()
    great = _kid(organ, "Great")
    for name, text in (
        ("console-stop-257", "Chamade 8' (Unavailable)"),
        (f"console-couple-{great}", "Great (Unavailable)"),
        (f"console-acc-glocken-{great}", "Glocken (Unavailable)"),
    ):
        assert _tile(window, name).name_label.text() == text
    organ.state.engine_mode = "synth"
    window._console_refresh()
    assert _tile(window, "console-stop-257").name_label.text() == "Chamade 8'"


def test_every_switch_gets_the_aux_menu(env, monkeypatch):
    window, organ, _ = env
    attached = []
    monkeypatch.setattr(
        aux_menu, "attach_aux_menu",
        lambda _window, widget, key: attached.append((widget.objectName(), key)))
    window._console_rebuild_all()
    great = _kid(organ, "Great")
    assert ("console-stop-257", stop_key(257)) in attached
    assert (f"console-couple-{great}", couple_key(great)) in attached
    assert (f"console-acc-bells-{great}", accessory_key("bells", great)) in attached
    assert len(attached) == len(organ.state.aux)


def test_the_second_window_has_accessories_but_no_panel(env):
    window, organ, _ = env
    window.second_console_action.setChecked(True)
    main, second = window._console_view, window.second_console.view
    assert second.findChild(QWidget, "console-floating") is None
    assert main.findChild(QWidget, "console-floating") is not None
    pedal = _kid(organ, "Pedal")
    assert second.findChild(ConsoleToggle, f"console-acc-orage-{pedal}") is not None
    # The panel couples every keyboard, those of the other window included.
    assert main.findChild(ConsoleToggle, f"console-couple-{pedal}") is not None


def test_a_controller_only_edition_shows_none(tmp_path, monkeypatch):
    monkeypatch.setattr(edition, "SYNTH", False)
    monkeypatch.setattr(edition, "SAMPLER", False)
    window, organ, midi = make_window(tmp_path, _populate)
    try:
        window.tab_widget.setCurrentWidget(window.console_page)
        view = window._console_view
        assert view.findChild(QWidget, "console-floating") is None
        assert [t.objectName() for t in view.findChildren(ConsoleToggle)
                if "-acc-" in t.objectName()] == []
    finally:
        close(window, midi)


def test_the_console_still_fits_at_1280x720(env):
    window, _, _ = env
    window.resize(1280, 720)
    window.show()
    window._console_apply_scale()
    plan = window._console_plan
    assert plan.toggle_w >= 90 and len(plan.columns) == 3
    widths = {t.width() for t in window._console_view.findChildren(ConsoleToggle)
              if t.objectName().startswith(("console-stop-", "console-acc-"))}
    assert widths == {plan.toggle_w}


def test_the_division_can_be_switched_off(env):
    from PySide6.QtWidgets import QCheckBox

    window, organ, _ = env
    window.tab_widget.setCurrentIndex(1)  # Keyboards
    box = window.findChild(QCheckBox, "keyboards-floating-enabled")
    assert box.isChecked()
    box.setChecked(False)
    assert not organ.state.floating_enabled
    window.tab_widget.setCurrentWidget(window.console_page)
    assert window._console_view.findChild(QWidget, "console-floating") is None
    organ.set_floating_enabled(True)
    window._console_refresh()
    assert window._console_view.findChild(QWidget, "console-floating") is not None


def test_the_switch_is_saved_only_when_off(env):
    from organizer.models import OrganState

    _, organ, _ = env
    assert "floating_enabled" not in organ.state.to_dict()
    organ.set_floating_enabled(False)
    data = organ.state.to_dict()
    assert data["floating_enabled"] is False
    assert not OrganState.from_dict(data).floating_enabled
    data["floating_enabled"] = "no"
    assert OrganState.from_dict(data).floating_enabled
