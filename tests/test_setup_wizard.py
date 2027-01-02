"""The MIDI setup wizard: presses on fake ports make an instrument."""

import pytest

from organizer.models import KeyboardInput
from organizer.services import templates
from organizer.services.midi_service import MidiService
from organizer.services.organ_service import OrganService
from organizer.ui.dialogs.setup_wizard import SetupWizard
from tests.fakes import FakeRtMidi, qt_app, wait_until

HOST_PORTS = ["ORGANizer-Input", "ORGANizer-Output"]

SMALL = templates._template({"name": "Small", "keyboards": [
    {"name": "Pedal", "type": "Pedal", "voices": [["Subbass", "flute", "16"]]},
    {"name": "Great", "type": "Manual", "voices": [["Principal", "principal", "8"]]},
    {"name": "Swell", "type": "Manual", "swell": "Swell",
     "voices": [["Gedackt", "flute", "8"]]},
]})


class Rig:
    def __init__(self, tmp_path, ports=("Keys", "Pedals")):
        self.app = qt_app()
        self.organ = OrganService(tmp_path / "organizer.json")
        self.rtmidi = FakeRtMidi(list(ports) + HOST_PORTS, HOST_PORTS)
        self.midi = MidiService(self.organ, rtmidi_module=self.rtmidi)
        self.wizard = None
        self.scans_ended = 0
        self.midi.scan_state_changed.connect(self._scan_ended)

    def _scan_ended(self, active, _kind):
        self.scans_ended += not active

    def open(self):
        self.wizard = SetupWizard(self.midi, [SMALL])
        return self.wizard

    def listening(self, port):
        return [p for p in self.rtmidi.inputs_opened_on(port) if p.callback]

    def send(self, port, message):
        """One message into the scan that is waiting on ``port``; returns once
        that scan has been handled."""
        assert wait_until(lambda: self.midi.scanning and self.listening(port))
        waiting = self.listening(port)
        ended = self.scans_ended
        for instance in waiting:
            instance.fire(message)
        assert wait_until(lambda: self.scans_ended > ended)

    def key(self, port, channel, note):
        self.send(port, [0x8F + channel, note, 90])

    def close(self):
        if self.wizard is not None:
            self.wizard.reject()
        self.midi.shutdown()


@pytest.fixture
def rig(tmp_path):
    made = Rig(tmp_path)
    yield made
    made.close()


def test_two_manuals_on_one_port_and_a_skipped_pedal(rig):
    wizard = rig.open()
    wizard.next_button.click()  # Small is preselected
    assert "Great" in wizard.prompt.text() and "lowest" in wizard.prompt.text()
    rig.key("Keys", 1, 36)
    assert "highest" in wizard.prompt.text()
    rig.key("Keys", 1, 96)
    assert "Swell" in wizard.prompt.text()
    rig.key("Keys", 2, 96)  # the two ends in either order
    rig.key("Keys", 2, 36)
    assert "Pedal" in wizard.prompt.text()
    wizard.skip_button.click()
    assert "swell pedal" in wizard.prompt.text().lower()
    wizard.skip_button.click()
    assert wizard.create_button.isVisibleTo(wizard)

    template, keyboards, swells = wizard.choices()

    assert template.name == "Small"
    device = keyboards["Great"].device_id
    assert keyboards == {
        "Great": KeyboardInput(device, 1, 36, 96),
        "Swell": KeyboardInput(device, 2, 36, 96),
    }
    assert swells == {}


def test_swell_pedal_is_taken_from_a_control_change(rig):
    wizard = rig.open()
    wizard.next_button.click()
    for _ in range(3):
        wizard.skip_button.click()
    rig.send("Pedals", [0xB0, 7, 40])

    _template, keyboards, swells = wizard.choices()

    assert keyboards == {}
    assert swells["Swell"][1] == 7


def test_presses_from_another_input_or_over_a_taken_range_are_refused(rig):
    wizard = rig.open()
    wizard.next_button.click()
    rig.key("Keys", 1, 36)
    rig.key("Keys", 2, 96)  # another channel: not the same keyboard
    assert "same keyboard" in wizard.status.text()
    rig.key("Keys", 1, 36)  # the same key twice is one end only
    assert "highest" in wizard.prompt.text()
    rig.key("Keys", 1, 96)
    rig.key("Keys", 1, 48)  # the Great again, for the Swell
    rig.key("Keys", 1, 72)
    assert "already" in wizard.status.text()
    assert "Swell" in wizard.prompt.text() and "lowest" in wizard.prompt.text()
    assert "Swell" not in wizard.choices()[1]


def test_keys_pressed_in_the_wizard_sound_nothing_and_reach_no_host(rig):
    organ, midi, rtmidi = rig.organ, rig.midi, rig.rtmidi
    keyboard = organ.add_keyboard("Old", "Manual", "")
    heard = []
    midi.driver.add_virtual_note_listener(lambda *args: heard.append(args))
    midi.driver.start()
    wizard = rig.open()
    wizard.next_button.click()
    rig.key("Keys", 1, 36)
    device_id = wizard.first_press_device
    organ.assign_keyboard(keyboard.object_id, device_id, keyboard.channel)
    midi.ensure_assigned_devices()
    assert wait_until(lambda: midi.is_input_connected(device_id))
    host = rtmidi.outputs_opened_on("ORGANizer-Output")
    sent_before = sum(len(o.sent) for o in host)
    heard.clear()

    for port in rig.listening("Keys"):  # the scan's and the device's own
        port.fire([0x90, 96, 90])
    assert wait_until(lambda: "Swell" in wizard.prompt.text())
    wait_until(lambda: False, timeout=0.2)
    midi.poll_messages()

    assert heard == []
    assert sum(len(o.sent) for o in host) == sent_before
    wizard.reject()
    assert midi.driver.input_capture is False


