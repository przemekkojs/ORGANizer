"""Engine tab (sound engine settings/status) and the startup progress dialog."""
import os
import sys
import types

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (
    QCheckBox,  # noqa: E402
    QApplication,
    QComboBox,
    QDoubleSpinBox,
    QLabel,
    QProgressBar,
    QPushButton,
    QSlider,
    QSpinBox,
)

from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.ui.dialogs.base_dialog import BaseDialog  # noqa: E402
from organizer.ui.dialogs.engine_startup_dialog import EngineStartupDialog  # noqa: E402
from organizer.ui.main_window import MainWindow  # noqa: E402
from organizer.ui.render_scope import PANEL_TAB_KEYS, Panel  # noqa: E402
from sound import devices  # noqa: E402
from sound.protocol import Analysis
from sound.settings import SoundSettings, SoundSettingsStore  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402
from tests.qt_support import dispose_window  # noqa: E402


class FakeLister:
    def __init__(self, names):
        self.names = list(names)
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return list(self.names)


def _make(tmp_path, settings=None):
    QApplication.instance() or QApplication([])
    if settings is not None:
        SoundSettingsStore(tmp_path / "sound-engine.json").save(settings)
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(
        organ,
        rtmidi_module=FakeRtMidi(["Device", "ORGANizer-Input", "ORGANizer-Output"]),
    )
    organ.create_empty_profile("Engine")
    lister = FakeLister(["Speakers", "Headphones"])
    window = MainWindow(organ, midi, device_lister=lister)
    window._message_timer.stop()
    return window, midi, lister


@pytest.fixture
def env(tmp_path, monkeypatch):
    def no_exec(self):  # the startup dialog must never run a nested loop
        raise AssertionError("exec() used")

    monkeypatch.setattr(BaseDialog, "exec", no_exec)
    window, midi, lister = _make(tmp_path)
    yield window, lister
    dispose_window(window, midi)


@pytest.fixture
def loaded(tmp_path):
    window, midi, lister = _make(tmp_path, SoundSettings(
        device="Headphones", buffer_size=1024,
        sample_rate=96000, max_polyphony=128, master_volume=0.5,
    ))
    yield window, lister
    dispose_window(window, midi)


def _w(window, cls, name):
    widget = window.findChild(cls, name)
    assert widget is not None, name
    return widget


def _spy(window, monkeypatch):
    calls = []
    original = window.sound_service.apply_settings

    def spy(settings):
        calls.append(settings)
        original(settings)

    monkeypatch.setattr(window.sound_service, "apply_settings", spy)
    return calls


def _show_engine(window):
    for index in range(window.tab_widget.count()):
        if window.tab_widget.tabText(index) == "Engine":
            window.tab_widget.setCurrentIndex(index)
            return
    raise AssertionError("no Engine tab")


# ---- tab and widgets -------------------------------------------------------

def test_engine_tab_exists_and_is_owned_by_engine_panel(env):
    window, _ = env
    titles = [window.tab_widget.tabText(i) for i in range(window.tab_widget.count())]
    assert "Engine" in titles
    assert PANEL_TAB_KEYS[Panel.ENGINE] == "Engine"


def test_widgets_have_object_names(env):
    window, _ = env
    _w(window, QComboBox, "engine-device")
    buffer = _w(window, QSpinBox, "engine-buffer")
    assert (buffer.minimum(), buffer.maximum()) == (64, 4096)
    rate = _w(window, QComboBox, "engine-rate")
    assert [rate.itemData(i) for i in range(rate.count())] == [44100, 48000, 96000]
    polyphony = _w(window, QSpinBox, "engine-polyphony")
    assert (polyphony.minimum(), polyphony.maximum()) == (8, 16384)
    volume = _w(window, QSlider, "engine-volume")
    assert (volume.minimum(), volume.maximum()) == (-120, 0)
    _w(window, QLabel, "engine-status")
    _w(window, QLabel, "engine-stats")


def test_widgets_reflect_loaded_settings(loaded):
    window, _ = loaded
    assert _w(window, QComboBox, "engine-device").currentText() == "Headphones"
    assert _w(window, QSpinBox, "engine-buffer").value() == 1024
    assert _w(window, QComboBox, "engine-rate").currentData() == 96000
    assert _w(window, QSpinBox, "engine-polyphony").value() == 128
    assert _w(window, QSlider, "engine-volume").value() == -12  # 0.5


