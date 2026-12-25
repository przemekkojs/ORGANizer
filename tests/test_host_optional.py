"""The built-in sound engine works without the Hauptwerk host port.

With no ORGANizer loopMIDI ports ``driver.start()`` records
``virtual_midi_error``. When the app plays the sound itself
(``MidiService.set_local_sound``), the host is skipped: changes it would
confirm apply model-only, and nothing is sent to its missing ports. With the
host up, or with the engine off, behaviour is exactly as before.
"""

import pytest

from midi.device import MidiDeviceInfo
from midi.messages import ControlKey
from organizer.models import MidiControlAssignment, midi_control_id
from organizer.services.midi_components.engine_adapter import voice_key
from organizer.services.midi_service import MidiService
from organizer.services.organ_service import OrganService
from tests.fakes import FakeRtMidi, qt_app, wait_until


def _service(tmp_path, ports=("Keys",)):
    qt_app()
    organ = OrganService(tmp_path / "organizer.json")
    keyboard = organ.add_keyboard("Great", "Manual", "great")
    voices = [
        organ.add_voice(keyboard.object_id, "Principal"),
        organ.add_voice(keyboard.object_id, "Octave"),
    ]
    rtmidi = FakeRtMidi(list(ports))
    service = MidiService(organ, rtmidi_module=rtmidi)
    errors: list[str] = []
    service.error_occurred.connect(errors.append)
    return organ, voices, rtmidi, service, errors


def _host_confirms(organ, voice) -> None:
    organ.set_midi_assignment(
        midi_control_id("voice", voice.voice_id),
        MidiControlAssignment(14, voice.voice_id, None, host_confirms=True),
    )


def _record_unconfirmed(service) -> list:
    sent: list = []
    service.driver.send_unconfirmed = lambda key, value, confirmers: sent.append(
        (key, value, set(confirmers))
    )
    return sent


def _settle() -> None:
    wait_until(lambda: False, timeout=0.2)


def test_host_confirmed_voice_applies_model_only_when_host_down_and_engine_on(
    tmp_path,
):
    organ, (voice, _), _rtmidi, service, errors = _service(tmp_path)
    _host_confirms(organ, voice)
    service.set_local_sound(lambda: True)
    try:
        service.driver.start()
        assert service.driver.virtual_midi_error
        organ.set_voice_enabled(voice.voice_id, True)
        assert wait_until(lambda: organ.state.voices[voice.voice_id].enabled)
        _settle()
        assert errors == []
    finally:
        service.shutdown()


def test_host_down_and_engine_off_keeps_todays_error(tmp_path):
    organ, (voice, _), _rtmidi, service, errors = _service(tmp_path)
    _host_confirms(organ, voice)
    try:
        service.driver.start()
        organ.set_voice_enabled(voice.voice_id, True)
        assert wait_until(lambda: errors)
        _settle()
        assert organ.state.voices[voice.voice_id].enabled is False
        assert len(errors) == 1
        assert errors[0].startswith("Cannot change ")
    finally:
        service.shutdown()


def test_general_and_crescendo_apply_without_host_when_engine_on(tmp_path):
    organ, (first, second), _rtmidi, service, errors = _service(tmp_path)
    for voice in (first, second):
        _host_confirms(organ, voice)
    general = organ.create_general("Full")
    for voice in (first, second):
        organ.set_general_voice_state(general.general_id, voice.voice_id, True)
    crescendo = organ.add_controller("Crescendo", "Crescendo", "control", 11)
    stages = [organ.add_crescendo_stage() for _ in range(2)]
    organ.set_crescendo_route(stages[1].stage_id, "voice", first.voice_id, True)
    service.set_local_sound(lambda: True)
    try:
        service.driver.start()
        organ.trigger_general(general.general_id)
        assert wait_until(
            lambda: all(
                organ.state.voices[voice.voice_id].is_enabled
                for voice in (first, second)
            )
        )
        organ.trigger_general(general.general_id)  # off again
        assert wait_until(
            lambda: not organ.state.voices[second.voice_id].is_enabled
        )
        organ.set_value(
            "Crescendo", crescendo.object_id, organ.crescendo_cc_for_stage(1)
        )
        assert wait_until(lambda: organ.state.voices[first.voice_id].is_enabled)
        _settle()
        assert errors == []
    finally:
        service.shutdown()


