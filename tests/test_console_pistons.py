"""Console: fixed pistons after HR, GC above the couplers, RV by the cancellers."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QGroupBox, QPushButton, QWidget  # noqa: E402

from organizer.models import PISTONS, VoiceType  # noqa: E402
from organizer.ui.widgets.console_toggle import GroupSwitchTile  # noqa: E402
from tests.test_console_tab import close, make_window  # noqa: E402


@pytest.fixture
def env(tmp_path):
    def populate(organ):
        great = organ.add_keyboard("Great", "Manual", "great")
        organ.add_keyboard("Swell", "Manual", "swell")
        organ.add_voice(great.object_id, "Principal", VoiceType.PRINCIPAL, "8")
        organ.create_general("Full")

    window, organ, midi = make_window(tmp_path, populate)
    window.resize(1500, 900)
    window.tab_widget.setCurrentWidget(window.console_page)
    window._console_build()
    window.show()
    QTest.qWait(50)
    yield window, organ, midi
    close(window, midi)


def _find(root, name, kind=QPushButton):
    return root.findChildren(kind, name)[-1]


def _x(widget, box) -> int:
    return widget.mapTo(box, widget.rect().topLeft()).x()


def _piston(root, name):
    return _find(root, f"console-piston-{name}")


def test_pistons_stand_between_hr_and_the_generals(env):
    window, _, _ = env
    box = _find(window, "console-generals", QGroupBox)
    names = ["console-general-hr", *(f"console-piston-{p}" for p in PISTONS),
             "console-general-0"]
    buttons = [_find(window, name) for name in names]
    xs = [_x(button, box) for button in buttons]
    assert xs == sorted(xs)
    assert [b.text() for b in buttons[1:-1]] == [p.upper() for p in PISTONS]
    assert all(b.isCheckable() for b in buttons[1:-1])


def test_a_piston_lights_only_itself_and_hr_releases_it(env):
    window, organ, _ = env
    _piston(window, "tt").click()
    assert organ.active_piston == "tt"
    assert _piston(window, "tt").isChecked()
    assert not _find(window, "console-general-hr").isChecked()
    assert not _find(window, "console-general-0").isChecked()
    voice_toggles = next(iter(window._console_voice_toggles.values()))
    assert not any(t.isChecked() for t in voice_toggles)
    _find(window, "console-general-hr").click()
    assert organ.active_piston is None
    assert not _piston(window, "tt").isChecked()


def test_gc_toggles_without_lighting_the_couplers(env):
    window, organ, _ = env
    gc = _find(window, "console-general-coupler")
    assert gc.text() == "GC" and gc.isCheckable()
    before = {key: [t.isChecked() for t in toggles]
              for key, toggles in window._console_coupler_toggles.items()}
    gc.click()
    assert organ.general_coupler_on and gc.isChecked()
    assert {key: [t.isChecked() for t in toggles]
            for key, toggles in window._console_coupler_toggles.items()} == before
    gc.click()
    assert not organ.general_coupler_on and not gc.isChecked()


def test_rv_stands_apart_at_the_end_of_the_canceller_row(env, monkeypatch):
    window, organ, midi = env
    row = _find(window, "console-cancelers-general-row", QWidget)
    rv = _find(window, "console-random", GroupSwitchTile)
    octaves = _find(window, "console-canceler-general-octaves", GroupSwitchTile)
    assert rv.text() == "RV" and rv.toolTip() == "Random voices"
    assert not rv.isCheckable()
    assert _x(rv, row) - (_x(octaves, row) + octaves.width()) > 30
    assert _x(rv, row) + rv.width() == row.width()
    calls, pulses = [], []
    monkeypatch.setattr(organ, "random_registration", lambda: calls.append(1))
    monkeypatch.setattr(midi, "pulse_control_output", pulses.append)
    rv.click()
    assert calls == [1] and pulses == ['random:[]']


def test_the_second_console_shows_the_same_states(env):
    window, _, _ = env
    window._set_second_console(True)
    view = window.second_console.view
    QTest.qWait(50)
    _piston(window, "ff").click()
    assert _piston(view, "ff").isChecked()
    _find(window, "console-general-coupler").click()
    both = [r for r in (window, view)
            if r.findChildren(QPushButton, "console-general-coupler")]
    assert all(_find(r, "console-general-coupler").isChecked() for r in both)


def test_a_narrow_console_keeps_every_piston_inside(env):
    window, _, _ = env
    window.resize(900, 800)
    QTest.qWait(50)
    box = _find(window, "console-generals", QGroupBox)
    for name in PISTONS:
        button = _piston(window, name)
        assert 0 <= _x(button, box)
        assert _x(button, box) + button.width() <= box.width()
