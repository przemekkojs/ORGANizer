from PySide6.QtWidgets import QCheckBox, QPushButton

from organizer.models import VoiceType
from tests.test_cancelers_ui import _build, _close


def _rows(window):
    from PySide6.QtWidgets import QWidget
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
    finally:
        _close(window, midi)