def test_startup_state_and_cancelers_send_nothing_to_a_missing_host(tmp_path):
    organ, (voice, _), _rtmidi, service, errors = _service(tmp_path)
    general = organ.create_general("Full")
    general_id = midi_control_id("general", general.general_id)
    organ.set_midi_assignment(
        general_id, MidiControlAssignment(2, 60, ["panel"], host_confirms=True)
    )
    service._infos["panel"] = MidiDeviceInfo(
        "panel", "Panel", "Panel In", "Panel Out", None, None
    )
    service.set_local_sound(lambda: True)
    try:
        service.driver.start()
        adapter = service.engine_adapter
        adapter.refresh()
        sent = _record_unconfirmed(service)
        voice_id = midi_control_id("voice", voice.voice_id)
        coupler_id = midi_control_id("coupler", *organ.state.couplers[0].key)

        assert adapter._host_skipped() is True
        assert adapter.send_host(voice_id, 0) is False
        assert adapter.send_state(voice_id, 1) is False
        assert adapter.send_state(coupler_id, 1) is False
        assert sent == []
        assert adapter.send_state(general_id, 1) is True
        assert adapter.notify_off(general_id) is True
        key = ControlKey("note", 2, 60)
        assert sent == [(key, 1, {"panel"}), (key, 0, {"panel"})]
        service._send_startup_couplers()
        _settle()
        assert errors == []
    finally:
        service.shutdown()


def test_panic_skips_the_host_when_it_is_down_and_engine_on(tmp_path):
    organ, (voice, _), _rtmidi, service, errors = _service(tmp_path)
    organ.state.voices[voice.voice_id].enabled = True
    service.set_local_sound(lambda: True)
    try:
        service.driver.start()
        service.panic_registers()
        service.panic_keyboards()
        _settle()
        assert errors == []
        assert organ.state.voices[voice.voice_id].enabled is False
    finally:
        service.shutdown()


def test_driver_panic_without_host_sends_nothing_to_the_host(tmp_path):
    from midi import MidiCommunicationDriver

    rtmidi = FakeRtMidi(["ORGANizer-Input", "ORGANizer-Output"])
    driver = MidiCommunicationDriver(
        config_path=tmp_path / "midi.json", rtmidi_module=rtmidi
    )
    driver.set_control_confirmers(lambda key: {"host"})
    try:
        driver.start()
        output = driver._virtual_output
        driver.panic(
            controls=[(voice_key(3), 0)], raw=[[0xBD, 123, 0]], include_host=False
        )
        wait_until(lambda: output.sent, timeout=0.2)
        assert output.sent == []
        driver.panic(controls=[(voice_key(3), 0)], raw=[[0xBD, 123, 0]])
        assert wait_until(lambda: len(output.sent) == 2)
    finally:
        driver.stop()


def test_release_voice_skips_a_missing_host(tmp_path):
    organ, (voice, _), _rtmidi, service, errors = _service(tmp_path)
    service.set_local_sound(lambda: True)
    try:
        service.driver.start()
        sent = _record_unconfirmed(service)
        service.release_voice(voice.voice_id)
        assert sent == []
        _settle()
        assert errors == []
    finally:
        service.shutdown()


def test_release_voice_still_tells_the_host_when_engine_off(tmp_path):
    organ, (voice, _), _rtmidi, service, errors = _service(tmp_path)
    try:
        service.driver.start()
        sent = _record_unconfirmed(service)
        service.release_voice(voice.voice_id)
        assert sent == [(voice_key(voice.voice_id), 0, {"host"})]
    finally:
        service.shutdown()


def test_host_up_behaviour_is_unchanged_with_engine_on(tmp_path):
    organ, (voice, _), rtmidi, service, errors = _service(
        tmp_path, ports=("ORGANizer-Input", "ORGANizer-Output")
    )
    _host_confirms(organ, voice)
    service.set_local_sound(lambda: True)
    try:
        service.driver.start()
        assert not service.driver.virtual_midi_error
        assert service.engine_adapter._host_skipped() is False
        output = service.driver._virtual_output
        organ.set_voice_enabled(voice.voice_id, True)
        assert wait_until(lambda: output.sent)
        _settle()
        assert organ.state.voices[voice.voice_id].enabled is False  # pending
        rtmidi.fire_port("ORGANizer-Input", output.sent[0])  # host mirror
        assert wait_until(lambda: organ.state.voices[voice.voice_id].enabled)
        assert errors == []
    finally:
        service.shutdown()


class _StatusBar:
    def __init__(self) -> None:
        self.messages: list[tuple[str, int]] = []

    def showMessage(self, text: str, timeout: int) -> None:  # noqa: N802
        self.messages.append((text, timeout))