def test_bare_saved_device_shows_as_first_host_api_match(loaded, monkeypatch):
    window, lister = loaded  # saved device: bare "Headphones"
    lister.names = ["Speakers, MME", "Headphones, MME", "Headphones, Windows WASAPI"]
    calls = _spy(window, monkeypatch)
    _show_engine(window)
    device = _w(window, QComboBox, "engine-device")
    assert device.currentText() == "Headphones, MME"
    assert [device.itemText(i) for i in range(device.count())] == [
        "Default", "Speakers, MME", "Headphones, MME", "Headphones, Windows WASAPI"]
    window._engine_flush()
    assert calls == []  # shown migrated, not re-applied (no engine restart)
    device.setCurrentIndex(device.findText("Headphones, Windows WASAPI"))
    window._engine_flush()
    assert calls[-1].device == "Headphones, Windows WASAPI"


def test_widget_changes_apply_settings(env, monkeypatch):
    window, _ = env
    _show_engine(window)
    calls = _spy(window, monkeypatch)
    _w(window, QSpinBox, "engine-buffer").setValue(256)
    window._engine_flush()
    assert calls[-1].buffer_size == 256
    rate = _w(window, QComboBox, "engine-rate")
    rate.setCurrentIndex(rate.findData(44100))
    window._engine_flush()
    assert calls[-1].sample_rate == 44100
    _w(window, QSpinBox, "engine-polyphony").setValue(64)
    assert calls[-1].max_polyphony == 64
    _w(window, QSlider, "engine-volume").setValue(-24)
    assert calls[-1].master_volume == pytest.approx(10 ** -0.6)
    device = _w(window, QComboBox, "engine-device")
    device.setCurrentIndex(device.findText("Speakers"))
    window._engine_flush()
    assert calls[-1].device == "Speakers"
    device.setCurrentIndex(device.findText("Default"))
    window._engine_flush()
    assert calls[-1].device is None
    assert window.sound_service.settings == calls[-1]


def test_rapid_restart_class_changes_apply_once_after_debounce(env, monkeypatch):
    window, _ = env
    _show_engine(window)
    calls = _spy(window, monkeypatch)
    buffer = _w(window, QSpinBox, "engine-buffer")
    for _ in range(5):
        buffer.stepUp()
    rate = _w(window, QComboBox, "engine-rate")
    rate.setCurrentIndex(rate.findData(96000))
    rate.setCurrentIndex(rate.findData(44100))
    device = _w(window, QComboBox, "engine-device")
    device.setCurrentIndex(device.findText("Speakers"))
    assert calls == []  # nothing until the debounce fires
    assert window._engine_debounce.isActive()
    window._engine_debounce.setInterval(1)  # let the real timer fire
    window._engine_debounce.start()
    QTest.qWait(50)
    assert len(calls) == 1
    assert (calls[0].buffer_size, calls[0].sample_rate, calls[0].device) == (
        512 + 5, 44100, "Speakers")
    window._engine_flush()
    assert len(calls) == 1  # nothing pending any more


def test_non_restart_changes_apply_immediately(env, monkeypatch):
    window, _ = env
    calls = _spy(window, monkeypatch)
    _w(window, QSpinBox, "engine-polyphony").stepUp()
    assert calls[-1].max_polyphony == 2049
    _w(window, QSlider, "engine-volume").setValue(-40)
    assert calls[-1].master_volume == pytest.approx(0.1)


def test_pending_change_is_flushed_on_close(tmp_path):
    window, midi, _ = _make(tmp_path)
    try:
        _w(window, QSpinBox, "engine-buffer").setValue(2048)
        assert window._engine_debounce.isActive()
        window.close()
        assert SoundSettingsStore(tmp_path / "sound-engine.json").load(
            ).buffer_size == 2048
        assert window.sound_service.status == "stopped"  # no spawn on close
    finally:
        dispose_window(window, midi)


def test_syncing_widgets_from_settings_does_not_apply(loaded, monkeypatch):
    window, _ = loaded
    calls = _spy(window, monkeypatch)
    window._render_all()
    _show_engine(window)
    window._refresh(Panel.ENGINE)
    assert calls == []


def test_devices_enumerated_lazily_when_engine_tab_shown(env):
    window, lister = env
    assert lister.calls == 0
    _show_engine(window)
    device = _w(window, QComboBox, "engine-device")
    assert [device.itemText(i) for i in range(device.count())] == [
        "Default", "Speakers", "Headphones"]
    assert device.currentText() == "Default"
    window.tab_widget.setCurrentIndex(0)
    _show_engine(window)
    assert lister.calls == 1
    _w(window, QPushButton, "engine-refresh-devices").click()
    assert lister.calls == 2


