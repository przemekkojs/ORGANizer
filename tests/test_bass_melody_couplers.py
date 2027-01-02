"""Bass and melody couplers: the lowest / highest held key only."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

from midi import MidiDevice  # noqa: E402
from midi.communication_driver import MidiCommunicationDriver  # noqa: E402
from organizer.models import OrganState, midi_control_id  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402


@pytest.fixture
def organ(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    service.add_keyboard("I", "Manual", "one")
    service.add_keyboard("II", "Manual", "two")
    service.add_keyboard("P", "Pedal", "pedal")
    return service


def edge(organ, mode):
    return [c for c in organ.state.couplers if c.mode == mode]


def find(organ, sounding, played, mode):
    ids = {k.name: k.object_id for k in organ.state.keyboards}
    return next(
        c for c in organ.state.couplers
        if (c.source_id, c.destination_id, c.mode) == (ids[sounding], ids[played], mode)
    )


def test_every_ordered_pair_has_bass_and_melody(organ):
    names = {k.object_id: k.name for k in organ.state.keyboards}
    for mode in ("bass", "melody"):
        pairs = {(names[c.source_id], names[c.destination_id]) for c in edge(organ, mode)}
        assert pairs == {
            ("I", "I"), ("II", "II"), ("P", "P"),
            ("II", "I"), ("I", "II"), ("I", "P"), ("II", "P"), ("P", "I"), ("P", "II")}
    assert not any(c.enabled for c in organ.state.couplers if c.mode != "all")


def test_protocol_notes_are_unique(tmp_path):
    organ = OrganService(tmp_path / "organizer.json")
    for number in range(6):
        organ.add_keyboard(f"K{number}", "Manual", f"d{number}")
    addresses = [(c.midi_channel, c.midi_note) for c in organ.state.couplers]
    assert len(addresses) == len(set(addresses))
    assert {c.midi_channel for c in organ.state.couplers} == {12, 13}
    assert all(0 <= note <= 127 for _, note in addresses)


def test_state_survives_save_and_load(tmp_path, organ):
    bass = find(organ, "II", "I", "bass")
    organ.set_coupler(*bass.route, True, "bass")
    organ.save_combination(4)
    general = organ.create_general("G")
    organ.set_general_coupler_state(general.general_id, bass.key, True)
    stage = organ.add_crescendo_stage()
    organ.set_crescendo_route(stage.stage_id, "coupler", bass.key, True)

    restored = OrganState.from_dict(organ.state.to_dict())

    assert next(c for c in restored.couplers if c.key == bass.key).enabled
    assert restored.combination_presets[4].coupler_states[bass.key] is True
    assert restored.generals[0].coupler_states[bass.key] is True
    assert restored.crescendo_stages[0].coupler_actions[bass.key] is True
    organ.flush()
    again = OrganService(tmp_path / "organizer.json")
    assert again.combination_states(4).coupler_states[bass.key] is True


def test_midi_assignment_control_toggles_the_coupler(organ):
    melody = find(organ, "I", "II", "melody")
    control_id = midi_control_id("coupler", *melody.key)
    assert organ.has_midi_control(control_id)
    organ.set_midi_control_state(control_id, True)
    assert find(organ, "I", "II", "melody").enabled
    assert not find(organ, "I", "II", "bass").enabled


# -- playing -----------------------------------------------------------------


@pytest.fixture
def driver(tmp_path):
    rtmidi = FakeRtMidi(["keys"], ["keys"])
    driver = MidiCommunicationDriver(None, rtmidi_module=rtmidi)
    driver.register_device(MidiDevice("keys", "keys", rtmidi_module=rtmidi), channel=1)
    return driver


def play(driver, note, on=True):
    device = "keys"
    driver.process_device_message(device, [0x90 if on else 0x80, note, 100 if on else 0])


def sounding(events):
    held = set()
    for channel, note, on in events:
        (held.add if on else held.discard)((channel, note))
    return held


def test_bass_follows_the_lowest_key(driver):
    events = []
    driver.add_virtual_note_listener(lambda c, n, on: events.append((c, n, on)))
    driver.set_keyboard_couplers([(1, 1, 0), (2, 1, 0, "bass"), (3, 1, 0, "melody")])
    for note in (64, 60, 67):
        play(driver, note)
    assert sounding(events) == {(1, 60), (1, 64), (1, 67), (2, 60), (3, 67)}
    events_before = len(events)
    play(driver, 60, on=False)
    assert sounding(events) == {(1, 64), (1, 67), (2, 64), (3, 67)}
    assert events[events_before:].count((2, 64, True)) == 1
    play(driver, 64, on=False)
    play(driver, 67, on=False)
    assert sounding(events) == set()


def test_engaging_and_releasing_while_held(driver):
    events = []
    driver.add_virtual_note_listener(lambda c, n, on: events.append((c, n, on)))
    driver.set_keyboard_couplers([(1, 1, 0)])
    play(driver, 60)
    play(driver, 64)
    driver.set_keyboard_couplers([(1, 1, 0), (2, 1, 0, "bass")])
    assert sounding(events) == {(1, 60), (1, 64), (2, 60)}
    driver.set_keyboard_couplers([(1, 1, 0)])
    assert sounding(events) == {(1, 60), (1, 64)}


# -- "I B" / "I M": a keyboard's own bass / melody ----------------------------


def listen(driver, routes):
    events = []
    driver.add_virtual_note_listener(lambda c, n, on: events.append((c, n, on)))
    driver.set_keyboard_couplers(routes)
    return events


def test_own_melody_narrows_the_keyboard(driver):
    events = listen(driver, [(1, 1, 0), (1, 1, 0, "melody")])
    for note in (60, 64, 67):
        play(driver, note)
    assert sounding(events) == {(1, 67)}
    play(driver, 67, on=False)
    assert sounding(events) == {(1, 64)}
    play(driver, 64, on=False)
    play(driver, 60, on=False)
    assert sounding(events) == set()


def test_own_melody_leaves_other_couplers(driver):
    events = listen(driver, [(1, 1, 0), (2, 1, 0), (1, 1, 0, "melody")])
    for note in (60, 64, 67):
        play(driver, note)
    assert sounding(events) == {(1, 67), (2, 60), (2, 64), (2, 67)}
    assert driver._note_holds.count((1, 60)) == 0


def test_own_bass_and_melody_play_the_outer_keys(driver):
    events = listen(driver, [(1, 1, 0), (1, 1, 0, "bass"), (1, 1, 0, "melody")])
    for note in (64, 60, 67):
        play(driver, note)
    assert sounding(events) == {(1, 60), (1, 67)}


def test_own_melody_toggled_while_keys_are_held(driver):
    events = listen(driver, [(1, 1, 0)])
    for note in (60, 64, 67):
        play(driver, note)
    before = len(events)
    driver.set_keyboard_couplers([(1, 1, 0), (1, 1, 0, "melody")])
    assert sorted(events[before:]) == [(1, 60, False), (1, 64, False)]
    before = len(events)
    driver.set_keyboard_couplers([(1, 1, 0)])
    assert sorted(events[before:]) == [(1, 60, True), (1, 64, True)]
    driver.set_keyboard_couplers([(1, 1, 0), (1, 1, 0, "melody")])
    for note in (60, 64, 67):
        play(driver, note, on=False)
    assert sounding(events) == set()


def test_own_melody_does_not_narrow_the_direct_notes(driver):
    events = []
    driver.add_direct_note_listener(lambda c, n, on: events.append((c, n, on)))
    driver.set_keyboard_couplers([(1, 1, 0), (1, 1, 0, "melody")])
    play(driver, 60)
    play(driver, 67)
    assert sounding(events) == {(1, 60), (1, 67)}


def test_own_couplers_label_switch_and_general(organ):
    from organizer.ui.labels import coupler_label

    keyboard = next(k for k in organ.state.keyboards if k.name == "I")
    assert coupler_label(keyboard, keyboard, 0, "melody") == "I M"
    assert coupler_label(keyboard, keyboard, 0, "bass") == "I B"
    own = find(organ, "I", "I", "melody")
    assert own.switch_kind is None
    organ.set_coupler(*own.route, True, "melody")
    general = organ.create_general("G")
    organ.set_general_coupler_state(general.general_id, own.key, True)
    restored = OrganState.from_dict(organ.state.to_dict())
    assert restored.generals[0].coupler_states[own.key] is True


# -- UI ----------------------------------------------------------------------


def test_labels_and_order(organ):
    from organizer.ui.coupler_order import ordered_coupler_groups
    from organizer.ui.labels import coupler_label

    by_id = {k.object_id: k for k in organ.state.keyboards}
    group = ordered_coupler_groups(organ.state.couplers, list(by_id))[0]  # played: I
    labels = [
        coupler_label(by_id[c.source_id], by_id[c.destination_id], c.octave_shift, c.mode)
        for c in group
    ]
    assert labels[-4:] == ["II/I M", "II/I B", "P/I M", "P/I B"]


def test_registers_and_console_show_them_in_their_own_colours(tmp_path):
    from PySide6.QtWidgets import QCheckBox

    from organizer.ui.widgets.console_toggle import ON_ROLES, ConsoleToggle
    from tests.test_console_tab import close, make_window

    def populate(organ):
        organ.add_keyboard("I", "Manual", "one")
        organ.add_keyboard("II", "Manual", "two")

    window, organ, midi = make_window(tmp_path, populate)
    try:
        window._render_all()
        boxes = {b.text(): b for b in window.coupler_body.parentWidget().findChildren(QCheckBox)}
        assert boxes["II/I B"].property("couplerMode") == "bass"
        assert boxes["II/I M"].property("couplerMode") == "melody"
        assert boxes["I M"].property("couplerMode") == "melody"
        window.tab_widget.setCurrentWidget(window.console_page)
        window._console_build()
        bass = next(c for c in organ.state.couplers if c.mode == "bass")
        toggle = window._console_coupler_toggles[bass.key][0]
        assert toggle.property("variant") == "coupler-bass"
        assert isinstance(toggle, ConsoleToggle)
        assert ON_ROLES["coupler-bass"] != ON_ROLES["coupler-melody"]
    finally:
        close(window, midi)


def test_themes_give_distinct_colours():
    from organizer.ui.theming.theme import load_theme
    from tests.test_theming import THEMES

    roles = ["toggle_on_coupler_bass", "toggle_on_coupler_melody", "toggle_on_coupler",
             "toggle_on_coupler_super", "toggle_on_coupler_sub", "toggle_on_principal",
             "toggle_on_flute", "toggle_on_reed", "toggle_on_mixture", "toggle_on_string"]
    for name in ("graphite", "light", "midnight"):
        colors = load_theme(THEMES, name).colors
        assert len({colors[role].lower() for role in roles}) == len(roles)


def test_an_older_profile_gets_them_on_load(organ):
    bass = find(organ, "II", "I", "bass")
    organ.create_general("G")
    organ.add_crescendo_stage()
    data = organ.state.to_dict()
    data["couplers"] = [c for c in data["couplers"] if "mode" not in c]
    for record in (*data["generals"], *data["crescendo_stages"]):
        for field in ("coupler_states", "coupler_actions"):
            if field in record:
                record[field] = [c for c in record[field] if "mode" not in c]

    restored = OrganState.from_dict(data)

    assert sum(c.mode != "all" for c in restored.couplers) == 18
    assert restored.generals[0].coupler_states[bass.key] is False
