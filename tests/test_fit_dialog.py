"""The Fit dialog and the Fit button of the voice edit dialog."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import (QApplication, QDialog, QLabel, QListWidget,  # noqa: E402
                               QProgressBar, QPushButton)

from organizer.models.voice_types import VoiceType  # noqa: E402
from organizer.services import fit_session  # noqa: E402
from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.ui.dialogs.fit_dialog import FitDialog  # noqa: E402
from organizer.ui.dialogs.voice_dialog import VoiceDialog  # noqa: E402
from organizer.ui.main_window import MainWindow  # noqa: E402
from sound.fit.protocol import FitFailed, FitProgress, FitResult  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402
from tests.fit_fakes import FakeFitProcess  # noqa: E402
from tests.qt_support import dispose_window  # noqa: E402
from tests.sound.fit_fixtures import make_library  # noqa: E402

CORRECTION = tuple((1.0,) * 32 for _ in range(6))
RESULT = FitResult(CORRECTION, -3.0, 0.4, 1.5, (60, 72), (36, 48, 84, 96), 2,
                   ("key 61: generated pipe",))


@pytest.fixture
def env(tmp_path, monkeypatch):
    QApplication.instance() or QApplication([])
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(
        organ, rtmidi_module=FakeRtMidi(["Device", "ORGANizer-Input", "ORGANizer-Output"]))
    organ.create_empty_profile("Synth")
    keyboard = organ.add_keyboard("Great", "Manual", "great")
    voice = organ.add_voice(keyboard.object_id, "Principal", VoiceType.PRINCIPAL, "8")
    window = MainWindow(organ, midi)
    window._message_timer.stop()
    organ.state.engine_mode = "synth"
    sends = []
    window.sound_service.sync_structure = lambda: sends.append(voice.fit)
    library = tmp_path / "library"
    make_library(library, {60: (0.2,)})
    monkeypatch.setattr(window, "_sampler_preferences", lambda: (library, 75))
    processes = []

    def spawn(request):
        processes.append(FakeFitProcess(request))
        return processes[-1]

    monkeypatch.setattr(fit_session, "_SpawnedFit", spawn)

    class Env:
        pass

    e = Env()
    e.window, e.organ, e.voice, e.keyboard = window, organ, voice, keyboard
    e.sends, e.library, e.processes, e.tmp = sends, library, processes, tmp_path
    yield e
    dispose_window(window, midi)


def _child(widget, kind, name):
    return widget.findChild(kind, name)


def _dialog(env, library=None):
    return FitDialog(env.voice, env.organ, env.window.sound_service,
                     library if library is not None else env.library, env.window)


def _run(dialog, env, message):
    dialog.voice_list.setCurrentRow(0)
    _child(dialog, QPushButton, "fit-run").click()
    env.processes[-1].messages.append(message)
    dialog.session.poll()


def _edit(env, monkeypatch, then=lambda dialog: None):
    """Open the voice's edit dialog, run ``then`` on it, cancel it; return it."""
    opened = []

    def fake_exec(dialog):
        opened.append(dialog)
        then(dialog)
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(VoiceDialog, "exec", fake_exec)
    env.window._edit_voice(env.voice)
    return opened[0]


@pytest.mark.parametrize("mode, offered", [("synth", True), ("sampler", False), ("off", False)])
def test_button_only_in_synth_mode(env, monkeypatch, mode, offered):
    env.organ.state.engine_mode = mode
    dialog = _edit(env, monkeypatch)
    assert (_child(dialog, QPushButton, "voice-fit") is not None) is offered


def test_no_button_when_adding_a_voice(env, monkeypatch):
    opened = []
    monkeypatch.setattr(VoiceDialog, "exec",
                        lambda d: (opened.append(d), QDialog.DialogCode.Rejected)[1])
    env.window._add_voice(env.keyboard)
    assert _child(opened[0], QPushButton, "voice-fit") is None


def test_button_disabled_while_the_type_differs(env, monkeypatch):
    dialog = _edit(env, monkeypatch)
    button = _child(dialog, QPushButton, "voice-fit")
    assert button.isEnabled()
    dialog.type_input.setCurrentIndex(dialog.type_input.findData(VoiceType.FLUTE))
    assert not button.isEnabled()
    dialog.type_input.setCurrentIndex(dialog.type_input.findData(VoiceType.PRINCIPAL))
    assert button.isEnabled()


