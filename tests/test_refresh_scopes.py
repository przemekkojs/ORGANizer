"""Each user action re-renders only the panels whose data it changes.

A panel is "requested" by an action when it was rendered (``render_stats``)
or left dirty for its hidden tab. Every row says why its panels show the
changed data; a missing panel would leave that tab stale."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

from organizer.models import midi_control_id  # noqa: E402
from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.ui.main_window import MainWindow  # noqa: E402
from organizer.ui.render_scope import PANEL_TAB_KEYS, Panel  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402
from tests.qt_support import dispose_window  # noqa: E402

K, C, CR, G, V, CO, P, E = (
    Panel.KEYBOARDS,
    Panel.CONTROLLERS,
    Panel.CRESCENDO,
    Panel.GENERALS,
    Panel.VOICES,
    Panel.COMBINATIONS,
    Panel.PROFILES,
    Panel.ENGINE,
)
ALL = set(Panel)
# Panels that show voices, couplers or keyboard names: Registers (voice rows,
# coupler grid), the Crescendo stage matrix and the Generals matrix.
REGISTER_VIEWS = {V, CR, G}

PANELS = "organizer.ui.panels."


def _populate(organ):
    great = organ.add_keyboard("Great", "Manual", "great")
    organ.add_keyboard("Swell", "Manual", "swell")
    organ.add_voice(great.object_id, "Principal 8")
    organ.add_controller("Swell", "Swell Pedal", "great", 11)
    organ.add_general_swell("General Swell", "great", 14)
    organ.add_controller("Crescendo", "Crescendo", "great", 12)
    organ.add_controller("Combinations", "Combinations", "combo", 13)
    organ.create_general("Tutti")
    organ.add_crescendo_stage()
    organ.create_crescendo_config("Cresc B")
    organ.create_combination_config("Set B")


@pytest.fixture
def env(tmp_path):
    QApplication.instance() or QApplication([])
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(
        organ,
        rtmidi_module=FakeRtMidi(["Device", "ORGANizer-Input", "ORGANizer-Output"]),
    )
    organ.create_empty_profile("Scopes")
    _populate(organ)
    organ.create_profile("Other")  # a second profile to load/delete
    window = MainWindow(organ, midi)
    window._message_timer.stop()
    yield window, organ, midi, tmp_path
    dispose_window(window, midi)


def _accept(*_args, **_kwargs):
    return True


def _text(value):
    return lambda *_args, **_kwargs: (value, True)


class _Dialog:
    """Stand-in for the add dialogs: accepted with fixed values."""

    def __init__(self, *_args, **_kwargs):
        self.keyboard_name = "Choir"
        self.keyboard_type = "Manual"
        self.object_name = "New"
        self.device_id = "choir"
        self.cc = 20

    def exec(self):
        return QDialog.DialogCode.Accepted

    def get_values(self):
        return ("Flute 4", None, None)


def _voice_dialog(*args, **kwargs):
    from organizer.models import VoiceType

    dialog = _Dialog(*args, **kwargs)
    dialog.get_values = lambda: ("Flute 4", VoiceType.FLUTE, "4'", False)
    return dialog


def _keyboard(organ, name="Great"):
    return next(item for item in organ.state.keyboards if item.name == name)


def _voice(organ):
    return next(iter(organ.state.voices.values()))


def _swell(organ):
    return organ.state.swells[0]


def _general(organ):
    return organ.state.generals[0]


def _config_id(configs, name):
    return next(item["config_id"] for item in configs if item["name"] == name)


# --- actions: each takes (window, organ, monkeypatch, tmp_path) -------------

def add_keyboard(w, o, mp, _t):
    mp.setattr(PANELS + "keyboards_panel.AddKeyboardDialog", _Dialog)
    w._add_keyboard()


def rename_keyboard(w, o, mp, _t):
    mp.setattr(PANELS + "keyboards_panel.ask_text", _text("Hauptwerk"))
    w._rename_keyboard(_keyboard(o))


def move_console_keyboard(w, o, mp, _t):
    w._console_move_group(o.state.keyboards[1].object_id, -1)


def remove_keyboard(w, o, mp, _t):
    mp.setattr(PANELS + "keyboards_panel.confirm_delete", _accept)
    w._remove_keyboard(_keyboard(o))


def change_keyboard_device(w, o, mp, _t):
    w._change_keyboard_device(_keyboard(o), "other")


def change_keyboard_swell(w, o, mp, _t):
    w._change_keyboard_swell(_keyboard(o), _swell(o).object_id)


def change_keyboard_position(w, o, mp, _t):
    w._change_keyboard_position(_keyboard(o), "depth", "far")


def change_voice_width(w, o, mp, _t):
    w._width_changed(next(iter(o.state.voices)), 40)


def add_swell(w, o, mp, _t):
    mp.setattr(PANELS + "controllers_panel.AddControllerDialog", _Dialog)
    w._add_controller("Swell")


def add_general_swell(w, o, mp, _t):
    mp.setattr(PANELS + "controllers_panel.AddControllerDialog", _Dialog)
    w._add_general_swell()


def rename_swell(w, o, mp, _t):
    mp.setattr(PANELS + "controllers_panel.ask_text", _text("Box"))
    w._rename_controller("Swell", _swell(o))


def remove_swell(w, o, mp, _t):
    mp.setattr(PANELS + "controllers_panel.confirm_delete", _accept)
    w._remove_controller("Swell", _swell(o))


def scan_swell_cc(w, o, mp, _t):
    w._pending_scan_target = ("controller", _swell(o))
    from midi.device import MidiDeviceInfo

    info = MidiDeviceInfo("great", "Great", "Great", None, 0, None)
    w._scan_result("CC scan", info, [0xB0, 21, 0])


def rename_crescendo_device(w, o, mp, _t):
    mp.setattr(PANELS + "controllers_panel.ask_text", _text("Roller"))
    w._rename_controller("Crescendo", o.state.crescendo)


def remove_combinations_device(w, o, mp, _t):
    mp.setattr(PANELS + "controllers_panel.confirm_delete", _accept)
    w._remove_controller("Combinations", o.state.combinations)


def add_voice(w, o, mp, _t):
    mp.setattr(PANELS + "voices_panel.VoiceDialog", _voice_dialog)
    w._add_voice(_keyboard(o))


def edit_voice(w, o, mp, _t):
    mp.setattr(PANELS + "voices_panel.VoiceDialog", _voice_dialog)
    w._edit_voice(_voice(o))


def toggle_group_switch(w, o, mp, _t):
    w._group_toggled("anches", "general", False)


def remove_voice(w, o, mp, _t):
    mp.setattr(PANELS + "voices_panel.confirm_delete", _accept)
    w._remove_voice(_keyboard(o), _voice(o))


def assign_existing_voice(w, o, mp, _t):
    mp.setattr(
        PANELS + "voices_panel.ask_item",
        lambda _parent, _title, _label, labels, _index: (labels[0], True),
    )
    w._assign_existing_voice(_keyboard(o, "Swell"))


def add_general(w, o, mp, _t):
    mp.setattr(PANELS + "generals_panel.ask_text", _text("Plenum"))
    w._add_general()


def rename_general(w, o, mp, _t):
    w._rename_general(_general(o).general_id, "Full")


def trigger_general(w, o, mp, _t):
    w._trigger_general(_general(o).general_id, True)


def delete_general(w, o, mp, _t):
    mp.setattr(PANELS + "generals_panel.confirm_delete", _accept)
    w._delete_general(_general(o).general_id)


def create_crescendo_config(w, o, mp, _t):
    mp.setattr(PANELS + "crescendo_panel.ask_text", _text("Cresc C"))
    w._create_crescendo_config()


def rename_crescendo_config(w, o, mp, _t):
    mp.setattr(PANELS + "crescendo_panel.ask_text", _text("Cresc Z"))
    w._rename_crescendo_config(
        _config_id(o.crescendo_configurations, "Cresc B")
    )


def load_crescendo_config(w, o, mp, _t):
    other = next(
        item["config_id"]
        for item in o.crescendo_configurations
        if item["config_id"] != o.active_crescendo_id
    )
    w._load_crescendo_config(other)


def delete_crescendo_config(w, o, mp, _t):
    mp.setattr(PANELS + "crescendo_panel.confirm_delete", _accept)
    w._delete_crescendo_config(o.active_crescendo_id)


def delete_inactive_crescendo_config(w, o, mp, _t):
    mp.setattr(PANELS + "crescendo_panel.confirm_delete", _accept)
    w._delete_crescendo_config(
        next(
            item["config_id"]
            for item in o.crescendo_configurations
            if item["config_id"] != o.active_crescendo_id
        )
    )


def add_crescendo_stage(w, o, mp, _t):
    w._add_crescendo_stage()


def remove_crescendo_stage(w, o, mp, _t):
    mp.setattr(PANELS + "crescendo_panel.confirm_delete", _accept)
    w._remove_crescendo_stage(o.state.crescendo_stages[-1].stage_id)


def invalid_crescendo_route(w, o, mp, _t):
    w._set_crescendo_route(
        o.state.crescendo_stages[0].stage_id,
        "voice",
        _voice(o).voice_id,
        int(Qt.CheckState.PartiallyChecked.value),
    )


def create_combination_config(w, o, mp, _t):
    mp.setattr(PANELS + "combinations_panel.ask_text", _text("Set C"))
    w._create_combination_config()


def load_combination_config(w, o, mp, _t):
    other = next(
        item["config_id"]
        for item in o.combination_configurations
        if item["config_id"] != o.active_combination_id
    )
    w._load_combination_config(other)


def rename_combination_config(w, o, mp, _t):
    mp.setattr(PANELS + "combinations_panel.ask_text", _text("Set Z"))
    w._rename_combination_config(
        _config_id(o.combination_configurations, "Set B")
    )


def delete_combination_config(w, o, mp, _t):
    mp.setattr(PANELS + "combinations_panel.confirm_delete", _accept)
    w._delete_combination_config(o.active_combination_id)


def devices_changed(w, o, mp, _t):
    w._devices_changed()


def general_applied_by_engine(w, o, mp, _t):
    w._control_state_changed(
        midi_control_id("general", _general(o).general_id), 1, True
    )


def swell_active_applied_by_engine(w, o, mp, _t):
    w._control_state_changed(
        midi_control_id("controller-active", "Swell", _swell(o).object_id),
        0,
        True,
    )


def crescendo_active_applied_by_engine(w, o, mp, _t):
    w._control_state_changed(
        midi_control_id(
            "controller-active", "Crescendo", o.state.crescendo.object_id
        ),
        0,
        True,
    )


def toggle_swell_active(w, o, mp, _t):
    w._update_controller("Swell", _swell(o), active=not _swell(o).active)


def toggle_crescendo_active(w, o, mp, _t):
    crescendo = o.state.crescendo
    w._update_controller("Crescendo", crescendo, active=not crescendo.active)


def console_toggle_crescendo_active(w, o, mp, _t):
    w._console_toggle_controller_active("Crescendo", o.state.crescendo)


def general_pressed_on_device(w, o, mp, _t):
    w._assignment_message_received(
        "great",
        [0x90, 60, 127],
        True,
        [midi_control_id("general", _general(o).general_id)],
    )


def _stop_general_cell(o):
    return (_general(o).general_id, "aux", "stop:257")


def aux_general_cell(w, o, mp, _t):
    general_id, kind, key = _stop_general_cell(o)
    w._set_general_route_state(general_id, kind, key, True)


def aux_crescendo_cell(w, o, mp, _t):
    w._set_crescendo_route(
        o.state.crescendo_stages[0].stage_id,
        "aux",
        f"couple:{_keyboard(o).object_id}",
        int(Qt.CheckState.Checked.value),
    )


def aux_toggle(w, o, mp, _t):
    w._aux_toggled(f"acc:glocken:{_keyboard(o).object_id}", True)


def aux_pressed_on_device(w, o, mp, _t):
    w._assignment_message_received(
        "great",
        [0x90, 60, 127],
        True,
        [midi_control_id("aux", f"acc:glocken:{_keyboard(o).object_id}")],
    )


def change_engine_volume(w, o, mp, _t):
    w.engine_volume.setValue(w.engine_volume.value() // 2)


def change_engine_mode(w, o, mp, _t):
    w.engine_mode.setCurrentIndex(w.engine_mode.findData("off"))


def change_temperament(w, o, mp, _t):
    w.engine_temperament.setCurrentIndex(
        w.engine_temperament.findData("vallotti")
    )


def change_tuning_a4(w, o, mp, _t):
    w.engine_tuning.setValue(442.0)
    w._engine_tuning_debounce.timeout.emit()


def rename_profile(w, o, mp, _t):
    mp.setattr(PANELS + "profiles_panel.ask_text", _text("Renamed"))
    w._rename_profile()


def create_profile(w, o, mp, _t):
    mp.setattr(PANELS + "profiles_panel.ask_text", _text("Copy"))
    w._create_profile()


def create_empty_profile(w, o, mp, _t):
    mp.setattr(PANELS + "profiles_panel.ask_text", _text("Blank"))
    mp.setattr(PANELS + "profiles_panel.confirm", _accept)
    w._create_empty_profile()


def _select_other_profile(w, o):
    other = next(
        item["profile_id"]
        for item in o.list_profiles()
        if item["profile_id"] != o.active_profile_id
    )
    w.profile_selector.setCurrentIndex(w.profile_selector.findData(other))


def load_profile(w, o, mp, _t):
    mp.setattr(PANELS + "profiles_panel.confirm", _accept)
    _select_other_profile(w, o)
    w._load_selected_profile()


def delete_profile(w, o, mp, _t):
    mp.setattr(PANELS + "profiles_panel.confirm", _accept)
    _select_other_profile(w, o)
    w._delete_profile()


def import_configuration(w, o, mp, tmp_path):
    path = tmp_path / "export.json"
    o.export_configuration(str(path))

    class _Files:
        @staticmethod
        def getOpenFileName(*_args, **_kwargs):
            return str(path), ""

    mp.setattr(PANELS + "profiles_panel.QFileDialog", _Files)
    w._import_configuration()


# (action, expected panels, why)
CASES = [
    (aux_toggle, set(), "hand toggle: the checkboxes sync themselves"),
    (aux_general_cell, set(), "the matrix cell already shows it"),
    (aux_crescendo_cell, set(), "the matrix cascades in place"),
    (aux_pressed_on_device, {V},
     "Registers section switches follow a device press"),
    (add_keyboard, {K} | REGISTER_VIEWS,
     "keyboard card; new coupler slots and voice section on Registers, "
     "Crescendo and Generals matrices"),
    (rename_keyboard, {K} | REGISTER_VIEWS,
     "keyboard name is on its card, coupler labels, voice groups, matrices"),
    (move_console_keyboard, {V},
     "Registers coupler blocks follow the Console keyboard order"),
    (remove_keyboard, {K} | REGISTER_VIEWS,
     "card, its couplers and voice section disappear everywhere"),
    (change_keyboard_device, {K},
     "device combo/status on the card only: Generals availability is "
     "keyboard/host based, not device based"),
    (change_keyboard_swell, {K},
     "swell picker on the card only; the Console rebuilds via its fingerprint"),
    (change_keyboard_position, set(), "only its own combo shows the position"),
    (change_voice_width, set(), "the width sliders of the voice sync themselves"),
    (add_swell, {C, K},
     "Swell card; General Swell cards and keyboard swell pickers list the Swells"),
    (add_general_swell, {C}, "General Swell card on the Swells tab"),
    (rename_swell, {C, K},
     "Swell card, General Swell checkbox labels, keyboard swell pickers"),
    (remove_swell, {C, K},
     "Swell card, General Swell checkboxes, keyboard swell pickers"),
    (scan_swell_cc, {C}, "Swell card device/CC"),
    (rename_crescendo_device, {CR}, "Crescendo card only"),
    (remove_combinations_device, {CO}, "Combinations device card"),
    (add_voice, REGISTER_VIEWS, "voice row, Crescendo/Generals matrix row"),
    (edit_voice, REGISTER_VIEWS, "voice label/type in rows and matrices"),
    (remove_voice, REGISTER_VIEWS, "voice row and matrix rows removed"),
    (toggle_group_switch, {V},
     "A/F tiles of the Registers canceler rows; Console tiles sync in "
     "_console_refresh; voice rows only show the user's toggle"),
    (assign_existing_voice, REGISTER_VIEWS,
     "voice appears in another keyboard section everywhere"),
    (add_general, {G}, "Generals matrix column"),
    (rename_general, {G}, "Generals matrix header"),
    (trigger_general, {G, V},
     "active General in the matrix; Registers coupler 'General' boxes"),
    (delete_general, {G, V},
     "matrix column; an active General's Registers coupler 'General' boxes"),
    (create_crescendo_config, {CR}, "Crescendo configuration selector"),
    (rename_crescendo_config, {CR}, "Crescendo configuration selector"),
    (load_crescendo_config, ALL,
     "replaces the OrganState object: every panel's widgets hold old objects"),
    (delete_crescendo_config, ALL,
     "deleting the active config replaces the OrganState object"),
    (delete_inactive_crescendo_config, {CR},
     "only the configuration selector; the stages stay"),
    (add_crescendo_stage, set(),
     "matrix column, stage label and coupler 'Crescendo' boxes change in "
     "place"),
    (remove_crescendo_stage, set(),
     "matrix column, stage label and coupler 'Crescendo' boxes change in "
     "place"),
    (invalid_crescendo_route, {CR}, "reset the stage matrix checkbox"),
    (create_combination_config, {CO}, "combination set selector"),
    (load_combination_config, {CO}, "combination set selector/name"),
    (rename_combination_config, {CO}, "combination set selector"),
    (delete_combination_config, {CO}, "combination set selector"),
    (devices_changed, {K, C, CR, CO, G},
     "device combos/status on every device card; Generals availability"),
    (general_applied_by_engine, {G, V},
     "active General; Registers coupler 'General' boxes"),
    (swell_active_applied_by_engine, {C}, "Swell 'Active' box"),
    (crescendo_active_applied_by_engine, {CR, V},
     "Crescendo 'Active' box; Registers coupler 'Crescendo' boxes"),
    (toggle_swell_active, {C}, "Swell 'Active' box"),
    (toggle_crescendo_active, {CR, V},
     "Crescendo 'Active' box; Registers coupler 'Crescendo' boxes"),
    (console_toggle_crescendo_active, {CR, V},
     "Console toggle: the Crescendo tab's 'Active' box must follow"),
    (general_pressed_on_device, {G, V},
     "active General; Registers coupler 'General' boxes"),
    (change_engine_volume, set(),
     "Engine widgets change in place; no organ data changes"),
    (change_engine_mode, {CR, G, E, V},
     "Generals availability and the section rows of both matrices depend "
     "on whether this app plays; the Engine "
     "tab's selectable temperaments and status; Registers show the "
     "Sampler silent markers only in Sampler mode"),
    (change_temperament, set(),
     "the combo already shows the value; no other panel shows the tuning"),
    (change_tuning_a4, set(),
     "the spin box already shows the value; no other panel shows the tuning"),
    (rename_profile, {P}, "profile selector and active profile label"),
    (create_profile, ALL, "profile switch"),
    (create_empty_profile, ALL, "profile switch"),
    (load_profile, ALL, "profile switch"),
    (delete_profile, ALL, "profile list change (kept on _render_all)"),
    (import_configuration, ALL, "replaces the whole configuration"),
]


def _requested(window) -> set[Panel]:
    rendered = {
        Panel[name] for name in window.render_stats if name in Panel.__members__
    }
    return rendered | set(window._dirty._dirty)


@pytest.mark.parametrize(
    "action, expected, _why", CASES, ids=[case[0].__name__ for case in CASES]
)
def test_user_action_refreshes_only_expected_panels(
    env, monkeypatch, action, expected, _why
):
    window, organ, _midi, tmp_path = env
    errors: list[str] = []
    monkeypatch.setattr(window, "_show_error", errors.append)
    window._render_all()
    window.reset_render_stats()
    assert not window._dirty._dirty

    action(window, organ, monkeypatch, tmp_path)

    # The action itself must succeed (except the deliberately invalid one).
    assert errors == [] or action is invalid_crescendo_route, errors
    assert _requested(window) == expected


def _show(window, panel):
    for index in range(window.tab_widget.count()):
        if window.tab_widget.tabText(index) == PANEL_TAB_KEYS[panel]:
            window.tab_widget.setCurrentIndex(index)
            return
    raise AssertionError(panel)


def test_stage_change_does_not_touch_voice_toggles_or_render_registers(
    env, monkeypatch
):
    """Removing a stage moves the Crescendo to another stage. Neither voice
    rows nor the coupler grid show Crescendo contributions (the Console lamps
    do), so voice toggles are not touched and Registers is not re-rendered."""
    window, organ, _midi, _ = env
    voice = _voice(organ)
    coupler = organ.state.couplers[0]
    stages = organ.state.crescendo_stages
    while len(stages) < 2:
        organ.add_crescendo_stage()
    organ.set_crescendo_route(stages[-1].stage_id, "voice", voice.voice_id, True)
    organ.set_crescendo_route(stages[-1].stage_id, "coupler", coupler.key, True)
    organ.update_controller("Crescendo", organ.state.crescendo.object_id, active=True)
    organ.set_value("Crescendo", organ.state.crescendo.object_id, 127)
    assert voice.crescendo_enabled and coupler.crescendo_enabled
    _show(window, Panel.VOICES)
    window._render_all()
    assert not hasattr(window, "_crescendo_voice_toggles")
    assert not hasattr(window, "_crescendo_coupler_toggles")
    _show(window, Panel.CRESCENDO)
    window.reset_render_stats()
    monkeypatch.setattr(
        "organizer.ui.panels.crescendo_panel.confirm_delete", _accept
    )
    voice_syncs = []
    monkeypatch.setattr(window, "_sync_voice_toggles", voice_syncs.append)

    window._remove_crescendo_stage(stages[-1].stage_id)

    assert not voice.crescendo_enabled and not coupler.crescendo_enabled
    assert voice_syncs == []
    assert "VOICES" not in window.render_stats


def test_applied_crescendo_value_does_not_touch_voice_toggles(
    env, monkeypatch
):
    window, organ, _midi, _ = env
    coupler = organ.state.couplers[0]
    crescendo = organ.state.crescendo
    while len(organ.state.crescendo_stages) < 2:
        organ.add_crescendo_stage()
    stage = organ.state.crescendo_stages[-1]
    organ.set_crescendo_route(stage.stage_id, "coupler", coupler.key, True)
    organ.update_controller("Crescendo", crescendo.object_id, active=True)
    _show(window, Panel.VOICES)
    window._render_all()
    assert not hasattr(window, "_crescendo_coupler_toggles")
    voice_syncs = []
    monkeypatch.setattr(window, "_sync_voice_toggles", voice_syncs.append)
    organ.set_value("Crescendo", crescendo.object_id, 127)
    assert coupler.crescendo_enabled

    window._control_state_changed(
        midi_control_id("controller-value", "Crescendo", crescendo.object_id),
        127,
        True,
    )

    assert voice_syncs == []


def test_stage_add_and_remove_change_the_matrix_in_place(env, monkeypatch):
    window, organ, _midi, _ = env
    _show(window, Panel.CRESCENDO)
    window._render_all()
    matrix = window.crescendo_matrix
    first = organ.state.crescendo_stages[0].stage_id
    old_cell = matrix.cell(first, "voice", _voice(organ).voice_id)
    window.reset_render_stats()

    window._add_crescendo_stage()

    assert window.crescendo_matrix is matrix
    assert matrix.cell(first, "voice", _voice(organ).voice_id) is old_cell
    assert matrix.header_texts() == ["0", "1"]
    added = organ.state.crescendo_stages[-1].stage_id
    assert matrix.cell(added, "voice", _voice(organ).voice_id) is not None
    slider, label = window._controller_views[organ.state.crescendo.object_id]
    assert label.text() == window._controller_value_text(
        "Crescendo", organ.state.crescendo
    )

    monkeypatch.setattr(
        "organizer.ui.panels.crescendo_panel.confirm_delete", _accept
    )
    window._remove_crescendo_stage(first)

    assert matrix.header_texts() == ["0"]
    assert matrix.cell(first, "voice", _voice(organ).voice_id) is None
    assert window.render_stats == {}


def test_stage_add_falls_back_to_full_render_when_matrix_is_stale(env):
    window, organ, _midi, _ = env
    _show(window, Panel.VOICES)
    window._render_all()
    window._dirty.mark(Panel.CRESCENDO)  # a pending Crescendo render
    window.reset_render_stats()

    window._add_crescendo_stage()

    assert window._dirty.is_dirty(Panel.CRESCENDO)
    _show(window, Panel.CRESCENDO)
    assert window.render_stats.get("CRESCENDO") == 1
    assert window.crescendo_matrix.header_texts() == ["0", "1"]


def test_refreshed_hidden_panel_shows_new_data_when_tab_selected(env, monkeypatch):
    window, organ, _midi, _ = env
    monkeypatch.setattr(
        "organizer.ui.panels.keyboards_panel.ask_text", _text("Hauptwerk")
    )
    _show(window, Panel.KEYBOARDS)
    window._rename_keyboard(_keyboard(organ))
    assert Panel.VOICES in window._dirty._dirty

    _show(window, Panel.VOICES)

    titles = [
        window.voices_body.itemAt(index).widget().title()
        for index in range(window.voices_body.count())
        if hasattr(window.voices_body.itemAt(index).widget(), "title")
    ]
    assert "Hauptwerk" in titles