def test_status_and_stats_labels_follow_service(env):
    window, _ = env
    service = window.sound_service
    status = _w(window, QLabel, "engine-status")
    stats = _w(window, QLabel, "engine-stats")
    service.status_changed.emit("starting")
    assert "Starting" in status.text()
    service.status_changed.emit("running")
    assert "Running" in status.text()
    service.stats_changed.emit(12, 3)
    assert "12" in stats.text() and "3" in stats.text()
    service.status_changed.emit("stopped")
    assert "Stopped" in status.text()
    service.status_changed.emit("error")
    service.error_occurred.emit("no device")
    assert "no device" in status.text()
    assert status.property("state") == "error"


def test_limiter_lamp_follows_the_service(env):
    window, _ = env
    lamp = _w(window, QLabel, "engine-limiter")
    assert lamp.text() == "Limiter"
    assert lamp.property("active") == "false"
    window.sound_service.limiter_changed.emit(True)
    assert lamp.property("active") == "true"
    window.sound_service.limiter_changed.emit(False)
    assert lamp.property("active") == "false"


# ---- startup dialog --------------------------------------------------------

def test_starting_shows_dialog_and_stage_updates_it(env):
    window, _ = env
    service = window.sound_service
    service.status_changed.emit("starting")
    dialog = window._engine_dialog
    assert isinstance(dialog, EngineStartupDialog)
    assert dialog.isVisible()
    assert not dialog.isModal()
    bar = dialog.findChild(QProgressBar, "engine-progress")
    assert bar.maximum() == 0  # busy until the first stage
    service.stage_changed.emit("Loading samples", 0.5)
    assert dialog.stage_label.text() == "Loading samples"
    assert bar.maximum() == 100 and bar.value() == 50
    service.status_changed.emit("running")
    assert not dialog.isVisible()


def test_error_shows_text_and_close_button_until_closed(env):
    window, _ = env
    service = window.sound_service
    service.status_changed.emit("starting")
    dialog = window._engine_dialog
    service.status_changed.emit("error")
    service.error_occurred.emit("PortAudio not found")
    assert dialog.isVisible()
    assert "PortAudio not found" in dialog.error_label.text()
    assert dialog.error_label.isVisible()
    assert dialog.close_action.isVisible()
    bar = dialog.findChild(QProgressBar, "engine-progress")
    assert not bar.isVisible()
    dialog.close_action.click()
    assert not dialog.isVisible()


def test_dialog_not_reopened_after_user_closes_it_for_same_start(env):
    window, _ = env
    service = window.sound_service
    service.status_changed.emit("starting")
    dialog = window._engine_dialog
    dialog.close_button.click()  # title bar close
    assert not dialog.isVisible()
    service.stage_changed.emit("Compiling", 0.3)
    assert not dialog.isVisible()
    service.status_changed.emit("error")
    service.error_occurred.emit("boom")
    assert not dialog.isVisible()
    # A new start attempt shows it again, reset to busy.
    service.status_changed.emit("starting")
    assert window._engine_dialog.isVisible()
    bar = window._engine_dialog.findChild(QProgressBar, "engine-progress")
    assert bar.isVisible() and bar.maximum() == 0
    assert not window._engine_dialog.error_label.isVisible()


def test_error_after_running_does_not_reopen_dialog(env):
    window, _ = env
    service = window.sound_service
    service.status_changed.emit("starting")
    service.status_changed.emit("running")
    dialog = window._engine_dialog
    assert not dialog.isVisible()
    service.status_changed.emit("error")
    service.error_occurred.emit("Sound engine process exited unexpectedly")
    assert not dialog.isVisible()
    assert "exited unexpectedly" in _w(window, QLabel, "engine-status").text()


def test_error_status_does_not_flash_unknown_error(env):
    window, _ = env
    service = window.sound_service
    service.status_changed.emit("starting")
    dialog = window._engine_dialog
    shown = []
    original = dialog.show_error
    dialog.show_error = lambda text: (shown.append(text), original(text))
    service.status_changed.emit("error")
    assert shown == []
    assert "Unknown error" not in dialog.error_label.text()
    service.error_occurred.emit("no device")
    assert shown == ["no device"]


def test_stopped_closes_dialog(env):
    window, _ = env
    window.sound_service.status_changed.emit("starting")
    window.sound_service.status_changed.emit("stopped")
    assert not window._engine_dialog.isVisible()