def test_cancel_midway_stops_the_scan_and_leaves_the_instrument(rig):
    rig.organ.create_empty_profile("Mine")
    wizard = rig.open()
    wizard.next_button.click()
    rig.key("Keys", 1, 36)

    wizard.reject()

    assert wait_until(lambda: not rig.midi.scanning)
    assert rig.listening("Keys") == []
    assert rig.organ.active_profile_name == "Mine"
    assert [p["name"] for p in rig.organ.list_profiles()] == ["Mine"]


def test_wizard_waits_for_a_running_rescan(rig):
    rig.midi.rescan()
    wizard = rig.open()
    wizard.next_button.click()
    rig.key("Keys", 1, 36)
    assert "highest" in wizard.prompt.text()


# -- the window ------------------------------------------------------------

def _window(tmp_path, rig):
    from organizer.ui.main_window import MainWindow
    from organizer.ui.theming.settings import UiSettings

    window = MainWindow(
        rig.organ, rig.midi, ui_settings=UiSettings(tmp_path / "ui.json"))
    rig.app.processEvents()
    assert wait_until(lambda: rig.midi.driver.running and not rig.midi.scanning)
    return window


def test_window_creates_the_profile_from_the_wizard(tmp_path, monkeypatch, rig):
    window = _window(tmp_path, rig)
    monkeypatch.setattr(templates, "load_templates", lambda *a, **k: [SMALL])

    def play(wizard):
        rig.wizard = wizard
        wizard.next_button.click()
        rig.key("Keys", 1, 36)
        rig.key("Keys", 1, 96)
        rig.key("Keys", 2, 36)
        rig.key("Keys", 2, 96)
        rig.key("Pedals", 1, 36)
        rig.key("Pedals", 1, 67)
        rig.send("Pedals", [0xB0, 11, 80])
        wizard.create_button.click()
        return wizard.result()

    monkeypatch.setattr(SetupWizard, "exec", play)
    try:
        actions = {a.text(): a for menu in window.menuBar().actions()
                   for a in menu.menu().actions()}
        actions["Setup wizard..."].trigger()

        state = rig.organ.state
        assert rig.organ.active_profile_name == "Small"
        by_name = {k.name: k for k in state.keyboards}
        assert by_name["Pedal"].inputs[0].high == 67
        assert by_name["Great"].inputs[0].channel == 1
        assert by_name["Great"].device_id == by_name["Swell"].device_id
        assert by_name["Pedal"].device_id != by_name["Great"].device_id
        swell = state.swells[0]
        assert (swell.device_id, swell.cc) == (by_name["Pedal"].device_id, 11)
        assert by_name["Great"].device_id in rig.organ.device_infos
        # The keys play the new instrument at once.
        assert wait_until(lambda: not rig.midi.scanning)
        assert rig.midi.driver.input_capture is False
        heard = []
        rig.midi.driver.add_virtual_note_listener(lambda *args: heard.append(args))
        assert wait_until(lambda: rig.listening("Keys"))
        rig.rtmidi.fire_port("Keys", [0x90, 60, 90])
        assert wait_until(lambda: heard)
        assert heard[0][0] == by_name["Great"].channel
    finally:
        window.close()


def test_wizard_is_offered_once_when_there_is_no_profile(tmp_path, monkeypatch, rig):
    from organizer.ui.panels import profiles_panel

    window = _window(tmp_path, rig)
    asked, run = [], []
    monkeypatch.setattr(profiles_panel, "confirm",
                        lambda *a, **k: asked.append(a) or True)
    monkeypatch.setattr(window, "_run_setup_wizard", lambda: run.append(True))
    try:
        window.offer_setup_wizard()
        window.offer_setup_wizard()
        assert len(asked) == 1 and run == [True]
        assert window._ui_settings.wizard_offered is True
    finally:
        window.close()


def test_wizard_is_not_offered_with_a_profile(tmp_path, monkeypatch, rig):
    from organizer.ui.panels import profiles_panel

    rig.organ.create_empty_profile("Mine")
    window = _window(tmp_path, rig)
    asked = []
    monkeypatch.setattr(profiles_panel, "confirm",
                        lambda *a, **k: asked.append(a) or True)
    try:
        window.offer_setup_wizard()
        assert asked == []
    finally:
        window.close()


@pytest.mark.parametrize("name", ["Positiv organ", "1+P | Chapel"])
def test_steps_follow_the_keyboards_of_the_instrument(rig, name):
    template = {t.name: t for t in templates.load_templates()}[name]
    rig.wizard = wizard = SetupWizard(rig.midi, [template])
    wizard.next_button.click()
    for _ in template.keyboards:
        wizard.skip_button.click()
    assert wizard.create_button.isVisibleTo(wizard)
    assert ("Pedal" in wizard.prompt.text()) == (len(template.keyboards) > 1)
