"""Register button size presets and the setting that stores the choice."""
import json

from organizer.ui.console_sizes import ButtonSize, largest_font_px, size_spec
from organizer.ui.theming.settings import UiSettings


def test_size_specs():
    compact = size_spec(ButtonSize.COMPACT)
    medium = size_spec(ButtonSize.MEDIUM)
    large = size_spec(ButtonSize.LARGE)
    assert (compact.width, compact.height, compact.scalable, compact.dot_lamps) == (
        45, 45, False, True
    )
    assert (medium.width, medium.height, medium.scalable, medium.dot_lamps) == (
        90, 60, True, False
    )
    assert (large.width, large.height, large.scalable, large.dot_lamps) == (
        90, 90, False, False
    )


def test_largest_font_px():
    assert largest_font_px(lambda px: px <= 13) == 13
    assert largest_font_px(lambda px: False) == 6
    assert largest_font_px(lambda px: True) == 24


def test_old_settings_file_defaults_to_medium(tmp_path):
    path = tmp_path / "ui-settings.json"
    path.write_text(json.dumps({"theme": "light"}), encoding="utf-8")
    settings = UiSettings(path)
    assert settings.theme == "light"
    assert settings.register_button_size is ButtonSize.MEDIUM


def test_saving_size_keeps_theme_and_back(tmp_path):
    path = tmp_path / "ui-settings.json"
    settings = UiSettings(path)
    settings.save_theme("light")
    settings.save_register_button_size(ButtonSize.COMPACT)
    reloaded = UiSettings(path)
    assert reloaded.theme == "light"
    assert reloaded.register_button_size is ButtonSize.COMPACT
    reloaded.save_theme("midnight")
    again = UiSettings(path)
    assert again.theme == "midnight"
    assert again.register_button_size is ButtonSize.COMPACT


def test_invalid_size_value_falls_back_to_medium(tmp_path):
    path = tmp_path / "ui-settings.json"
    path.write_text(
        json.dumps({"theme": "light", "register_button_size": "huge"}),
        encoding="utf-8",
    )
    assert UiSettings(path).register_button_size is ButtonSize.MEDIUM
