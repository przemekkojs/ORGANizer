from PySide6.QtWidgets import QCheckBox, QPushButton

from organizer.models import VoiceType
from tests.test_cancelers_ui import _build, _close


def _rows(window):
    return [window._voice_row(k, v) for k in window.organ_service.state.keyboards
            for v in window.organ_service.voices_for_keyboard(k.object_id)]


def test_voice_row_has_only_toggle_edit_remove(tmp_path):
    _app, organ, midi, window, great, *_ = _build(tmp_path)
    try:
        for vt in VoiceType:
            organ.add_voice(great.object_id, f"V-{vt.name}", vt, "8")
        for row in _rows(window):
            assert len(row.findChildren(QCheckBox)) == 1
            assert {b.text() for b in row.findChildren(QPushButton)} == {"Edit", "Remove"}
            texts = {c.text() for c in row.findChildren(QCheckBox)}
            assert not texts & {"Crescendo", "General", "Reed cancelled", "Mixture cancelled"}
    finally:
        _close(window, midi)


def test_cancellation_still_silences_voice_in_model_and_console(tmp_path):
    _app, organ, midi, window, great, _s, reed, *_ = _build(tmp_path)
    try:
        reed.enabled = True
        organ.set_canceler("reed", great.object_id, True)
        assert reed.cancelled and not reed.is_enabled
        window._render_all()
        assert reed.cancelled and not reed.is_enabled
        # The Registers row no longer shows it, but the Console does: the
        # drawn toggle stays on and its Reed lamp is lit.
        window.tab_widget.setCurrentWidget(window.console_page)
        toggle = window._console_voice_toggles[reed.voice_id][0]
        assert toggle.isChecked()
        assert toggle.indicators.reed.isChecked()
        assert not toggle.indicators.mixture.isChecked()
        organ.set_canceler("reed", great.object_id, False)
        window._console_refresh()
        assert reed.is_enabled
        assert not toggle.indicators.reed.isChecked()
    finally:
        window.tab_widget.setCurrentIndex(0)
        _close(window, midi)