def test_dialog_standalone_set_stage_clamps_and_show_error(env):
    window, _ = env
    dialog = EngineStartupDialog(window)
    dialog.show()
    bar = dialog.findChild(QProgressBar, "engine-progress")
    dialog.set_stage("Done", 1.7)
    assert bar.value() == 100
    dialog.set_stage("Start", -1.0)
    assert bar.value() == 0
    dialog.show_error("bad")
    assert dialog.error_label.text().endswith("bad")
    assert not bar.isVisible()
    dialog.close()


# ---- device enumeration (Qt-free, lazy) ------------------------------------

def test_list_output_devices_uses_sounddevice_lazily(monkeypatch):
    monkeypatch.delenv("ORGANIZER_DISABLE_SOUND", raising=False)
    hostapis = ({"name": "MME"}, {"name": "Windows WASAPI"})
    fake = types.SimpleNamespace(query_devices=lambda: [
        {"name": "Mic", "hostapi": 0, "max_output_channels": 0},
        {"name": "Speakers", "hostapi": 0, "max_output_channels": 2},
        {"name": "Speakers", "hostapi": 1, "max_output_channels": 2},
    ], query_hostapis=lambda index=None: hostapis)
    monkeypatch.setitem(sys.modules, "sounddevice", fake)
    assert devices.list_output_devices() == ["Speakers, MME", "Speakers, Windows WASAPI"]


def test_list_output_devices_tolerates_failure(monkeypatch):
    monkeypatch.delenv("ORGANIZER_DISABLE_SOUND", raising=False)

    def broken():
        raise OSError("PortAudio library not found")

    monkeypatch.setitem(sys.modules, "sounddevice",
                        types.SimpleNamespace(query_devices=broken))
    assert devices.list_output_devices() == []
    monkeypatch.setitem(sys.modules, "sounddevice", None)  # import fails
    assert devices.list_output_devices() == []


def test_list_output_devices_skipped_when_sound_disabled(monkeypatch):
    monkeypatch.setenv("ORGANIZER_DISABLE_SOUND", "1")
    monkeypatch.setitem(sys.modules, "sounddevice", types.SimpleNamespace(
        query_devices=lambda: [{"name": "X", "max_output_channels": 2}]))
    assert devices.list_output_devices() == []


# ---- driver ----------------------------------------------------------------

def _driver_combo(window):
    return _w(window, QComboBox, "engine-driver")


def _choose_driver(window, data):
    combo = _driver_combo(window)
    combo.setCurrentIndex(combo.findData(data))


def test_driver_combo_lists_both_drivers(env):
    window, _ = env
    combo = _driver_combo(window)
    assert [combo.itemData(i) for i in range(combo.count())] == ["shared", "wasapi-exclusive"]
    assert [combo.itemText(i) for i in range(combo.count())] == [
        "Windows default (shared)", "WASAPI exclusive"]


def test_driver_combo_reflects_saved_driver(tmp_path):
    window, midi, _ = _make(tmp_path, SoundSettings(driver="wasapi-exclusive"))
    try:
        assert _driver_combo(window).currentData() == "wasapi-exclusive"
    finally:
        dispose_window(window, midi)


def test_changing_driver_is_debounced_and_applied(env, monkeypatch):
    window, _ = env
    calls = _spy(window, monkeypatch)
    _choose_driver(window, "wasapi-exclusive")
    assert calls == []
    QTest.qWait(window.ENGINE_DEBOUNCE_MS + 200)
    assert len(calls) == 1
    assert calls[0].driver == "wasapi-exclusive"


def test_exclusive_lists_only_wasapi_devices(env):
    window, lister = env
    lister.names = ["Speakers, MME", "Speakers, Windows WASAPI"]
    window._engine_list_devices()
    _choose_driver(window, "wasapi-exclusive")
    combo = _w(window, QComboBox, "engine-device")
    assert [combo.itemText(i) for i in range(combo.count())] == [
        "Default", "Speakers, Windows WASAPI"]


def test_changing_driver_moves_device_to_first_matching(tmp_path):
    window, midi, lister = _make(tmp_path, SoundSettings(device="Speakers, MME"))
    try:
        lister.names = ["Speakers, MME", "Speakers, Windows WASAPI"]
        window._engine_list_devices()
        _choose_driver(window, "wasapi-exclusive")
        assert window._engine_pending["device"] == "Speakers, Windows WASAPI"
        assert _w(window, QComboBox, "engine-device").currentData() == "Speakers, Windows WASAPI"
    finally:
        dispose_window(window, midi)


