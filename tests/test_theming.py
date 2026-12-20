"""Theme loading/validation, QSS generation, icons, ThemeManager, settings."""
import json
import os
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import organizer  # noqa: E402
from organizer.ui.theming.icons import IconProvider  # noqa: E402
from organizer.ui.theming.manager import ThemeManager  # noqa: E402
from organizer.ui.theming.settings import UiSettings  # noqa: E402
from organizer.ui.theming.stylesheet import build_stylesheet, theme_mapping  # noqa: E402
from organizer.ui.theming.theme import (  # noqa: E402
    REQUIRED_COLOR_ROLES,
    ThemeError,
    list_themes,
    load_theme,
)

PACKAGE = Path(organizer.__file__).parent
THEMES = PACKAGE / "themes"
STYLES = PACKAGE / "styles"
ICONS = PACKAGE / "assets" / "icons"
REQUIRED_ICONS = [
    "dialog-info", "dialog-warning", "dialog-error", "dialog-success",
    "action-confirm", "action-cancel", "action-close", "action-delete",
    "action-save", "action-retry",
]


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


@pytest.fixture
def themes_copy(tmp_path):
    target = tmp_path / "themes"
    shutil.copytree(THEMES, target)
    return target


# ---- loading / validation -------------------------------------------------

def test_builtin_themes_are_listed_and_complete():
    assert {"graphite", "light", "midnight"} <= set(list_themes(THEMES))
    for name in ("graphite", "light", "midnight"):
        theme = load_theme(THEMES, name)
        assert theme.name == name
        for role in REQUIRED_COLOR_ROLES:
            assert QColor(theme.colors[role]).isValid()
        assert theme.metrics["radius_dialog"] == 12
        assert theme.typography["family"]


COUPLER_ROLES = ("toggle_on_coupler_super", "toggle_on_coupler", "toggle_on_coupler_sub")


def test_theme_defines_coupler_roles():
    from organizer.ui.theming.theme import OPTIONAL_COLOR_ROLES
    for role in COUPLER_ROLES:
        assert role in OPTIONAL_COLOR_ROLES
    for name in ("graphite", "light", "midnight"):
        raw = json.loads((THEMES / name / "colors.json").read_text(encoding="utf-8"))
        for role in COUPLER_ROLES:
            assert role in raw, (name, role)
            assert QColor(raw[role]).isValid()


def test_octave_variants_map_to_distinct_grayscale_roles():
    from organizer.ui.widgets.console_toggle import ON_ROLES
    assert ON_ROLES["coupler-super"] == "toggle_on_coupler_super"
    assert ON_ROLES["coupler"] == "toggle_on_coupler"
    assert ON_ROLES["coupler-sub"] == "toggle_on_coupler_sub"
    for name in ("graphite", "light", "midnight"):
        colors = load_theme(THEMES, name).colors
        shades = [QColor(colors[role]) for role in COUPLER_ROLES]
        for shade in shades:
            assert shade.hslSaturationF() < 0.05, (name, shade.name())
        super_, plain, sub = (shade.lightnessF() for shade in shades)
        assert super_ > plain > sub, name


def test_graphite_matches_specified_palette():
    colors = load_theme(THEMES, "graphite").colors
    assert colors["background"].lower() == "#20201f"
    assert colors["surface"].lower() == "#292927"
    assert colors["surface_elevated"].lower() == "#353532"
    assert colors["text_primary"].lower() == "#e8e6e1"
    assert colors["text_secondary"].lower() == "#a5a39d"
    assert colors["accent"].lower() == "#b7a58b"
    assert colors["border"].lower() == "#454541"
    assert colors["error"].lower() == "#b86f6f"


def test_malformed_json_raises(themes_copy):
    (themes_copy / "light" / "colors.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(ThemeError):
        load_theme(themes_copy, "light")


def test_non_object_root_raises(themes_copy):
    (themes_copy / "light" / "metrics.json").write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(ThemeError):
        load_theme(themes_copy, "light")


def test_invalid_color_value_raises(themes_copy):
    path = themes_copy / "midnight" / "colors.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["accent"] = "not-a-color"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ThemeError):
        load_theme(themes_copy, "midnight")


def test_invalid_metric_raises(themes_copy):
    path = themes_copy / "midnight" / "metrics.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["radius_button"] = -3
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ThemeError):
        load_theme(themes_copy, "midnight")


def test_missing_theme_raises(themes_copy):
    with pytest.raises(ThemeError):
        load_theme(themes_copy, "does-not-exist")


def test_incomplete_theme_is_filled_from_baseline(themes_copy):
    baseline = load_theme(themes_copy, "graphite")
    path = themes_copy / "light" / "colors.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["error"]
    path.write_text(json.dumps(data), encoding="utf-8")
    (themes_copy / "light" / "typography.json").unlink()
    theme = load_theme(themes_copy, "light", baseline=baseline)
    assert theme.colors["error"] == baseline.colors["error"]
    assert theme.typography["family"] == baseline.typography["family"]