class _ProfilesWindow:
    def __init__(self, plays_locally: bool) -> None:
        from types import SimpleNamespace

        self.sound_service = SimpleNamespace(plays_locally=lambda: plays_locally)
        self.midi_service = SimpleNamespace(
            missing_host_ports=lambda: ("ORGANizer-Input",)
        )
        self.bar = _StatusBar()

    def statusBar(self) -> _StatusBar:  # noqa: N802
        return self.bar


def test_missing_host_ports_only_show_a_status_when_engine_plays(monkeypatch):
    from organizer.ui.panels import profiles_panel

    warnings = []
    monkeypatch.setattr(
        profiles_panel, "show_warning", lambda *args: warnings.append(args)
    )
    window = _ProfilesWindow(plays_locally=True)
    profiles_panel.ProfilesPanel._show_virtual_midi_unavailable(window, "boom")
    assert warnings == []
    assert window.bar.messages == [
        (
            "Hauptwerk ports not found; the built-in sound engine plays on "
            "its own. boom",
            10000,
        )
    ]

    window = _ProfilesWindow(plays_locally=False)
    profiles_panel.ProfilesPanel._show_virtual_midi_unavailable(window, "boom")
    assert len(warnings) == 1 and window.bar.messages == []


@pytest.mark.parametrize(
    ("ports", "missing"),
    [
        (("Keys",), ("ORGANizer-Input", "ORGANizer-Output")),
        (("ORGANizer-Output",), ("ORGANizer-Input",)),
        (("ORGANizer-Input",), ("ORGANizer-Output",)),
    ],
)
def test_missing_port_warning_names_the_missing_ports(
    tmp_path, monkeypatch, ports, missing
):
    from organizer.ui.panels import profiles_panel

    warnings = []
    monkeypatch.setattr(
        profiles_panel, "show_warning", lambda *args: warnings.append(args)
    )
    _organ, _voices, _rtmidi, service, _errors = _service(tmp_path, ports=ports)
    window = _ProfilesWindow(plays_locally=False)
    window.midi_service = service
    try:
        service.driver.start()
        profiles_panel.ProfilesPanel._show_virtual_midi_unavailable(window, "boom")
    finally:
        service.shutdown()

    (_parent, title, text) = warnings[0]
    named = " and ".join(f"'{name}'" for name in missing)
    noun = "port" if len(missing) == 1 else "ports"
    assert title == f"loopMIDI {noun} unavailable"
    assert text == (
        f"The loopMIDI {noun} {named} {'is' if len(missing) == 1 else 'are'} "
        "missing or unavailable.\n\n"
        f"Create the {noun} {named} in loopMIDI and restart ORGANizer to "
        "enable communication with Hauptwerk.\n\n"
        "Details: boom"
    )


def test_registers_available_follows_host_or_local_sound(tmp_path):
    _organ, _voices, _rtmidi, service, _errors = _service(tmp_path)
    try:
        service.driver.start()
        assert service.host_available() is False
        assert service.registers_available() is False
        service.set_local_sound(lambda: True)
        assert service.registers_available() is True
    finally:
        service.shutdown()


# -- the external organ program switched off (Preferences) -------------------

HOST_PORTS = ("ORGANizer-Input", "ORGANizer-Output")


def _host_ports_opened(rtmidi) -> list:
    return [
        name for name in HOST_PORTS
        if rtmidi.inputs_opened_on(name) or rtmidi.outputs_opened_on(name)
    ]


def test_host_disabled_opens_no_ports_and_applies_model_only(tmp_path):
    organ, (voice, _), rtmidi, service, errors = _service(tmp_path, ports=HOST_PORTS)
    _host_confirms(organ, voice)
    service.set_host_enabled(False)
    try:
        service.driver.start()
        assert _host_ports_opened(rtmidi) == []
        assert service.driver.virtual_midi_error is None
        assert service.host_available() is False
        organ.set_voice_enabled(voice.voice_id, True)
        assert wait_until(lambda: organ.state.voices[voice.voice_id].enabled)
        _settle()
        assert errors == []
    finally:
        service.shutdown()


def test_host_disabled_rescan_warns_about_nothing(tmp_path):
    _organ, _voices, _rtmidi, service, errors = _service(tmp_path)
    warnings: list[str] = []
    service.virtual_midi_unavailable.connect(warnings.append)
    finished: list[bool] = []
    service.scan_state_changed.connect(
        lambda active, _kind: finished.append(True) if not active else None
    )
    service.set_host_enabled(False)
    try:
        service.start()
        assert wait_until(lambda: finished)
        assert warnings == [] and errors == []
    finally:
        service.shutdown()