def test_default_device_survives_driver_round_trip(env):
    window, lister = env
    lister.names = ["Speakers, MME", "Speakers, Windows WASAPI"]
    window._engine_list_devices()
    _choose_driver(window, "wasapi-exclusive")
    assert window._engine_pending["device"] is None
    _choose_driver(window, "shared")
    assert window._engine_pending["device"] is None
    assert _w(window, QComboBox, "engine-device").currentText() == "Default"


def test_polyphony_spinbox_accepts_16384(env):
    window, _ = env
    spin = _w(window, QSpinBox, "engine-polyphony")
    spin.setValue(16384)
    assert spin.value() == 16384


def test_driver_fallback_shows_warning_and_updates_combo(env, monkeypatch):
    window, _ = env
    shown = []
    monkeypatch.setattr("organizer.ui.main_window.show_warning",
                        lambda parent, title, text: shown.append(text))
    _show_engine(window)
    combo = _driver_combo(window)
    combo.blockSignals(True)
    combo.setCurrentIndex(combo.findData("wasapi-exclusive"))
    combo.blockSignals(False)
    window.sound_service.driver_fallback.emit("busy")
    QApplication.processEvents()
    assert len(shown) == 1 and "busy" in shown[0]
    assert _driver_combo(window).currentData() == "shared"


# ---- profile sound options -------------------------------------------------

def _calls(monkeypatch, target, name):
    """Record the calls of ``target.name`` and pass them through."""
    calls = []
    original = getattr(target, name)

    def spy(*args):
        calls.append(args)
        return original(*args)

    monkeypatch.setattr(target, name, spy)
    return calls


def _choose(window, name, data):
    combo = _w(window, QComboBox, name)
    combo.setCurrentIndex(combo.findData(data))


def _item(combo, data):
    return combo.model().item(combo.findData(data))


def test_mode_combo_offers_all_three_modes(env):
    window, _ = env
    _show_engine(window)
    combo = _w(window, QComboBox, "engine-mode")
    assert combo.isEnabled()
    assert [combo.itemText(i) for i in range(combo.count())] == [
        "Synthesizer", "Sampler", "Off"]
    assert all(_item(combo, mode).isEnabled() for mode in ("synth", "sampler", "off"))
    assert _w(window, QComboBox, "engine-sample-bits").isEnabled()


def test_choosing_off_stops_the_engine_and_refreshes_generals(env, monkeypatch):
    window, _ = env
    _show_engine(window)
    synced = _calls(monkeypatch, window.sound_service, "sync_registry")
    refreshed = _calls(monkeypatch, window, "_refresh")
    _choose(window, "engine-mode", "off")
    assert window.organ_service.state.engine_mode == "off"
    assert len(synced) == 1
    assert (Panel.CRESCENDO, Panel.GENERALS, Panel.ENGINE, Panel.VOICES) in refreshed
    status = _w(window, QLabel, "engine-status")
    assert status.text() == "Off for this profile"
    generals = window.render_stats[Panel.GENERALS.name]
    window.tab_widget.setCurrentIndex(
        next(i for i in range(window.tab_widget.count())
             if window.tab_widget.tabText(i) == PANEL_TAB_KEYS[Panel.GENERALS]))
    assert window.render_stats[Panel.GENERALS.name] > generals
    _show_engine(window)
    _choose(window, "engine-mode", "synth")
    assert status.text() == "Stopped"


def test_stored_sampler_mode_is_shown_and_selectable(env):
    window, _ = env
    window.organ_service.set_engine_mode("sampler")
    _show_engine(window)
    window._refresh(Panel.ENGINE)
    combo = _w(window, QComboBox, "engine-mode")
    assert combo.currentData() == "sampler"
    assert _item(combo, "sampler").isEnabled()
    assert window.organ_service.state.engine_mode == "sampler"


def test_original_temperament_is_disabled_in_synth_mode(env):
    window, _ = env
    _show_engine(window)
    combo = _w(window, QComboBox, "engine-temperament")
    assert combo.isEnabled()
    assert not _item(combo, "original").isEnabled()
    assert _item(combo, "original").toolTip() == "Only for sampled voices."
    assert _item(combo, "vallotti").isEnabled()
    _choose(window, "engine-mode", "off")
    assert _item(combo, "original").isEnabled()
    assert not _item(combo, "original").toolTip()


