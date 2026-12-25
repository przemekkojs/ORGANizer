"""The interface follows the edition: sampler, voice library, controller-only."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QAction  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QCheckBox, QListWidget, QPushButton, QSpinBox, QTreeWidget, QWidget)

import edition  # noqa: E402
from organizer.services.host_default import resolve_external_host  # noqa: E402
from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.ui.dialogs.import_preview_dialog import ImportPreviewDialog  # noqa: E402
from organizer.ui.dialogs.library_dialog import LibraryDialog  # noqa: E402
from organizer.ui.dialogs.preferences_dialog import PreferencesDialog  # noqa: E402
from organizer.ui.main_window import MainWindow  # noqa: E402
from organizer.ui.theming.manager import current_theme_manager  # noqa: E402
from organizer.ui.theming.settings import UiSettings  # noqa: E402
from tests.blocked_imports import run  # noqa: E402
from tests.fakes import FakeRtMidi, qt_app  # noqa: E402
from tests.qt_support import dispose_window  # noqa: E402
from tests.test_import_preview_dialog import FakeSession  # noqa: E402
from tests.test_import_rules import row, summary  # noqa: E402


def _off(monkeypatch, *names):
    for name in names:
        monkeypatch.setattr(edition, name, False)


def _window(tmp_path, ui_settings=None):
    qt_app()
    organ = OrganService(tmp_path / "organizer.json")
    organ.create_empty_profile("P")
    midi = MidiService(organ, rtmidi_module=FakeRtMidi(
        ["ORGANizer-Input", "ORGANizer-Output"]))
    window = MainWindow(organ, midi, device_lister=lambda: [],
                        ui_settings=ui_settings)
    window._message_timer.stop()
    return window


def _named(widget, name):
    return widget.findChild(QWidget, name)


def _library_action(window):
    return [a for a in window.findChildren(QAction) if a.text() == "Sample library..."]


def test_full_edition_offers_everything(tmp_path):
    window = _window(tmp_path)
    try:
        assert not window.create_from_samples_button.isHidden()
        assert not window.import_library_button.isHidden()
        assert _named(window, "engine-load-samples") is not None
        assert _library_action(window)
    finally:
        dispose_window(window)


def test_without_a_sampler_there_is_nothing_to_load_or_play(tmp_path, monkeypatch):
    _off(monkeypatch, "SAMPLER")
    window = _window(tmp_path)
    try:
        assert window.create_from_samples_button.isHidden()
        assert not window.import_library_button.isHidden()  # Fit reads the library
        assert _named(window, "engine-load-samples") is None
        assert _named(window, "engine-sample-bits") is None
        window.organ_service.state.engine_mode = "synth"
        voice = window.organ_service.add_voice(
            window.organ_service.add_keyboard("Great", "Manual", "").object_id,
            "Principal", "principal")
        actions = window._voice_menu_actions(voice)
        assert "Sample voice..." not in actions and "Noise role" not in actions
        window._render_all()
    finally:
        dispose_window(window)


def _dialog(tmp_path):
    qt_app()
    return LibraryDialog(tmp_path / "library", tmp_path / "profiles")


def _texts(dialog):
    return [button.text() for button in dialog.findChildren(QPushButton)]


@pytest.mark.parametrize("off, tree, compass", [
    ((), True, True),
    (("SAMPLER",), True, False),
    (("SAMPLER", "FIT"), False, False),
])
def test_library_dialog_offers_what_works(tmp_path, monkeypatch, off, tree, compass):
    _off(monkeypatch, *off)
    dialog = _dialog(tmp_path)
    try:
        assert (dialog.findChild(QTreeWidget, "library-imports") is not None) is tree
        assert ("Delete import..." in _texts(dialog)) is tree
        assert ("Extend compass..." in _texts(dialog)) is compass
        assert dialog.findChild(QListWidget, "library-reverbs") is not None
        assert dialog.findChild(QPushButton, "library-add-reverb") is not None
        dialog.reload()
    finally:
        dialog.deleteLater()


def test_controller_only_has_no_sound_in_the_window(tmp_path, monkeypatch):
    _off(monkeypatch, "SYNTH", "SAMPLER", "VOICE_PARAMS", "FIT")
    settings = UiSettings(tmp_path / "ui-settings.json")
    settings.save_external_host(False)  # chosen in an edition with sound
    window = _window(tmp_path, ui_settings=settings)
    try:
        tabs = [window.tab_widget.tabText(i) for i in range(window.tab_widget.count())]
        assert "Engine" not in tabs
        assert _named(window, "engine-mode") is None
        assert not _library_action(window)
        meters = window.findChild(QWidget, "resource-meters")
        assert set(meters.readings) == {"RAM", "CPU"}
        assert meters.tooltip_at(10_000) is None
        meters.place(2000, 0, 2000)
        meters.grab()  # paints without the sound bars
        assert window.midi_service.driver.host_enabled
        window.tab_widget.setCurrentWidget(window.console_page)
        assert _named(window, "console-record-midi") is not None
        assert _named(window, "console-record-audio") is None  # nothing to record
        assert settings.use_external_host is False  # kept for the next edition
        window._render_all()
    finally:
        dispose_window(window)


@pytest.mark.parametrize("sound", [True, False])
def test_the_external_program_cannot_be_turned_off_without_sound(
        tmp_path, monkeypatch, sound):
    if not sound:
        _off(monkeypatch, "SYNTH", "SAMPLER", "VOICE_PARAMS", "FIT")
    qt_app()
    settings = UiSettings(tmp_path / "ui-settings.json")
    settings.save_external_host(False)
    dialog = PreferencesDialog(current_theme_manager(), settings, None)
    try:
        check = dialog.findChild(QCheckBox, "preferences-external-host")
        assert check.isChecked() is (not sound)
        assert check.isEnabled() is sound
        limit = dialog.findChild(QSpinBox, "preferences-memory-limit")
        assert (limit is not None) is sound
        dialog.accept()
        assert settings.use_external_host is False
    finally:
        dialog.deleteLater()


_OPEN_EVERY_TAB = """
import os, sys, tempfile
from pathlib import Path
from PySide6.QtWidgets import QApplication
app = QApplication.instance() or QApplication([])
from organizer.services.midi_service import MidiService
from organizer.services.organ_service import OrganService
from organizer.services.sound_service import SoundService
from organizer.ui.main_window import MainWindow
from tests.fakes import FakeRtMidi

