"""Sampler UI: Engine tab widgets, load dialog, voice menu, silent marker."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from organizer.ui.dialogs.base_dialog import BaseDialog  # noqa: E402
from organizer.ui.dialogs.sample_load_dialog import SampleLoadDialog  # noqa: E402
from organizer.ui.dialogs.sample_voice_dialog import SampleVoiceDialog  # noqa: E402
from organizer.ui.render_scope import Panel  # noqa: E402
from sound.protocol import LoadFinished, LoadProgress  # noqa: E402
from tests.qt_support import dispose_window  # noqa: E402
from tests.test_engine_panel import _make, _w  # noqa: E402
from tests.sound.conftest import mini_library  # noqa: E402,F401


@pytest.fixture
def win(tmp_path, monkeypatch):
    monkeypatch.setattr(BaseDialog, "exec", lambda self: (_ for _ in ()).throw(
        AssertionError("exec() used")))
    window, midi, _ = _make(tmp_path)
    window.organ_service.set_engine_mode("sampler")
    window.organ_service.add_keyboard("Great", "Manual", "great")
    kb = next(iter(window.organ_service.state.keyboards.values())) \
        if isinstance(window.organ_service.state.keyboards, dict) \
        else window.organ_service.state.keyboards[0]
    voice = window.organ_service.add_voice(kb.object_id, "Principal 8")
    window._voice = voice
    window._render_panel(Panel.VOICES)
    yield window
    dispose_window(window, midi)


def _progress(job, phase="samples", done=1, total=4):
    return LoadProgress(job, phase, done, total, 10, 100)


def test_sample_bits_enabled_and_applies(win, monkeypatch):
    combo = _w(win, type(win.engine_sample_bits), "engine-sample-bits")
    assert combo.isEnabled()
    seen = []
    monkeypatch.setattr(win, "_engine_apply", lambda **c: seen.append(c))
    combo.setCurrentIndex(0 if combo.currentIndex() else combo.count() - 1)
    assert seen and "sample_bits" in seen[-1]


def test_samples_label_only_in_sampler_mode(win):
    win._sample_update()
    assert not win.engine_samples.isHidden()
    assert not win.engine_load_samples.isHidden()
    win.organ_service.set_engine_mode("off")
    win._sample_update()
    assert win.engine_samples.isHidden()
    assert win.engine_load_samples.isHidden()


def test_samples_label_warns_when_not_locked(win):
    win.sound_service._sampler_memory = (3 * 2 ** 30, False, "not locked")
    win._sample_update()
    assert "3.0 GB" in win.engine_samples.text()
    assert "not locked" in win.engine_samples.text()
    assert win.engine_samples.property("state") == "warning"
    win.sound_service._sampler_memory = (3 * 2 ** 30, True, None)
    win._sample_update()
    assert win.engine_samples.property("state") == "ok"


def test_load_button_reloads(win, monkeypatch):
    calls = []
    monkeypatch.setattr(win.sound_service, "reload_samples", lambda: calls.append(1))
    win.engine_load_samples.click()
    assert calls == [1]


def test_dialog_opens_300ms_after_first_progress(win):
    win.sound_service.load_progress.emit(_progress(1))
    assert win._sample_dialog is None
    assert win._sample_timer.interval() == 300
    win._sample_timer.timeout.emit()
    assert win._sample_dialog.isVisible()


def test_no_dialog_when_the_job_finishes_first(win):
    win.sound_service.load_progress.emit(_progress(1))
    win.sound_service.load_finished.emit(LoadFinished(1, "ok", ""))
    win._sample_timer.timeout.emit()
    assert win._sample_dialog is None or not win._sample_dialog.isVisible()


def test_new_job_resets_the_dialog(win):
    win.sound_service.load_progress.emit(_progress(1))
    win._sample_timer.timeout.emit()
    win.sound_service.load_finished.emit(LoadFinished(1, "ok", ""))
    win.sound_service.load_progress.emit(_progress(2))
    assert win._sample_timer.isActive()
    assert win._sample_dialog.load_cancel_button.isEnabled()


def test_failure_with_closed_dialog_opens_the_error(win):
    win.sound_service.load_finished.emit(LoadFinished(5, "refused", "Not enough RAM"))
    dialog = win._sample_dialog
    assert dialog.isVisible()
    assert "Not enough RAM" in dialog.error_label.text()
    assert not dialog.close_action.isHidden()


def test_stop_loading_cancels(win, monkeypatch):
    calls = []
    monkeypatch.setattr(win.sound_service, "cancel_load", lambda: calls.append(1))
    win.sound_service.load_progress.emit(_progress(1))
    win._sample_timer.timeout.emit()
    win._sample_dialog.load_cancel_button.click()
    assert calls == [1]


def test_voice_menu_actions_follow_the_mode(win):
    voice = win._voice
    assert win._voice_menu_actions(voice) == ["Assign MIDI...", "Synthesized", "Sample voice...",
                                             "Noise role"]
    win.organ_service.set_engine_mode("synth")
    assert win._voice_menu_actions(voice) == ["Assign MIDI...", "Parameters..."]
    win.organ_service.set_engine_mode("off")
    assert win._voice_menu_actions(voice) == ["Assign MIDI..."]


def _markers(win):
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    return [m for m in win.findChildren(QLabel, "voice-silent")]


def test_silent_marker_reasons(win):
    voice = win._voice
    win.sound_service._silence = {voice.voice_id: "loading"}
    win.organ_service.set_voice_sample(voice.voice_id, _ref())
    win._refresh(Panel.VOICES)
    win._render_panel(Panel.VOICES)
    [marker] = _markers(win)
    assert marker.text() == "Loading..."
    assert marker.property("kind") == "info"
    win.sound_service._silence = {voice.voice_id: "partial"}
    win._render_panel(Panel.VOICES)
    [marker] = _markers(win)
    assert marker.text() == "Partial" and marker.property("kind") == "warning"
    win.sound_service._silence = {}
    win._render_panel(Panel.VOICES)
    assert not _markers(win)


def test_no_sample_marker_and_off_mode_has_none(win):
    [marker] = _markers(win)
    assert marker.text() == "No samples"
    win.organ_service.set_engine_mode("synth")
    win._render_panel(Panel.VOICES)
    assert not _markers(win)


def test_sampler_status_refreshes_what_shows_samples(win, monkeypatch):
    seen = []
    monkeypatch.setattr(win, "_refresh", lambda *p: seen.append(p))
    win.sound_service.sampler_status_changed.emit()
    # The matrices say which accessories are unavailable.
    assert (Panel.VOICES, Panel.ENGINE, Panel.GENERALS, Panel.CRESCENDO) in seen


def _ref():
    from organizer.models import SampleVoiceRef
    return SampleVoiceRef("x", "imp/x.voice")


def test_sample_voice_dialog_lists_and_returns_ref(mini_library):
    QApplication.instance() or QApplication([])
    dialog = SampleVoiceDialog(mini_library.library.root, None)
    assert dialog.voice_list.item(0).text() == "(none)"
    assert dialog.result_ref() is None
    dialog.voice_list.setCurrentRow(1)
    ref = dialog.result_ref()
    assert ref is not None and ref.rel_path
    dialog.filter_input.setText("zzzz-no-match")
    assert dialog.voice_list.item(1).isHidden()


def test_sample_voice_dialog_marks_missing_current(tmp_path):
    QApplication.instance() or QApplication([])
    dialog = SampleVoiceDialog(tmp_path / "nope", _ref())
    texts = [dialog.voice_list.item(i).text() for i in range(dialog.voice_list.count())]
    assert any(t.startswith("(missing)") for t in texts)
    assert "No library" in dialog.info_label.text()


def test_load_dialog_reset_error_state():
    QApplication.instance() or QApplication([])
    dialog = SampleLoadDialog()
    dialog.show_error_text("boom")
    assert "boom" in dialog.error_label.text()
    dialog.reset()
    assert dialog.error_label.isHidden()