def test_mode_change_replaces_an_unselectable_temperament(env, monkeypatch):
    window, _ = env
    _show_engine(window)
    _choose(window, "engine-mode", "off")
    _choose(window, "engine-temperament", "original")
    synced = _calls(monkeypatch, window.sound_service, "sync_tuning")
    _choose(window, "engine-mode", "synth")
    state = window.organ_service.state
    assert state.temperament == "equal"
    assert _w(window, QComboBox, "engine-temperament").currentData() == "equal"
    assert synced
    window.organ_service.load_profile(window.organ_service.active_profile_id)
    assert window.organ_service.state.temperament == "equal"


def test_stored_unselectable_temperament_is_shown(env):
    window, _ = env
    window.organ_service.set_tuning(440.0, "original")
    _show_engine(window)
    window._refresh(Panel.ENGINE)
    assert _w(window, QComboBox, "engine-temperament").currentData() == "original"
    assert window.organ_service.state.temperament == "original"


def test_temperament_change_applies_immediately(env, monkeypatch):
    window, _ = env
    _show_engine(window)
    synced = _calls(monkeypatch, window.sound_service, "sync_tuning")
    _choose(window, "engine-temperament", "vallotti")
    assert window.organ_service.state.temperament == "vallotti"
    assert synced


def test_tuning_edits_are_debounced(env, monkeypatch):
    window, _ = env
    _show_engine(window)
    calls = _calls(monkeypatch, window.organ_service, "set_tuning")
    synced = _calls(monkeypatch, window.sound_service, "sync_tuning")
    spin = _w(window, QDoubleSpinBox, "engine-tuning")
    assert spin.isEnabled()
    for value in (441, 442, 443):
        spin.setValue(value)
    assert calls == [] and window._engine_tuning_debounce.isActive()
    window._engine_tuning_debounce.timeout.emit()
    assert calls == [(443.0, "equal")]
    assert synced
    window._engine_tuning_debounce.setInterval(1)  # the real timer too
    spin.setValue(444)
    QTest.qWait(50)
    assert calls[-1] == (444.0, "equal")


def test_pending_tuning_is_flushed_by_a_render_and_on_close(env):
    window, _ = env
    _show_engine(window)
    spin = _w(window, QDoubleSpinBox, "engine-tuning")
    spin.setValue(442)
    window._refresh(Panel.ENGINE)
    assert window.organ_service.state.tuning_a4 == spin.value() == 442
    spin.setValue(415)
    window.close()
    assert window.organ_service.state.tuning_a4 == 415


def test_profile_load_resyncs_the_controls(env):
    window, _ = env
    _show_engine(window)
    organ = window.organ_service
    spin = _w(window, QDoubleSpinBox, "engine-tuning")
    other = organ.active_profile_id
    organ.set_tuning(432.0, "vallotti")
    organ.set_engine_mode("off")
    organ.create_empty_profile("Second")
    window._render_all()
    assert spin.value() == 440
    spin.setValue(450)  # still pending: must not leak into the loaded profile
    organ.load_profile(other)
    window._render_all()
    assert (organ.state.tuning_a4, spin.value()) == (432, 432)
    assert _w(window, QComboBox, "engine-temperament").currentData() == "vallotti"
    assert _w(window, QComboBox, "engine-mode").currentData() == "off"


def test_swell_slider_sends_modulation(env, monkeypatch):
    window, _ = env
    window.organ_service.add_controller("Swell", "Swell", "Device")
    window._refresh(Panel.CONTROLLERS)
    window.tab_widget.setCurrentIndex(
        next(i for i in range(window.tab_widget.count())
             if window.tab_widget.tabText(i) == PANEL_TAB_KEYS[Panel.CONTROLLERS]))
    synced = _calls(monkeypatch, window.sound_service, "sync_modulation")
    swell = window.organ_service.state.swells[0]
    slider, _label = window._controller_views[swell.object_id]
    slider.setValue(40)
    assert swell.value == 40
    assert synced


# ---- reverb ------------------------------------------------------------------

def test_reverb_widgets_list_the_bank_and_defaults(env):
    window, _ = env
    combo = _w(window, QComboBox, "engine-reverb")
    assert [combo.itemData(i) for i in range(combo.count())] == [
        "none", "builtin:small", "builtin:medium", "builtin:large"]
    assert [combo.itemText(i) for i in range(combo.count())] == [
        "None", "Small", "Medium", "Large"]
    dry = _w(window, QSlider, "engine-reverb-dry")
    room = _w(window, QSlider, "engine-reverb-room")
    assert (dry.minimum(), dry.maximum(), dry.value()) == (0, 100, 100)
    assert (room.minimum(), room.maximum(), room.value()) == (0, 100, 35)
    assert _w(window, QLabel, "engine-reverb-room-label").text() == "35%"


