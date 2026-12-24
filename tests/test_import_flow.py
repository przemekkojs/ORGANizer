"""Create from samples / Import library, with every dialog and the worker stubbed."""
import pytest
from PySide6.QtWidgets import QApplication, QDialog, QLabel

from midi.device import MidiDeviceInfo
from organizer.models import UNASSIGNED_DEVICE
from organizer.services.midi_service import MidiService
from organizer.services.organ_service import OrganService
from organizer.ui.main_window import MainWindow
from organizer.ui.panels import import_flow
from organizer.ui.theming.settings import UiSettings
from tests.fakes import FakeRtMidi
from tests.qt_support import dispose_window
from tests.test_import_rules import row, summary
from tests.test_instrument_builder import kb, report
from voicelib.importer import ImportChoices


@pytest.fixture
def main_window(tmp_path):
    QApplication.instance() or QApplication([])
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(organ, rtmidi_module=FakeRtMidi(["Keys"]))
    window = MainWindow(organ, midi, ui_settings=UiSettings(tmp_path / "ui.json"))
    yield window
    dispose_window(window, midi)


class Script:
    """What the stubbed dialogs do; ``stop_at`` ends the flow at one step."""

    def __init__(self, stop_at=None, fail_at=None):
        self.stop_at = stop_at
        self.fail_at = fail_at
        self.events = []
        self.session = None
        self.errors = []
        self.sample_summary = summary(
            [row(1, "Montre", keyboard_id=2), row(2, "Bourdon", keyboard_id=2),
             row(3, "Pedalbass", keyboard_id=1)],
            keyboards=(kb(2, "Great"), kb(1, "Pedal", count=30)), organ="Mini",
            perspective="front")


def install(monkeypatch, window, script):
    class Session:
        def __init__(self, parent=None):
            script.session = self
            self.shut = 0

        def shutdown(self):
            self.shut += 1

        def deleteLater(self):
            pass

        def build_preview(self, *a):
            script.events.append("build_preview")

        def run_import(self, *a):
            script.events.append("run_import")

    class Source:
        def __init__(self, *a, **k):
            pass

        def exec(self):
            script.events.append("source")
            return (QDialog.DialogCode.Rejected if script.stop_at == "source"
                    else QDialog.DialogCode.Accepted)

        def result_spec(self):
            return ("spec", "def.xml")

        def deleteLater(self):
            pass

    class Progress:
        def __init__(self, session, parent=None, title=""):
            self.title = title
            self.outcome = None

        def exec(self):
            reading = self.title == "Reading the set"
            step = "read" if reading else "import"
            script.events.append(step)
            if script.stop_at == step:
                self.outcome = ("cancelled", None)
            elif script.fail_at == step:
                self.outcome = ("failed", ("space", "no room"))
            elif reading:
                self.outcome = ("done", script.sample_summary)
            else:
                self.outcome = ("done", report(script.sample_summary.voices))

        def deleteLater(self):
            pass

    class Preview:
        summary = None

        def __init__(self, session, summary_, purpose, root, bits, parent=None, **k):
            script.events.append(f"preview:{purpose}")
            self.summary = summary_

        def exec(self):
            return (QDialog.DialogCode.Rejected if script.stop_at == "preview"
                    else QDialog.DialogCode.Accepted)

        def result_choices(self):
            return ImportChoices(frozenset({1, 2, 3})), frozenset()

        def deleteLater(self):
            pass

    class Report:
        def __init__(self, report_, parent=None, notes=()):
            script.events.append("report")

        def exec(self):
            return 1

    class Assign:
        def __init__(self, organ, midi, assign, parent=None):
            script.events.append("assign")

        def exec(self):
            return 1

    monkeypatch.setattr(import_flow, "ImportSession", Session)
    monkeypatch.setattr(import_flow, "ImportSourceDialog", Source)
    monkeypatch.setattr(import_flow, "ImportProgressDialog", Progress)
    monkeypatch.setattr(import_flow, "ImportPreviewDialog", Preview)
    monkeypatch.setattr(import_flow, "ImportReportDialog", Report)
    monkeypatch.setattr(import_flow, "AssignDevicesDialog", Assign)
    monkeypatch.setattr(import_flow, "ask_text", lambda *a, **k: ("My organ", True))
    monkeypatch.setattr(import_flow, "confirm", lambda *a, **k: True)
    monkeypatch.setattr(import_flow, "show_error",
                        lambda parent, title, text, **k: script.errors.append(text))


