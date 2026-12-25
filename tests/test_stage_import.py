"""Every edition, staged, imports all it ships, opens its window and checks itself."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import edition
from organizer import selftest
from sound import native
from tools import editions, stage

ROOT = Path(__file__).resolve().parent.parent
EDITIONS = editions.load()
FULL = EDITIONS["full"]
COMBINATIONS = {
    **EDITIONS,
    "no-synth": editions.override(FULL, no_synth=True),
    "no-sampler": editions.override(FULL, no_sampler=True),
    "no-voice-params": editions.override(FULL, no_voice_params=True),
    "no-fit": editions.override(FULL, no_fit=True),
    "controller-only": editions.override(FULL, no_synth=True, no_sampler=True),
}

# Runs inside the staged copy; argv[1] is the fake MIDI backend of the tests.
_USE_THE_EDITION = """
import importlib, importlib.util, sys, tempfile
from pathlib import Path

import edition
copy = Path.cwd()
assert Path(edition.__file__).resolve().is_relative_to(copy), edition.__file__

# everything that ships must import
for package in ("edition", "midi", "organizer", "sound", "voicelib"):
    for path in sorted((copy / package).rglob("*.py")):
        name = ".".join(path.relative_to(copy).with_suffix("").parts)
        importlib.import_module(name.removesuffix(".__init__"))

from organizer import selftest
selftest._check_excluded([n for n in edition.EXCLUDED
                          if n.split(".")[0] in ("sound", "voicelib", "organizer")])

spec = importlib.util.spec_from_file_location("fakes", sys.argv[1])
fakes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fakes)

from PySide6.QtWidgets import QApplication
app = QApplication([])
from organizer import main
from organizer.models import VoiceType
from organizer.services import templates
from organizer.services.midi_service import MidiService
from organizer.services.organ_service import OrganService
from organizer.ui.main_window import MainWindow
from organizer.ui.dialogs.preferences_dialog import PreferencesDialog
from organizer.ui.theming.manager import current_theme_manager

organ = OrganService()
midi = MidiService(organ, rtmidi_module=fakes.FakeRtMidi(
    ["ORGANizer-Input", "ORGANizer-Output"]))
window = MainWindow(organ, midi, device_lister=lambda: [])
window.show()
template = templates.load_templates()[0]
assert window._create_from_plan(template.name, template.plan(), "Template")
voice = next(iter(organ.state.voices.values()))
for mode in ("synth", "sampler", "off"):
    organ.state.engine_mode = mode
    window._voice_menu_actions(voice)
    window.sound_service.sync_registry()
    window._render_all()
    for index in range(window.tab_widget.count()):
        window.tab_widget.setCurrentIndex(index)
        app.processEvents()
if edition.sound():
    from organizer.ui.dialogs.library_dialog import LibraryDialog
    LibraryDialog(Path(tempfile.mkdtemp()), organ.profile_store.directory).reload()
PreferencesDialog(current_theme_manager(), window._ui_settings_or_default(), window).accept()
window.close()
print("ok")
"""


@pytest.mark.parametrize("name", list(COMBINATIONS))
def test_edition_imports_and_opens(name, tmp_path):
    copy = stage.stage(COMBINATIONS[name], tmp_path / "stage")
    env = {**os.environ, "PYTHONPATH": str(copy), "QT_QPA_PLATFORM": "offscreen",
           "ORGANIZER_DISABLE_SOUND": "1"}
    result = subprocess.run(
        [sys.executable, "-c", _USE_THE_EDITION, str(ROOT / "tests" / "fakes.py")],
        cwd=copy, env=env, capture_output=True, text=True, timeout=180)
    assert result.returncode == 0, result.stderr[-3000:]
    assert "ok" in result.stdout


def test_selftest_reports_excluded_modules(monkeypatch):
    monkeypatch.setattr(edition, "EXCLUDED", ("no_such_module", "no_such.package"))
    assert selftest._outcome(selftest._check_excluded)["ok"]
    monkeypatch.setattr(edition, "EXCLUDED", ("no_such_module", "json.decoder"))
    outcome = selftest._outcome(selftest._check_excluded)
    assert not outcome["ok"] and "json.decoder" in outcome["detail"]


def test_stage_records_what_it_left_out(tmp_path):
    copy = stage.stage(COMBINATIONS["controller-only"], tmp_path / "stage")
    values: dict = {}
    exec((copy / "edition" / "__init__.py").read_text("utf-8"), values)
    assert {"numpy", "sounddevice", "organ_engine", "sound.core",
            "organizer.ui.sound_part"} <= set(values["EXCLUDED"])
    assert "sound.settings" not in values["EXCLUDED"]
    assert edition.EXCLUDED == ()


def test_report_of_a_controller_only_package_skips_what_is_not_there(monkeypatch, tmp_path):
    for name in ("SYNTH", "SAMPLER", "VOICE_PARAMS", "FIT"):
        monkeypatch.setattr(edition, name, False)
    monkeypatch.setattr(edition, "NAME", "full-custom")
    report = tmp_path / "report.json"
    assert selftest.run(report, tmp_path, tmp_path) == 0
    results = json.loads(report.read_text("utf-8"))
    assert results["edition"]["name"] == "full-custom"
    assert results["edition"]["capabilities"] == {
        "synth": False, "sampler": False, "voice_params": False, "fit": False}
    for key in ("sound", "import", "limits"):
        assert results[key] == {"ok": True, "detail": "not in this edition"}
    assert results["excluded"]["ok"]


def _engine():
    try:
        return native.load_native()
    except native.NativeEngineUnavailable as exc:
        if "could not be imported" in str(exc):
            pytest.skip("native engine not built")
        raise


def test_engine_limits_are_checked_against_the_edition(monkeypatch):
    _engine()
    assert selftest._outcome(selftest._check_limits)["ok"]
    monkeypatch.setattr(edition, "MAX_VOICES", 32)  # not what the engine was built for
    assert not selftest._outcome(selftest._check_limits)["ok"]
