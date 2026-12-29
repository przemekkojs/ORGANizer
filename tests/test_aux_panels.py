"""The section's switches on Registers and in the Generals and Crescendo
matrices."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QCheckBox, QGroupBox, QLabel, QWidget  # noqa: E402

import edition  # noqa: E402
from organizer.models import midi_control_id  # noqa: E402
from organizer.models.aux_registers import accessory_key, couple_key, stop_key  # noqa: E402
from organizer.models.sample_ref import SampleVoiceRef  # noqa: E402
from organizer.ui.panels import aux_menu  # noqa: E402
from tests.test_console_tab import close, make_window  # noqa: E402

STOP = stop_key(257)


def _populate(organ):
    great = organ.add_keyboard("Great", "Manual", "great")
    organ.add_keyboard("Pedal", "Pedal", "pedal")
    organ.add_voice(great.object_id, "Principal 8")
    organ.create_general("Tutti")
    organ.add_crescendo_stage()
    organ.add_crescendo_stage()


@pytest.fixture
def env(tmp_path):
    window, organ, midi = make_window(tmp_path, _populate)
    window._message_timer.stop()
    organ.state.engine_mode = "synth"
    window._render_all()
    yield window, organ, midi
    close(window, midi)


def _kid(organ, name="Great"):
    return next(k.object_id for k in organ.state.keyboards if k.name == name)


def _keys(organ):
    great = _kid(organ)
    return STOP, couple_key(great), accessory_key("glocken", great)


def _tab(window, title):
    for index in range(window.tab_widget.count()):
        if window.tab_widget.tabText(index) == title:
            window.tab_widget.setCurrentIndex(index)
            return
    raise AssertionError(title)


def _box(window, key) -> QCheckBox:
    """The Registers checkbox of a switch."""
    return window._aux_toggles[key][0]


def test_registers_lists_accessories_per_keyboard(env):
    window, organ, _ = env
    _tab(window, "Registers")

    def labels(name):
        group = window.findChild(QGroupBox, f"voices-group-{_kid(organ, name)}")
        section = group.findChild(QWidget, "voices-section-accessoires")
        return [box.text() for box in section.findChildren(QCheckBox)]

    assert labels("Great") == [
        "Tremolo", "Zimbelstern", "Glocken", "Celesta", "Xylophone", "Tubular bells"]
    assert labels("Pedal") == [
        "Tremolo", "Zimbelstern", "Orage", "Grancassa", "Tubular bells"]
    assert _box(window, _keys(organ)[2]).objectName() == f"aux-{_keys(organ)[2]}"


def test_registers_has_the_floating_division_card(env):
    window, organ, _ = env
    _tab(window, "Registers")
    card = window.findChild(QGroupBox, "voices-floating")
    assert card.title() == "Floating Division"
    assert [box.text() for box in card.findChildren(QCheckBox)] == [
        "Chamade 16'", "Chamade 8'", "Chamade 4'", "Tuba 8'", "Tuba 4'",
        "Great", "Pedal"]
    assert "Couple to" in [label.text() for label in card.findChildren(QLabel)]


@pytest.mark.parametrize("index", [0, 1, 2], ids=["stop", "coupler", "accessory"])
def test_registers_toggle(env, index):
    window, organ, _ = env
    _tab(window, "Registers")
    key = _keys(organ)[index]
    window.reset_render_stats()
    _box(window, key).setChecked(True)
    assert organ.aux_enabled(key)
    _box(window, key).setChecked(False)
    assert not organ.aux_enabled(key)
    assert window.render_stats == {}


def test_registers_offers_the_aux_menu_and_says_unavailable(env, monkeypatch):
    window, organ, _ = env
    attached = []
    monkeypatch.setattr(
        aux_menu, "attach_aux_menu",
        lambda _window, widget, key: attached.append((widget.objectName(), key)))
    organ.state.engine_mode = "off"
    window._render_all()
    _tab(window, "Registers")
    assert sorted(key for _name, key in attached) == sorted(organ.state.aux)
    assert all(name == f"aux-{key}" for name, key in attached)
    assert _box(window, STOP).text() == "Chamade 8' (Unavailable)"


@pytest.mark.parametrize("index", [0, 1, 2], ids=["stop", "coupler", "accessory"])
def test_a_midi_press_updates_the_checkbox(env, index):
    window, organ, _ = env
    _tab(window, "Registers")
    key = _keys(organ)[index]
    window._assignment_message_received(
        "great", [0x90, 60, 127], True, [midi_control_id("aux", key)])
    assert organ.aux_enabled(key)
    assert _box(window, key).isChecked()


def test_a_recall_updates_the_checkbox(env):
    window, organ, _ = env
    _tab(window, "Registers")
    organ.set_aux_enabled(STOP, True)
    organ.save_combination(3)
    organ.set_aux_enabled(STOP, False)
    window._render_all()
    organ.set_selected_combination(3)
    window._combination_controller.trigger()
    window._sync_combination_toggles({}, {})
    assert _box(window, STOP).isChecked()


def test_a_divisional_updates_the_checkbox(env):
    window, organ, _ = env
    _tab(window, "Registers")
    great, key = _kid(organ), _keys(organ)[2]
    organ.set_aux_enabled(key, True)
    organ.save_divisional(organ.state.selected_combination, great, 0)
    organ.set_aux_enabled(key, False)
    window._render_all()
    window._press_divisional(great, 0)
    assert _box(window, key).isChecked()


@pytest.mark.parametrize("index", [0, 1, 2], ids=["stop", "coupler", "accessory"])
def test_general_matrix_cell(env, index):
    window, organ, _ = env
    _tab(window, "Generals")
    key = _keys(organ)[index]
    general = organ.state.generals[0]
    window.reset_render_stats()
    window.generals_matrix.cell(general.general_id, "aux", key).setChecked(True)
    assert general.aux_states[key] is True
    window.generals_matrix.cell(general.general_id, "aux", key).setChecked(False)
    assert general.aux_states[key] is False
    assert window.render_stats == {}


@pytest.mark.parametrize("index", [0, 1, 2], ids=["stop", "coupler", "accessory"])
def test_crescendo_matrix_cell_cascades(env, index):
    window, organ, _ = env
    _tab(window, "Crescendo")
    key = _keys(organ)[index]
    first, second = (stage.stage_id for stage in organ.state.crescendo_stages)
    window.reset_render_stats()
    window.crescendo_matrix.cell(first, "aux", key).setChecked(True)
    assert [s.aux_actions.get(key) for s in organ.state.crescendo_stages] == [True, True]
    assert window.crescendo_matrix.cell(second, "aux", key).isChecked()
    assert window.render_stats == {}
    window._add_crescendo_stage()
    added = organ.state.crescendo_stages[-1].stage_id
    assert window.crescendo_matrix.cell(added, "aux", key).isChecked()


def test_the_matrices_have_the_sections(env):
    window, organ, _ = env
    _tab(window, "Generals")
    texts = [label.text() for label in window.generals_matrix.findChildren(QLabel)]
    assert "Accessoires" in texts and "Floating Division" in texts
    assert "Great: Glocken" in texts and "Couple to Pedal" in texts
    assert "Chamade 8'" in texts and "Pedal: Orage" in texts
    organ.state.engine_mode = "off"
    window._render_all()
    texts = [label.text() for label in window.generals_matrix.findChildren(QLabel)]
    assert "Chamade 8' (Unavailable)" in texts
    _tab(window, "Crescendo")
    texts = [label.text() for label in window.crescendo_matrix.findChildren(QLabel)]
    assert "Floating Division" in texts and "Great: Glocken (Unavailable)" in texts


def test_an_aux_change_by_a_general_leaves_the_combination(env):
    window, organ, _ = env
    general = organ.state.generals[0]
    organ.set_general_aux_state(general.general_id, STOP, True)
    organ.set_selected_combination(4)
    window._combination_controller.trigger()
    assert window._combination_controller.active == 4
    heard = []
    organ.add_aux_listener(heard.append)
    window._trigger_general(general.general_id, True)
    assert window._combination_controller.active is None
    assert heard == [STOP]


def test_a_controller_only_edition_lists_none(tmp_path, monkeypatch):
    monkeypatch.setattr(edition, "SYNTH", False)
    monkeypatch.setattr(edition, "SAMPLER", False)
    window, organ, midi = make_window(tmp_path, _populate)
    try:
        _tab(window, "Registers")
        assert window.findChild(QGroupBox, "voices-floating") is None
        assert window._aux_toggles == {}
        for title, matrix in (("Generals", "generals_matrix"),
                              ("Crescendo", "crescendo_matrix")):
            _tab(window, title)
            texts = [label.text()
                     for label in getattr(window, matrix).findChildren(QLabel)]
            assert "Floating Division" not in texts and "Accessoires" not in texts
    finally:
        close(window, midi)


def test_a_floating_stop_keeps_its_parameters_dialog(env):
    """Its voice is one of the section's, not one of the user's."""
    window, organ, _ = env
    closed = []

    class _Dialog:
        voice = organ.state.fixed_voices[257]

        def close(self):
            closed.append(True)

    window._synth_dialogs[257] = _Dialog()
    window._close_stale_synth_dialogs()
    assert not closed
    window._synth_dialogs.clear()


def test_new_pipes_of_a_floating_stop_reload_the_samples(env, monkeypatch):
    window, organ, _ = env
    reloads = []
    monkeypatch.setattr(window.sound_service, "reload_samples",
                        lambda: reloads.append(True))
    organ.state.fixed_voices[257].sample = SampleVoiceRef("trumpet", "set/trumpet.voice")
    window._library_voices_changed({"trumpet"})
    assert reloads == [True]


@pytest.mark.parametrize("title", ["Generals", "Crescendo"])
def test_a_sample_status_change_redraws_the_matrices(env, title):
    """An accessory's "(Unavailable)" depends on what the engine could read."""
    window, _organ, _midi = env
    _tab(window, title)
    window.reset_render_stats()
    window.sound_service.sampler_status_changed.emit()
    assert window.render_stats.get(title.upper()) == 1


def test_a_noise_library_voice_gives_a_floating_stop_no_role(env):
    window, organ, _midi = env
    stop = organ.state.voice(257)
    window._apply_sample_choice(stop, SampleVoiceRef("set", "noise"), "stop")
    assert stop.sample is not None and stop.noise_role is None
    with pytest.raises(ValueError):
        organ.set_voice_noise_role(257, "stop")