def test_incomplete_theme_without_baseline_raises(themes_copy):
    path = themes_copy / "light" / "colors.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["error"]
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ThemeError):
        load_theme(themes_copy, "light")


# ---- QSS generation -------------------------------------------------------

@pytest.mark.parametrize("name", ["graphite", "light", "midnight"])
def test_stylesheet_has_no_unreplaced_placeholders(name):
    theme = load_theme(THEMES, name)
    qss = build_stylesheet(STYLES, theme_mapping(theme))
    assert "{{" not in qss and "}}" not in qss
    assert theme.colors["accent"] in qss
    assert theme.colors["background"] in qss
    assert "QTabBar" in qss and "QPushButton" in qss and "QScrollBar" in qss


def test_stylesheet_covers_required_widgets():
    qss = build_stylesheet(STYLES, theme_mapping(load_theme(THEMES, "graphite")))
    for selector in (
        "QMainWindow", "QTabWidget", "QPushButton", "QCheckBox", "QRadioButton",
        "QComboBox", "QLineEdit", "QTextEdit", "QSpinBox", "QSlider",
        "QProgressBar", "QTableView", "QTreeView", "QListView", "QScrollBar",
        "QGroupBox", "QToolTip", "QMenu", "#dialog-surface",
        '[role="confirm"]', '[role="destructive"]',
    ):
        assert selector in qss, selector


def test_unknown_placeholder_raises(tmp_path):
    (tmp_path / "components").mkdir()
    (tmp_path / "main.qss").write_text("QWidget { color: {{nope}}; }", encoding="utf-8")
    with pytest.raises(ThemeError):
        build_stylesheet(tmp_path, {"background": "#000000"})


def test_missing_main_qss_raises(tmp_path):
    with pytest.raises(ThemeError):
        build_stylesheet(tmp_path, {})


def test_missing_component_file_is_skipped(tmp_path):
    (tmp_path / "components").mkdir()
    (tmp_path / "main.qss").write_text("QWidget { color: {{c}}; }", encoding="utf-8")
    assert "#123456" in build_stylesheet(tmp_path, {"c": "#123456"})


# ---- icons ----------------------------------------------------------------

@pytest.mark.parametrize("name", REQUIRED_ICONS)
def test_required_icons_are_valid_svg(name):
    path = ICONS / f"{name}.svg"
    assert path.is_file()
    root = ET.parse(path).getroot()
    assert root.tag.endswith("svg")
    assert root.attrib.get("viewBox") == "0 0 24 24"
    assert len(list(root)) >= 1
    assert "currentColor" in path.read_text(encoding="utf-8")


def test_assets_directories_exist():
    assert (PACKAGE / "assets" / "fonts" / ".gitkeep").is_file()


def test_icon_pixmap_is_rendered_and_recolored():
    _app()
    provider = IconProvider(ICONS)
    red = provider.pixmap("dialog-error", QColor("#ff0000"), 24).toImage()
    blue = provider.pixmap("dialog-error", QColor("#0000ff"), 24).toImage()
    assert not red.isNull() and red.width() >= 24

    def dominant(image):
        for x in range(image.width()):
            for y in range(image.height()):
                pixel = image.pixelColor(x, y)
                if pixel.alpha() > 200:
                    return pixel.red(), pixel.blue()
        return None

    r = dominant(red)
    b = dominant(blue)
    assert r is not None and b is not None
    assert r[0] > r[1] and b[1] > b[0]


def test_missing_icon_does_not_crash(tmp_path):
    _app()
    provider = IconProvider(tmp_path)
    pixmap = provider.pixmap("nope", QColor("#ffffff"), 24)
    assert not pixmap.isNull()
    assert pixmap.toImage().pixelColor(5, 5).alpha() == 0
    assert provider.icon("nope", QColor("#ffffff")).isNull() is False


def test_broken_svg_does_not_crash(tmp_path):
    _app()
    (tmp_path / "bad.svg").write_text("<svg", encoding="utf-8")
    assert not IconProvider(tmp_path).pixmap("bad", QColor("#fff"), 24).isNull()


# ---- ThemeManager ---------------------------------------------------------

def test_manager_defaults_to_graphite_and_applies_to_app():
    app = _app()
    manager = ThemeManager()
    assert manager.theme_name == "graphite"
    manager.apply(app)
    assert "#20201F".lower() in app.styleSheet().lower()
    assert app.font().pointSizeF() > 0


def test_manager_switches_at_runtime_and_emits_signal():
    app = _app()
    manager = ThemeManager()
    manager.apply(app)
    seen = []
    manager.theme_changed.connect(seen.append)
    graphite_qss = app.styleSheet()
    assert manager.set_theme("light") is True
    assert manager.theme_name == "light"
    assert seen == ["light"]
    assert app.styleSheet() != graphite_qss
    assert manager.color("background") == QColor(manager.theme.colors["background"])
    assert manager.set_theme("midnight") is True
    assert manager.set_theme("graphite") is True
    assert seen == ["light", "midnight", "graphite"]


