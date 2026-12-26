import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QCheckBox  # noqa: E402

from organizer.models import VoiceType, midi_control_id  # noqa: E402
from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.ui.main_window import MainWindow  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402
from tests.qt_support import dispose_window  # noqa: E402


def _build(tmp_path):
    app = QApplication.instance() or QApplication([])
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(organ, rtmidi_module=FakeRtMidi(["Device", "ORGANizer-Input", "ORGANizer-Output"]))
    organ.create_empty_profile("T")
    great = organ.add_keyboard("Great", "Manual", "great")
    swell = organ.add_keyboard("Swell", "Manual", "swell")
    reed = organ.add_voice(great.object_id, "Trompete", VoiceType.REED, "8")
    flute = organ.add_voice(great.object_id, "Flöte", VoiceType.FLUTE, "8")
    swell_reed = organ.add_voice(swell.object_id, "Oboe", VoiceType.REED, "8")
    mixture = organ.add_voice(swell.object_id, "Mixtur", VoiceType.MIXTURE)
    window = MainWindow(organ, midi)
    window._render_all()
    app.processEvents()
    return app, organ, midi, window, great, swell, reed, flute, swell_reed, mixture


def _close(window, midi):
    dispose_window(window, midi)


def _boxes(window, name):
    from PySide6.QtCore import QCoreApplication, QEvent

    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    return window.findChildren(QCheckBox, name)


def test_canceler_tiles_exist(tmp_path):
    _app, _organ, midi, window, *_rest = _build(tmp_path)
    try:
        assert len(_boxes(window, "canceler-general-reed")) == 1
        assert len(_boxes(window, "canceler-general-mixture")) == 1
        assert len(_boxes(window, "canceler-reed")) == 2
        assert len(_boxes(window, "canceler-mixture")) == 2
        assert len(_boxes(window, "canceler-general-anches")) == 1
        assert len(_boxes(window, "canceler-general-fonds")) == 1
        assert len(_boxes(window, "canceler-anches")) == 2
        assert len(_boxes(window, "canceler-fonds")) == 2
    finally:
        _close(window, midi)


def test_keyboard_reed_canceler_cancels_reed_but_not_hand_toggle(tmp_path):
    _app, organ, midi, window, great, swell, reed, flute, swell_reed, _m = _build(tmp_path)
    try:
        reed.enabled = True
        window._render_all()
        great_box = _boxes(window, "canceler-reed")[0]  # Great is first
        great_box.setChecked(True)
        assert organ.canceler_state("reed", great.object_id) is True
        assert reed.cancelled is True and reed.enabled is True
        assert flute.cancelled is False and swell_reed.cancelled is False
        assert not hasattr(window, "_reed_cancelled_toggles")
        assert not reed.is_enabled and swell_reed.cancelled is False
        assert window._voice_toggles[reed.voice_id][0].isChecked() is True
    finally:
        _close(window, midi)


def test_general_canceler_affects_every_keyboard(tmp_path):
    _app, organ, midi, window, _g, _s, reed, flute, swell_reed, mixture = _build(tmp_path)
    try:
        _boxes(window, "canceler-general-reed")[0].setChecked(True)
        assert reed.cancelled and swell_reed.cancelled
        assert not flute.cancelled and not mixture.cancelled
        _boxes(window, "canceler-general-mixture")[0].setChecked(True)
        assert mixture.cancelled
        assert not hasattr(window, "_mixture_cancelled_toggles")
        assert not mixture.is_enabled
    finally:
        _close(window, midi)


def test_device_canceler_press_does_not_flush_voice_changes_to_devices(tmp_path):
    _app, organ, midi, window, great, *_rest = _build(tmp_path)
    try:
        calls = []
        window._sync_crescendo_outputs = lambda before: calls.append(before)
        control_id = midi_control_id("canceler", "reed", great.object_id)
        window._assignment_message_received("dev", [0x90, 1, 127], True, [control_id])
        assert organ.canceler_state("reed", great.object_id) is True
        assert calls == []
    finally:
        _close(window, midi)


def test_anches_tile_toggles_group_and_silences_anches_voices(tmp_path):
    _app, organ, midi, window, great, *_rest = _build(tmp_path)
    try:
        oboe = organ.add_voice(great.object_id, "Oboe", VoiceType.REED, "8", anches=True)
        window._render_all()
        tile = _boxes(window, "canceler-anches")[0]  # Great is first
        assert tile.isChecked() is True  # A/F checked = group sounds
        tile.setChecked(False)
        assert organ.group_state("anches", great.object_id) is False
        assert oboe.cancelled is True
        window._render_all()
        assert _boxes(window, "canceler-anches")[0].isChecked() is False
        assert _boxes(window, "canceler-fonds")[0].isChecked() is True
    finally:
        _close(window, midi)


def test_registers_switches_are_named_checkboxes(tmp_path):
    _app, organ, midi, window, great, *_ = _build(tmp_path)
    try:
        texts = ["Reeds off", "Mixtures off", "Anches", "Fonds", "Couplers", "Octaves"]
        for scope, scope_label in (("general", "General"), (great.object_id, "Great")):
            row = window._canceler_row(scope, scope_label)
            assert [b.text() for b in row.findChildren(QCheckBox)] == texts
    finally:
        _close(window, midi)


def test_couplers_box_toggles_the_group_and_keeps_coupler_boxes(tmp_path):
    _app, organ, midi, window, great, swell, *_ = _build(tmp_path)
    try:
        coupler = next(c for c in organ.state.couplers
                       if c.switch_kind == "couplers" and c.mode == "all")
        coupler.enabled = True
        window._render_all()
        box = _boxes(window, "canceler-general-couplers")[0]
        assert box.isChecked()
        box.setChecked(False)
        assert organ.group_state("couplers", "general") is False
        assert coupler.cancelled
        assert window._coupler_toggles[coupler.key][0].isChecked()
    finally:
        _close(window, midi)


def test_octaves_box_offers_its_midi_assignment(tmp_path):
    from PySide6.QtCore import QPoint

    _app, _organ, midi, window, *_ = _build(tmp_path)
    try:
        opened = []
        window._open_midi_assignment = lambda control_id, name: opened.append(control_id)
        _boxes(window, "canceler-general-octaves")[0].customContextMenuRequested.emit(
            QPoint(0, 0))
        assert opened == [midi_control_id("canceler", "octaves", "general")]
    finally:
        _close(window, midi)