def test_import_buttons_are_enabled(main_window):
    assert main_window.create_from_samples_button.isEnabled()
    assert main_window.import_library_button.isEnabled()


def test_create_flow_creates_the_profile_and_prompts_for_devices(main_window, monkeypatch):
    script = Script()
    install(monkeypatch, main_window, script)
    renders, syncs = [], []
    monkeypatch.setattr(main_window, "_render_all", lambda: renders.append(1))
    monkeypatch.setattr(main_window.sound_service, "sync_registry",
                        lambda: syncs.append(len(renders)))
    main_window.create_from_samples_button.click()
    assert script.events == ["source", "build_preview", "read", "preview:create",
                             "run_import", "import", "report", "assign"]
    state = main_window.organ_service.state
    assert state.engine_mode == "sampler"
    assert [k.name for k in state.keyboards] == ["Pedal", "Great"]
    assert all(k.device_id == UNASSIGNED_DEVICE for k in state.keyboards)
    assert renders == [1] and syncs == [1]  # render first, then the engine sync
    assert script.session.shut >= 1 and main_window._import_session is None


def test_library_flow_creates_no_profile(main_window, monkeypatch):
    script = Script()
    install(monkeypatch, main_window, script)
    before = main_window.organ_service.list_profiles()
    main_window.import_library_button.click()
    assert script.events[-1] == "report" and "assign" not in script.events
    assert "preview:library" in script.events
    assert main_window.organ_service.list_profiles() == before


@pytest.mark.parametrize("step", ["source", "read", "preview", "import"])
def test_cancel_in_any_step_shuts_the_worker_down(main_window, monkeypatch, step):
    script = Script(stop_at=step)
    install(monkeypatch, main_window, script)
    main_window.create_from_samples_button.click()
    assert "report" not in script.events and script.errors == []
    assert script.session.shut == 1 and main_window._import_session is None
    assert main_window.organ_service.state.keyboards == []


def test_failure_shows_an_error_and_keeps_the_previous_profile(main_window, monkeypatch):
    organ = main_window.organ_service
    old = organ.create_empty_profile("Old")
    script = Script(fail_at="import")
    install(monkeypatch, main_window, script)
    main_window.create_from_samples_button.click()
    assert script.errors == ["no room"]
    assert organ.active_profile_id == old and script.session.shut == 1


def test_assign_devices_dialog_assigns_with_the_device_channel(main_window):
    from organizer.ui.dialogs.assign_devices_dialog import AssignDevicesDialog

    organ, midi = main_window.organ_service, main_window.midi_service
    first = organ.add_keyboard("A", "Manual", "Keys")
    second = organ.add_keyboard("B", "Manual", UNASSIGNED_DEVICE)
    assert second.channel == 2
    calls = []

    def assign(keyboard, device_id, channel):
        calls.append((keyboard.name, device_id, channel))
        organ.assign_keyboard(keyboard.object_id, device_id, channel)

    dialog = AssignDevicesDialog(organ, midi, assign, main_window)
    assert list(dialog.combos) == [second.object_id]
    combo = dialog.combos[second.object_id]
    combo.setCurrentIndex(combo.findData("Keys")) if combo.findData("Keys") >= 0 else None
    if combo.findData("Keys") < 0:
        combo.addItem("Keys", "Keys")
        combo.setCurrentIndex(combo.findData("Keys"))
    dialog.assign_button.click()
    assert calls == [("B", "Keys", first.channel)]
    assert second.channel == first.channel
    dialog.deleteLater()


def _detected(device_id):
    return MidiDeviceInfo(device_id=device_id, name=device_id, input_name=device_id,
                          output_name=None, input_port=0, output_port=None)


def _scan_dialog(window, monkeypatch):
    from organizer.ui.dialogs.assign_devices_dialog import AssignDevicesDialog

    organ, midi = window.organ_service, window.midi_service
    great = organ.add_keyboard("Great", "Manual", UNASSIGNED_DEVICE)
    pedal = organ.add_keyboard("Pedal", "Pedal", UNASSIGNED_DEVICE)
    calls = []

    def scan():
        calls.append("scan")
        midi.scan_state_changed.emit(True, "automatic scan")
        return True

    monkeypatch.setattr(midi, "scan_automatically", scan)
    monkeypatch.setattr(midi, "cancel_automatic_scan", lambda: calls.append("cancel"))
    dialog = AssignDevicesDialog(organ, midi, lambda *a: None, window)
    return dialog, midi, great.object_id, pedal.object_id, calls