folder = Path(tempfile.mkdtemp())
organ = OrganService(folder / "organizer.json")
organ.create_empty_profile("P")
organ.state.engine_mode = "synth"  # stored by an edition with sound
midi = MidiService(organ, rtmidi_module=FakeRtMidi(
    ["ORGANizer-Input", "ORGANizer-Output"]))
spawned = []
sound = SoundService(organ, midi, process_factory=lambda s: spawned.append(s))
window = MainWindow(organ, midi, sound_service=sound)
window.show()
sound.start()
for index in range(window.tab_widget.count()):
    window.tab_widget.setCurrentIndex(index)
    app.processEvents()
assert bool(spawned) is EXPECT_ENGINE, spawned
window.close()
print("ok")
"""


def test_controller_only_opens_every_tab_without_the_sound_modules():
    out = run(_OPEN_EVERY_TAB.replace("EXPECT_ENGINE", "False"),
              ["sound.entry", "sound.devices", "sound.sample_loader", "sound.synth_part",
               "organizer.ui.sound_part", "organizer.ui.panels.import_flow",
               "organizer.services.import_session", "voicelib.worker_protocol"],
              SYNTH=False, SAMPLER=False, VOICE_PARAMS=False, FIT=False)
    assert "ok" in out


def test_lite_library_dialog_needs_only_reverbs():
    out = run("""
    import tempfile
    from pathlib import Path
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from organizer.ui.dialogs.library_dialog import LibraryDialog
    folder = Path(tempfile.mkdtemp())
    LibraryDialog(folder / "library", folder / "profiles").reload()
    print("ok")
    """, ["organizer.services.import_session", "organizer.ui.dialogs.compass_dialog",
          "organizer.ui.dialogs.import_progress_dialog", "voicelib.compass",
          "voicelib.features", "voicelib.worker_protocol", "voicelib.importer"],
              SAMPLER=False, FIT=False, VOICE_PARAMS=False)
    assert "ok" in out


def test_lite_opens_without_the_import_modules():
    out = run(_OPEN_EVERY_TAB.replace("EXPECT_ENGINE", "False").replace(
                  'organ.state.engine_mode = "synth"', 'organ.state.engine_mode = "off"'),
              ["sound.sample_loader", "sound.sampler_part", "organizer.ui.panels.import_flow",
               "organizer.services.import_session", "voicelib.worker_protocol",
               "voicelib.compass", "voicelib.importer", "voicelib.features",
               "organizer.ui.dialogs.compass_dialog"],
              SAMPLER=False, FIT=False, VOICE_PARAMS=False)
    assert "ok" in out


def test_first_start_without_sound_uses_the_program_and_saves_nothing(tmp_path, monkeypatch):
    _off(monkeypatch, "SYNTH", "SAMPLER", "VOICE_PARAMS", "FIT")
    settings = UiSettings(tmp_path / "ui-settings.json")
    assert resolve_external_host(settings, tmp_path, port_names=lambda: []) is True
    assert settings.use_external_host is None


def test_import_preview_offers_no_compass_extension_without_a_sampler(tmp_path, monkeypatch):
    _off(monkeypatch, "SAMPLER")
    qt_app()
    session = FakeSession()
    dialog = ImportPreviewDialog(
        session, summary([row(1, "Principal")]), "library", tmp_path, 16)
    try:
        assert dialog.table.isColumnHidden(7)  # "Extend compass"
        dialog.table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
        dialog.table.item(0, 0).setCheckState(Qt.CheckState.Checked)
        assert session.extended == frozenset()
        assert dialog.result_choices()[1] == frozenset()
    finally:
        dialog.deleteLater()


def test_without_a_sampler_fit_and_the_import_worker_still_load():
    out = run("""
    from organizer.ui.dialogs import fit_dialog, match_character_dialog
    import voicelib.worker, voicelib.worker_session
    made = []
    class Session:
        def __init__(self, inbox, outbox, compass_hook=None):
            made.append(compass_hook)
        def serve(self):
            pass
    voicelib.worker_session.WorkerSession = Session
    voicelib.worker.run(None, None)
    assert made == [None]
    print("ok")
    """, ["organizer.ui.dialogs.sample_voice_dialog", "organizer.ui.dialogs.compass_dialog",
          "voicelib.compass.extend", "voicelib.compass.render", "voicelib.compass.dsp",
          "sound.sample_loader", "sound.sampler_voice", "sound.sampler_part"],
              SAMPLER=False)
    assert "ok" in out