def test_host_switches_off_and_on_while_running(tmp_path):
    organ, _voices, rtmidi, service, errors = _service(tmp_path, ports=HOST_PORTS)
    try:
        service.driver.start()
        assert _host_ports_opened(rtmidi) == list(HOST_PORTS)
        service.set_host_enabled(False)
        assert _host_ports_opened(rtmidi) == []
        service.set_host_enabled(True)
        assert _host_ports_opened(rtmidi) == list(HOST_PORTS)
        assert service.host_available() is True
        # Hauptwerk is told the coupler state again.
        assert wait_until(lambda: any(o.sent for o in rtmidi.outputs_opened_on("ORGANizer-Output")))
        assert errors == []
    finally:
        service.shutdown()


def test_host_switched_on_with_missing_ports_warns(tmp_path):
    _organ, _voices, _rtmidi, service, _errors = _service(tmp_path)
    warnings: list[str] = []
    service.virtual_midi_unavailable.connect(warnings.append)
    service.set_host_enabled(False)
    try:
        service.driver.start()
        service.set_host_enabled(True)
        assert len(warnings) == 1
    finally:
        service.shutdown()


# -- the default, decided once at the first start -----------------------------

@pytest.mark.parametrize(
    ("existing", "ports", "expected"),
    [
        (None, [], False),
        (None, ["Keys"], False),
        ("organizer.json", [], True),
        ("profiles/abc.json", [], True),
        (None, ["ORGANizer-Input 1"], True),
        (None, ["ORGANizer-Output"], True),
    ],
)
def test_default_host_setting_is_decided_and_saved(tmp_path, existing, ports, expected):
    from organizer.services.host_default import resolve_external_host
    from organizer.ui.theming.settings import UiSettings

    if existing is not None:
        path = tmp_path / existing
        path.parent.mkdir(exist_ok=True)
        path.write_text("{}", encoding="utf-8")
    settings = UiSettings(tmp_path / "ui-settings.json")
    assert settings.use_external_host is None

    assert resolve_external_host(settings, tmp_path, lambda: ports) is expected
    assert UiSettings(settings.path).use_external_host is expected
    # Decided once: a port or profile appearing later changes nothing.
    assert resolve_external_host(
        settings, tmp_path, lambda: list(HOST_PORTS) if not expected else []
    ) is expected


def test_default_host_setting_without_midi_backend_is_off(tmp_path):
    from organizer.services.host_default import resolve_external_host
    from organizer.ui.theming.settings import UiSettings

    def broken():
        raise RuntimeError("no MIDI")

    settings = UiSettings(tmp_path / "ui-settings.json")
    assert resolve_external_host(settings, tmp_path, broken) is False


# -- Preferences and the window ------------------------------------------------

def _window(tmp_path, use_external_host):
    from organizer.ui.main_window import MainWindow
    from organizer.ui.theming.settings import UiSettings

    app = qt_app()
    organ = OrganService(tmp_path / "organizer.json")
    rtmidi = FakeRtMidi(list(HOST_PORTS))
    midi = MidiService(organ, rtmidi_module=rtmidi)
    settings = UiSettings(tmp_path / "ui-settings.json")
    settings.use_external_host = use_external_host
    window = MainWindow(organ, midi, ui_settings=settings)
    app.processEvents()
    return window, midi, rtmidi, settings


def _close_window(window, midi) -> None:
    window.close()
    midi.shutdown()
    window.deleteLater()


@pytest.mark.parametrize(("stored", "opened"), [(False, []), (None, list(HOST_PORTS))])
def test_window_applies_the_stored_host_setting(tmp_path, stored, opened):
    window, midi, rtmidi, _settings = _window(tmp_path, stored)
    try:
        assert wait_until(lambda: midi.driver.running and not window._pending_scan_target)
        _settle()
        assert _host_ports_opened(rtmidi) == opened
    finally:
        _close_window(window, midi)


def test_preferences_checkbox_switches_the_host(tmp_path, monkeypatch):
    from organizer.ui.dialogs.preferences_dialog import PreferencesDialog

    window, midi, rtmidi, settings = _window(tmp_path, None)
    try:
        assert wait_until(lambda: midi.driver.running)

        def untick(dialog):
            assert dialog.external_host_check.objectName() == "preferences-external-host"
            assert dialog.external_host_check.isChecked()
            dialog.external_host_check.setChecked(False)
            dialog.accept()
            return 1

        monkeypatch.setattr(PreferencesDialog, "exec", untick)
        window._open_preferences()
        assert settings.use_external_host is False
        assert _host_ports_opened(rtmidi) == []
    finally:
        _close_window(window, midi)