def test_choosing_a_reverb_saves_and_syncs(env, monkeypatch):
    window, _ = env
    _show_engine(window)
    synced = _calls(monkeypatch, window.sound_service, "sync_reverb")
    _choose(window, "engine-reverb", "builtin:large")
    state = window.organ_service.state
    assert (state.reverb_id, state.reverb_dry, state.reverb_room) == ("builtin:large", 100, 35)
    assert synced


def test_reverb_sliders_apply_when_not_dragged(env, monkeypatch):
    window, _ = env
    _show_engine(window)
    synced = _calls(monkeypatch, window.sound_service, "sync_reverb")
    _w(window, QSlider, "engine-reverb-room").setValue(60)
    _w(window, QSlider, "engine-reverb-dry").setValue(70)
    state = window.organ_service.state
    assert (state.reverb_dry, state.reverb_room) == (70, 60)
    assert len(synced) == 2
    assert _w(window, QLabel, "engine-reverb-room-label").text() == "60%"


def test_drag_applies_on_release_only(env, monkeypatch):
    window, _ = env
    _show_engine(window)
    room = _w(window, QSlider, "engine-reverb-room")
    synced = _calls(monkeypatch, window.sound_service, "sync_reverb")
    room.setSliderDown(True)
    room.setValue(80)
    assert window.organ_service.state.reverb_room == 35 and synced == []
    room.setSliderDown(False)
    room.sliderReleased.emit()
    assert window.organ_service.state.reverb_room == 80 and synced


def test_widgets_follow_the_profile(env):
    window, _ = env
    window.organ_service.set_reverb("builtin:medium", 40, 90)
    _show_engine(window)
    window._refresh(Panel.ENGINE)
    assert _w(window, QComboBox, "engine-reverb").currentData() == "builtin:medium"
    assert _w(window, QSlider, "engine-reverb-dry").value() == 40
    assert _w(window, QSlider, "engine-reverb-room").value() == 90


def test_a_room_missing_from_the_bank_shows_none_with_a_message(env):
    window, _ = env
    window.organ_service.set_reverb("library:gone", 100, 35)
    _show_engine(window)
    window._refresh(Panel.ENGINE)
    combo = _w(window, QComboBox, "engine-reverb")
    assert combo.currentData() == "none"
    assert "library:gone" in window.statusBar().currentMessage()
    assert window.organ_service.state.reverb_id == "library:gone"  # kept, not destroyed


def test_library_reverbs_appear_in_the_dropdown(env, tmp_path):
    import numpy as np
    from tests.voicelib.builders import write_wav
    from voicelib.reverbs import ReverbLibrary
    window, _ = env
    window.sound_service._sampler_preferences = lambda: (tmp_path / "lib", 75)
    _show_engine(window)
    combo = _w(window, QComboBox, "engine-reverb")
    assert combo.findData("library:cellar") < 0
    wav = write_wav(tmp_path / "c.wav", (np.arange(4800) % 9 / 20).tolist())
    ReverbLibrary(tmp_path / "lib").import_wav(wav, "Cellar")
    window._library_reverbs_changed()
    assert combo.findData("library:cellar") == 4
    assert combo.itemText(4) == "Cellar"
    window.organ_service.set_reverb("library:cellar", 100, 35)
    window._refresh(Panel.ENGINE)
    assert combo.currentData() == "library:cellar"


def test_pedal_slider_previews_while_dragged_and_saves_on_release(env, monkeypatch):
    window, _ = env
    _show_engine(window)
    saved = _spy(window, monkeypatch)
    previewed = []
    monkeypatch.setattr(window.sound_service, "preview_settings", previewed.append)
    slider = _w(window, QSlider, "engine-pedal-volume")
    assert (slider.minimum(), slider.maximum(), slider.value()) == (-24, 24, 0)
    slider.setSliderDown(True)
    slider.setValue(-12)
    assert saved == [] and previewed[-1].pedal_volume_db == -6.0
    assert _w(window, QLabel, "engine-pedal-volume-value").text() == "-6.0 dB"
    slider.setSliderDown(False)          # emits sliderReleased
    assert [s.pedal_volume_db for s in saved] == [-6.0]