def test_assign_devices_scan_fills_only_the_scanned_keyboard(main_window, monkeypatch):
    dialog, midi, great, pedal, calls = _scan_dialog(main_window, monkeypatch)
    dialog.scan_buttons[pedal].click()
    assert calls == ["scan"]
    assert dialog.scan_buttons[pedal].text() == "Cancel scan"
    assert not dialog.scan_buttons[great].isEnabled()
    assert "Pedal" in dialog.scan_status.text()

    info = _detected("Pads")
    midi._infos[info.device_id] = info
    midi.device_detected.emit(info)
    midi.scan_state_changed.emit(False, "automatic scan")
    assert dialog.combos[pedal].selected_device_id == "Pads"
    assert dialog.combos[great].selected_device_id == ""
    assert dialog.combos[great].findData("Pads") > 0
    assert dialog.scan_buttons[pedal].text() == "Scan"
    assert dialog.scan_buttons[great].isEnabled()
    dialog.deleteLater()


def test_assign_devices_scan_can_be_cancelled_and_closing_cancels(main_window, monkeypatch):
    dialog, midi, great, _pedal, calls = _scan_dialog(main_window, monkeypatch)
    dialog.scan_buttons[great].click()
    dialog.scan_buttons[great].click()
    assert calls == ["scan", "cancel"]
    midi.scan_state_changed.emit(False, "automatic scan")
    dialog.scan_buttons[great].click()
    dialog.reject()
    assert calls[-1] == "cancel"
    # a late detection does not touch the closed dialog
    midi.device_detected.emit(_detected("Late"))
    assert dialog.combos[great].selected_device_id == ""
    dialog.deleteLater()


def test_unassigned_keyboard_card_shows_the_warning(main_window):
    main_window.organ_service.add_keyboard("Silent", "Manual", UNASSIGNED_DEVICE)
    main_window._render_all()
    labels = main_window.findChildren(QLabel, "keyboard-unassigned")
    assert len(labels) == 1
    assert labels[0].text().startswith("No MIDI device: this keyboard is silent")


def test_close_event_shuts_the_session_down(main_window):
    calls = []

    class Fake:
        def shutdown(self):
            calls.append(1)

    main_window._import_session = Fake()
    main_window._shutdown_import()
    assert calls == [1]


def test_create_flow_releases_old_voices_reloads_devices_and_confirms(main_window, monkeypatch):
    organ = main_window.organ_service
    organ.create_empty_profile("Old")
    keyboard = organ.add_keyboard("Old great", "Manual", "Keys")
    voice = organ.add_voice(keyboard.object_id, "Old stop")
    voice.enabled = True
    script = Script()
    install(monkeypatch, main_window, script)
    asked, released, reloaded = [], [], []
    monkeypatch.setattr(import_flow, "confirm", lambda *a, **k: asked.append(a[2]) or True)
    monkeypatch.setattr(main_window.midi_service, "release_voice", released.append)
    monkeypatch.setattr(main_window.midi_service, "reload_profile_devices",
                        lambda: reloaded.append(1))
    main_window.create_from_samples_button.click()
    assert len(asked) == 1 and "replaces the current" in asked[0]
    assert released == [voice.voice_id] and reloaded == [1]
    assert main_window._active_combination is None


def test_declined_replace_confirmation_creates_nothing(main_window, monkeypatch):
    organ = main_window.organ_service
    old = organ.create_empty_profile("Old")
    script = Script()
    install(monkeypatch, main_window, script)
    monkeypatch.setattr(import_flow, "confirm", lambda *a, **k: False)
    main_window.create_from_samples_button.click()
    assert organ.active_profile_id == old and "assign" not in script.events


def test_failed_creation_rerenders_and_restores_state_without_a_previous_profile(
        main_window, monkeypatch):
    organ = main_window.organ_service
    organ.add_keyboard("Legacy", "Manual", UNASSIGNED_DEVICE)  # no active profile
    script = Script()
    install(monkeypatch, main_window, script)
    shown = []
    monkeypatch.setattr(main_window, "_show_error", shown.append)  # no modal in tests
    renders = []
    monkeypatch.setattr(main_window, "_render_all", lambda: renders.append(1))
    monkeypatch.setattr(organ, "set_engine_mode",
                        lambda mode: (_ for _ in ()).throw(RuntimeError("boom")))
    main_window.create_from_samples_button.click()
    assert renders == [1] and shown == ["boom"]
    assert [k.name for k in organ.state.keyboards] == ["Legacy"]
    assert organ.state.voices == {}
