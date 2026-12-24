"""The suite never reads or writes the developer's own home folder."""
import os
import subprocess
import sys
from pathlib import Path

from organizer.ui.theming import settings as ui_settings
from sound import settings as sound_settings
from voicelib import library
from voicelib.archives.extract import temp_base

ROOT = Path(__file__).resolve().parents[1]
CONSOLE_TESTS = tuple(f"tests/test_console_tab.py::{name}" for name in (
    "test_switch_tiles_keep_30x30_whatever_the_grid_size",
    "test_coupler_grid_uses_plan_columns",
    "test_toggle_widths_never_below_90_and_fit_all_general_lamps"))
WRITER = "tests/test_home_isolation.py::test_default_paths_are_in_a_test_home"


def test_default_paths_are_in_a_test_home():
    home = Path(os.environ["ORGANIZER_TEST_HOME"])
    for path in (Path.home(), ui_settings.default_settings_path(),
                 sound_settings.default_settings_path(),
                 library.default_library_root(), temp_base(create=False)):
        assert path.is_relative_to(home), path
    # A fresh home for every test, so this write reaches no other one.
    assert not ui_settings.default_settings_path().exists()
    ui_settings.UiSettings().save_theme("midnight")
    assert ui_settings.default_settings_path().is_file()


def test_the_callers_settings_neither_affect_the_suite_nor_change(tmp_path):
    home = tmp_path / "real home"
    local = home / "AppData" / "Local"
    planted = home / ".organizer" / "ui-settings.json"
    planted.parent.mkdir(parents=True)
    local.mkdir(parents=True)
    text = '{"theme": "midnight", "register_button_size": "compact"}'
    planted.write_text(text, encoding="utf-8")
    before = sorted(home.rglob("*"))
    env = dict(os.environ, USERPROFILE=str(home), HOME=str(home),
               LOCALAPPDATA=str(local), QT_QPA_PLATFORM="offscreen")
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         WRITER, *CONSOLE_TESTS],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr
    assert planted.read_text(encoding="utf-8") == text
    assert sorted(home.rglob("*")) == before