def test_high_notes_slider_applies_on_release(env, monkeypatch):
    window, _ = env
    _show_engine(window)
    saved = _spy(window, monkeypatch)
    previewed = []
    monkeypatch.setattr(window.sound_service, "preview_settings", previewed.append)
    slider = _w(window, QSlider, "engine-high-notes")
    assert (slider.minimum(), slider.maximum(), slider.value()) == (0, 60, 20)
    slider.setSliderDown(True)
    slider.setValue(35)
    assert saved == [] and previewed == []
    slider.setSliderDown(False)
    assert [s.high_note_db for s in saved] == [3.5]


def test_treble_sliders_preview_and_save_on_release(env, monkeypatch):
    window, _ = env
    _show_engine(window)
    saved = _spy(window, monkeypatch)
    previewed = []
    monkeypatch.setattr(window.sound_service, "preview_settings", previewed.append)
    hz = _w(window, QSlider, "engine-treble-hz")
    cut = _w(window, QSlider, "engine-treble-cut")
    assert (hz.minimum(), hz.maximum(), cut.minimum(), cut.maximum()) == (0, 100, 0, 36)
    cut.setSliderDown(True)
    cut.setValue(18)
    assert saved == [] and previewed[-1].treble_cut_db == 9.0
    cut.setSliderDown(False)
    hz.setSliderDown(True)
    hz.setValue(100)
    assert previewed[-1].treble_hz == 10000
    hz.setSliderDown(False)
    assert (saved[-1].treble_cut_db, saved[-1].treble_hz) == (9.0, 10000)


def _watches(window, monkeypatch):
    sent = []
    real = window.sound_service.watch_analysis
    monkeypatch.setattr(window.sound_service, "watch_analysis",
                        lambda on, wet: (sent.append((on, wet)), real(on, wet)))
    return sent


def test_analysis_is_watched_only_while_the_tab_is_visible(env, monkeypatch):
    window, _ = env
    window.show()
    sent = _watches(window, monkeypatch)
    _show_engine(window)
    assert sent[-1] == (True, False)
    _w(window, QCheckBox, "engine-spectrum-wet").setChecked(True)
    assert sent[-1] == (True, True)
    window.tab_widget.setCurrentIndex(0)
    assert sent[-1] == (False, True)


def test_analysis_reaches_the_view_and_the_meter(env):
    window, _ = env
    window.show()
    _show_engine(window)
    window.sound_service.analysis.emit(Analysis((-20.0,) * 96, (), 0.5, 1.0))
    assert window.engine_spectrum.lines() == ("dry",)
    assert window.engine_meter.levels()[1] == 0.0
    window.sound_service.status_changed.emit("off")
    assert window.engine_spectrum.lines() == ()
    assert window.engine_meter.levels() == (-60.0, -60.0)


def test_filter_curve_follows_the_sliders(env):
    window, _ = env
    _show_engine(window)
    _w(window, QSlider, "engine-treble-cut").setValue(36)
    assert window.engine_spectrum.curve()[-1] < -12
    _w(window, QSlider, "engine-treble-cut").setValue(0)
    assert set(window.engine_spectrum.curve()) == {0.0}


def test_master_slider_is_in_decibels(env, monkeypatch):
    window, _ = env
    saved = _spy(window, monkeypatch)
    _show_engine(window)
    volume = _w(window, QSlider, "engine-volume")
    assert (volume.minimum(), volume.maximum(), volume.value()) == (-120, 0, -4)  # 0.8
    assert window.engine_volume_label.text() == "-2.0 dB"
    assert all(s.master_volume == 0.8 for s in saved)
    volume.setValue(-120)
    assert saved[-1].master_volume == 0.0
    assert window.engine_volume_label.text() == "Mute"


def test_auto_volume_button_toggles_and_refreshes_the_slider(env, monkeypatch):
    window, _lister = env
    button = _w(window, QPushButton, "engine-auto-volume")
    service = window.sound_service
    monkeypatch.setattr(service, "start_auto_volume", lambda: True)
    button.click()
    assert button.text() == "Stop measuring"
    service.auto_volume_finished.emit(None)
    assert button.text() == "Auto volume"
    assert "unchanged" in window.statusBar().currentMessage()


def test_reverb_width_slider_saves(env):
    window, _ = env
    _show_engine(window)
    slider = _w(window, QSlider, "engine-reverb-width")
    assert (slider.minimum(), slider.maximum(), slider.value()) == (0, 200, 140)
    slider.setValue(60)
    assert window.organ_service.state.reverb_width == 60
    assert _w(window, QLabel, "engine-reverb-width-label").text() == "60%"
