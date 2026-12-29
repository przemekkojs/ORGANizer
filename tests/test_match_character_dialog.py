"""The "Match to sample set..." dialog and its menu item."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QSlider  # noqa: E402

from organizer.models.sample_ref import SampleVoiceRef  # noqa: E402
from organizer.models.voice_types import VoiceType  # noqa: E402
from organizer.services.character_match import CharacterMatch  # noqa: E402
from organizer.services.fit_session import FitSession  # noqa: E402
from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.ui.dialogs.match_character_dialog import MatchCharacterDialog  # noqa: E402
from organizer.ui.main_window import MainWindow  # noqa: E402
from sound.fit.protocol import FitFailed, FitProgress, FitResult  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402
from tests.fit_fakes import FakeFitProcess  # noqa: E402
from tests.qt_support import dispose_window  # noqa: E402

RESULT = FitResult(tuple((6.0,) * 32 for _ in range(6)), -4.0, 0.4, 2.0, (60,), (), 0, ())


@pytest.fixture
def env(tmp_path, monkeypatch):
    QApplication.instance() or QApplication([])
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(
        organ, rtmidi_module=FakeRtMidi(["Device", "ORGANizer-Input", "ORGANizer-Output"]))
    organ.create_empty_profile("Sampled")
    keyboard = organ.add_keyboard("Great", "Manual", "great")

    def add(name, voice_type=VoiceType.PRINCIPAL, sample=True):
        voice = organ.add_voice(keyboard.object_id, name, voice_type, "8")
        if sample:
            organ.set_voice_sample(
                voice.voice_id, SampleVoiceRef(name, f"i/{name}.voice", -2.0))
        return voice

    refs = [add("Principal"), add("Flute", VoiceType.FLUTE), add("Octave"), add("Fifth")]
    add("Unsampled", sample=False)
    organ.set_voice_noise_role(add("Blower").voice_id, "blower")
    organ.set_voice_synthesized(add("Other synth").voice_id, True)
    target = add("Gamba", VoiceType.STRING, sample=False)
    organ.set_voice_synthesized(target.voice_id, True)
    organ.state.engine_mode = "sampler"
    window = MainWindow(organ, midi)
    window._message_timer.stop()
    sends = []
    window.sound_service.sync_structure = lambda: sends.append(target.fit)
    library = tmp_path / "library"
    library.mkdir()
    processes = []

    def spawn(request):
        processes.append(FakeFitProcess(request))
        return processes[-1]

    class Env:
        def dialog(self, root=library):
            match = CharacterMatch(FitSession(spawn))
            return MatchCharacterDialog(target, organ, window.sound_service, root,
                                        window, match=match)

        def reply(self, dialog, *messages):
            processes[-1].messages += messages
            dialog.match.session.poll()

    e = Env()
    e.window, e.organ, e.target, e.refs = window, organ, target, refs
    e.sends, e.library, e.processes, e.tmp = sends, library, processes, tmp_path
    yield e
    dispose_window(window, midi)


def button(dialog, name):
    return dialog.findChild(QPushButton, name)


def check(dialog, *names):
    for row in range(dialog.reference_list.count()):
        item = dialog.reference_list.item(row)
        item.setCheckState(Qt.CheckState.Checked if item.text().startswith(names)
                           else Qt.CheckState.Unchecked)


def report(dialog):
    return dialog.findChild(QLabel, "match-report").text()


def test_only_the_sampled_stops_can_be_references(env):
    dialog = env.dialog()
    names = [dialog.reference_list.item(i).text() for i in range(dialog.reference_list.count())]
    assert [n.split()[0] for n in names] == ["Principal", "Flute", "Octave", "Fifth"]
    assert dialog.findChild(QSlider, "match-strength").value() == 100


def test_one_to_three_references(env):
    dialog = env.dialog()
    run = button(dialog, "match-run")
    assert not run.isEnabled()
    check(dialog, "Principal")
    assert run.isEnabled()
    check(dialog, "Principal", "Flute", "Octave")
    assert run.isEnabled()
    check(dialog, "Principal", "Flute", "Octave", "Fifth")
    assert not run.isEnabled()


def test_the_match_is_applied_to_the_stop(env):
    dialog = env.dialog()
    check(dialog, "Flute")
    dialog.findChild(QSlider, "match-strength").setValue(50)
    button(dialog, "match-run").click()
    request = env.processes[0].request
    assert (request.voice_type, request.rel_path, request.footage) == (
        "flute", "i/Flute.voice", "8")
    env.reply(dialog, FitProgress(1, 2))
    assert dialog.progress_bar.value() == 500
    env.reply(dialog, RESULT)
    fit = env.target.fit
    assert fit.source == "character" and fit.correction[0][0] == 3.0
    assert env.target.synth["volume_db"] == -3.0  # half of (-4 and the -2 of the reference)
    assert env.sends == [fit]
    assert "Flute" in report(dialog)


def test_remove_fit_restores_the_parameters(env):
    env.organ.set_voice_synth(env.target.voice_id, {"brightness": 0.8})
    dialog = env.dialog()
    assert button(dialog, "match-remove").isHidden()
    check(dialog, "Principal")
    button(dialog, "match-run").click()
    env.reply(dialog, RESULT)
    assert not button(dialog, "match-remove").isHidden()
    button(dialog, "match-remove").click()
    assert env.target.fit is None and env.target.synth == {"brightness": 0.8}
    assert env.sends[-1] is None


def test_a_failed_fit_is_shown_and_applies_nothing(env):
    dialog = env.dialog()
    check(dialog, "Principal", "Flute")
    button(dialog, "match-run").click()
    env.reply(dialog, RESULT)
    env.reply(dialog, FitFailed("No tone."))
    assert env.target.fit is None and env.sends == []
    assert report(dialog).startswith("Flute") and report(dialog).endswith("No tone.")
    assert button(dialog, "match-run").isEnabled()


@pytest.mark.parametrize("change", ["type", "reference", "removed", "flag"])
def test_a_stale_result_is_dropped(env, change):
    dialog = env.dialog()
    check(dialog, "Principal")
    button(dialog, "match-run").click()
    if change == "type":
        env.organ.update_voice(env.target.voice_id, voice_type=VoiceType.FLUTE)
    elif change == "reference":
        env.organ.set_voice_sample(env.refs[0].voice_id, SampleVoiceRef("x", "i/x.voice"))
    elif change == "removed":
        env.organ.state.voices.pop(env.target.voice_id)
    else:
        env.organ.set_voice_synthesized(env.target.voice_id, False)
    env.reply(dialog, RESULT)
    assert env.target.fit is None and env.sends == []
    assert "discarded" in report(dialog)


def test_closing_cancels_the_running_fit(env):
    dialog = env.dialog()
    check(dialog, "Principal")
    button(dialog, "match-run").click()
    dialog.reject()
    assert env.processes[0].terminated


def test_a_missing_library_is_said(env):
    dialog = env.dialog(env.tmp / "nowhere")
    assert "No library" in dialog.findChild(QLabel, "match-info").text()
    check(dialog, "Principal")
    assert not button(dialog, "match-run").isEnabled()


def test_the_menu_opens_the_dialog(env, monkeypatch):
    assert env.window._voice_menu_actions(env.target) == [
        "Assign MIDI...", "Synthesized", "Parameters...", "Match to sample set..."]
    assert "Match to sample set..." not in env.window._voice_menu_actions(env.refs[0])
    opened = []
    monkeypatch.setattr(MatchCharacterDialog, "exec", lambda self: opened.append(self.voice))
    monkeypatch.setattr(env.window, "_sampler_preferences", lambda: (env.library, 75))
    env.window._open_match(env.target)
    assert opened == [env.target]


def test_the_dialog_says_which_pitch_the_match_is_for(env):
    env.organ.state.voices[env.target.voice_id].footage = "2"
    dialog = env.dialog()
    check(dialog, "Principal")
    button(dialog, "match-run").click()
    env.reply(dialog, FitResult(tuple((0.0,) * 32 for _ in range(6)), 0.0, 0.5, 1.0, (60,), (), 0, ()))
    assert env.organ.state.voices[env.target.voice_id].fit.correction[3][0] > 1.0