def test_manager_falls_back_to_graphite_on_unknown_theme():
    app = _app()
    manager = ThemeManager()
    manager.apply(app)
    manager.set_theme("light")
    assert manager.set_theme("does-not-exist") is False
    assert manager.theme_name == "graphite"


def test_manager_falls_back_on_broken_theme(themes_copy):
    app = _app()
    (themes_copy / "light" / "colors.json").write_text("oops", encoding="utf-8")
    manager = ThemeManager(themes_dir=themes_copy)
    manager.apply(app)
    assert manager.set_theme("light") is False
    assert manager.theme_name == "graphite"
    assert app.styleSheet()


def test_manager_with_broken_graphite_does_not_crash(tmp_path):
    app = _app()
    (tmp_path / "graphite").mkdir()
    manager = ThemeManager(themes_dir=tmp_path)
    manager.apply(app)
    assert manager.set_theme("graphite") is False
    assert manager.stylesheet() == ""
    assert manager.color("accent").isValid()


def test_manager_exposes_resources():
    manager = ThemeManager()
    assert manager.icon_path("dialog-info").is_file()
    assert manager.icon_path("missing-icon") is None
    assert not manager.pixmap("dialog-info", size=20).isNull()
    assert manager.metric("radius_dialog") == 12
    assert manager.available_themes() == sorted(manager.available_themes())


# ---- settings -------------------------------------------------------------

def test_settings_roundtrip_and_corruption(tmp_path):
    path = tmp_path / "ui-settings.json"
    settings = UiSettings(path)
    assert settings.theme == "graphite"
    settings.save_theme("light")
    assert UiSettings(path).theme == "light"
    path.write_text("garbage", encoding="utf-8")
    assert UiSettings(path).theme == "graphite"
    path.write_text(json.dumps({"theme": 5}), encoding="utf-8")
    assert UiSettings(path).theme == "graphite"


def test_settings_save_failure_is_not_fatal(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    UiSettings(blocker / "ui-settings.json").save_theme("light")


# ---- combo box chevron ----------------------------------------------------

def test_stylesheet_uses_arrow_image_not_border_triangle():
    _app()
    manager = ThemeManager()
    sheet = manager.stylesheet()
    arrow = sheet.split("QComboBox::down-arrow", 1)[1].split("}", 1)[0]
    assert "image: url(" in arrow
    assert "border-top: 5px solid" not in arrow


def test_arrow_down_file_exists_and_follows_theme():
    from PySide6.QtGui import QImage

    _app()
    manager = ThemeManager()
    first = manager.arrow_down_path()
    assert first.is_file()
    manager.set_theme("light")
    second = manager.arrow_down_path()
    assert second.is_file()
    assert manager.color("text_secondary") != QColor(
        load_theme(THEMES, "graphite").colors["text_secondary"]
    )

    def dominant(path):
        image = QImage(str(path))
        assert not image.isNull()
        for y in range(image.height()):
            for x in range(image.width()):
                color = image.pixelColor(x, y)
                if color.alpha() > 200:
                    return color.name()
        raise AssertionError("no opaque pixel")

    assert dominant(first) != dominant(second)


# ---- text inset of spin boxes ---------------------------------------------

def _first_text_column(widget) -> int:
    widget.resize(200, 30)
    widget.show()
    QApplication.processEvents()
    image = widget.grab().toImage()
    background = image.pixelColor(100, 15)
    for x in range(4, 120):
        for y in range(9, 21):
            c = image.pixelColor(x, y)
            if (abs(c.red() - background.red()) + abs(c.green() - background.green())
                    + abs(c.blue() - background.blue())) > 120:
                return x
    raise AssertionError("no text pixel")


def test_spinbox_text_starts_where_combo_text_starts():
    from PySide6.QtWidgets import QComboBox

    from organizer.ui.widgets.safe_inputs import SafeDoubleSpinBox, SafeSpinBox

    app = _app()
    previous = app.styleSheet()
    manager = ThemeManager()
    manager.apply(app)
    try:
        combo = QComboBox()
        combo.addItem("Wwww")
        spin = SafeSpinBox()
        spin.setRange(0, 99999)
        spin.setValue(8888)
        double = SafeDoubleSpinBox()
        double.setRange(0, 99999)
        double.setValue(8888)
        expected = _first_text_column(combo)
        assert abs(_first_text_column(spin) - expected) <= 1
        assert abs(_first_text_column(double) - expected) <= 1
    finally:
        app.setStyleSheet(previous)


def test_every_theme_defines_row_stripe_role():
    from organizer.ui.theming.theme import OPTIONAL_COLOR_ROLES
    assert "row_stripe" in OPTIONAL_COLOR_ROLES
    for name in ("graphite", "light", "midnight"):
        raw = json.loads((THEMES / name / "colors.json").read_text(encoding="utf-8"))
        assert QColor(raw["row_stripe"]).isValid(), name
        assert raw["row_stripe"] != raw["surface"], name
        assert "stripe" in build_stylesheet(
            STYLES, theme_mapping(load_theme(THEMES, name))
        )