def test_fit_applies_at_once_and_survives_cancelling_the_edit_dialog(env, monkeypatch):
    monkeypatch.setattr(FitDialog, "exec",
                        lambda d: _run(d, env, RESULT) or QDialog.DialogCode.Rejected)
    dialog = _edit(env, monkeypatch,
                   then=lambda d: _child(d, QPushButton, "voice-fit").click())
    assert env.voice.fit.correction == CORRECTION and env.voice.fit.source == "Test 8"
    assert env.voice.synth["volume_db"] == -3.0
    assert env.sends and env.sends[-1] is env.voice.fit
    assert _child(dialog, QLabel, "voice-fit-status").text() == "Fitted to Test 8"


def test_request_describes_the_voice(env):
    dialog = _dialog(env)
    _run(dialog, env, FitProgress(2, 8))
    request = env.processes[0].request
    assert (request.voice_type, request.footage, request.choruses) == ("principal", "8", 0)
    assert request.rel_path == "imp/voice.voice" and request.library_root == str(env.library)
    bar = _child(dialog, QProgressBar, "fit-progress")
    assert (bar.value(), bar.maximum()) == (2, 8)
    assert not dialog.voice_list.isEnabled()
    assert not _child(dialog, QPushButton, "fit-run").isEnabled()
    dialog.reject()


def test_report_after_success(env):
    dialog = _dialog(env)
    _run(dialog, env, RESULT)
    text = _child(dialog, QLabel, "fit-report").text()
    assert "C4, C5" in text and "C2, C3, C6, C7" in text
    assert "2" in text and "key 61: generated pipe" in text
    assert dialog.close_button_text() == "Close"
    assert not _child(dialog, QPushButton, "fit-remove").isHidden()


def test_cancel_while_running_changes_nothing(env):
    dialog = _dialog(env)
    dialog.voice_list.setCurrentRow(0)
    _child(dialog, QPushButton, "fit-run").click()
    env.processes[0].messages.append(RESULT)
    dialog.reject()
    dialog.session.poll()
    assert env.processes[0].terminated and env.voice.fit is None and env.sends == []


def test_failure_shows_the_message(env):
    dialog = _dialog(env)
    _run(dialog, env, FitFailed("The recordings contain no tone to fit to."))
    assert "no tone" in _child(dialog, QLabel, "fit-report").text()
    assert env.voice.fit is None
    assert _child(dialog, QPushButton, "fit-run").isEnabled()


def test_result_for_a_removed_voice_is_discarded(env):
    dialog = _dialog(env)
    dialog.voice_list.setCurrentRow(0)
    _child(dialog, QPushButton, "fit-run").click()
    env.organ.remove_voice(env.keyboard.object_id, env.voice.voice_id)
    env.processes[0].messages.append(RESULT)
    dialog.session.poll()
    assert env.voice.fit is None and env.sends == []
    assert "discarded" in _child(dialog, QLabel, "fit-report").text()


@pytest.mark.parametrize("name", ["missing", "empty"])
def test_empty_or_missing_library_shows_a_message(env, name):
    root = env.tmp / name
    if name == "empty":
        root.mkdir()
    dialog = _dialog(env, root)
    assert not _child(dialog, QLabel, "fit-info").isHidden()
    assert _child(dialog, QListWidget, "fit-voice-list").count() == 0
    assert not _child(dialog, QPushButton, "fit-run").isEnabled()


def test_remove_fit_only_offered_when_fitted(env):
    assert _child(_dialog(env), QPushButton, "fit-remove").isHidden()
    env.organ.apply_voice_fit(env.voice.voice_id, CORRECTION,
                              {"volume_db": 0.0, "noise": 0.5, "attack": 1.0}, "A")
    dialog = _dialog(env)
    button = _child(dialog, QPushButton, "fit-remove")
    assert not button.isHidden()
    button.click()
    assert env.voice.fit is None and env.sends[-1] is None and button.isHidden()


def test_registers_row_has_no_fit_button(env):
    env.window._render_all()
    texts = [b.text() for b in env.window.findChildren(QPushButton)]
    assert "Fit..." not in texts and "Fit" not in texts
