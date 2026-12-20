"""Benchmark MainWindow rendering with a large organ (run from repo root).

    python -m tools.dev.profile_render            # timings
    python -m tools.dev.profile_render --profile  # plus cProfile of _render_all

4 keyboards x 40 voices (160), themed, offscreen. Prints ``_render_all`` with
1/4/8/12 Crescendo stages, then realistic actions at 12 stages (best of
``REPEATS``, each on the tab the user would be on): add/remove a Crescendo
stage (11 <-> 12), rename a keyboard, change a keyboard's device,
``_render_all`` with the Console current, and tab switches.
"""
import cProfile
import os
import pathlib
import pstats
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

from PySide6.QtWidgets import QApplication  # noqa: E402

import organizer.ui.panels.crescendo_panel as crescendo_panel  # noqa: E402
import organizer.ui.panels.keyboards_panel as keyboards_panel  # noqa: E402
from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.ui.main_window import MainWindow  # noqa: E402
from organizer.ui.render_scope import PANEL_TAB_KEYS, Panel  # noqa: E402
from organizer.ui.theming.bootstrap import install_theme  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402

REPEATS = 3
STAGES = 12


def main() -> None:
    profile = "--profile" in sys.argv
    app = QApplication.instance() or QApplication([])
    install_theme(app)
    tmp = pathlib.Path(tempfile.mkdtemp())
    organ = OrganService(tmp / "organizer.json")
    midi = MidiService(organ, rtmidi_module=FakeRtMidi(["Device", "ORGANizer-Input", "ORGANizer-Output"]))
    organ.create_empty_profile("Prof")
    for name in ["Great", "Swell", "Choir", "Positive"]:
        kb = organ.add_keyboard(name, "Manual", name.lower())
        for i in range(40):
            organ.add_voice(kb.object_id, f"Voice {i} 8")
    organ.add_controller("Crescendo", "Crescendo", "great", 12)
    organ.create_crescendo_config("C")
    window = MainWindow(organ, midi)
    window._message_timer.stop()
    # A modal error dialog would block the offscreen run: print instead.
    window._show_error = lambda message: print("error:", message, flush=True)
    window._render_all()
    app.processEvents()
    print("voices", len(organ.state.voices), "couplers", len(organ.state.couplers))

    def run(fn) -> float:
        start = time.perf_counter()
        fn()
        app.processEvents()
        return (time.perf_counter() - start) * 1000

    def timed(label: str, fn) -> None:
        print(f"{label}: {run(fn):.0f} ms", flush=True)

    def best(label: str, fn, before=None) -> None:
        times = []
        for _ in range(REPEATS):
            if before is not None:
                before()
                app.processEvents()
            times.append(run(fn))
        print(f"{label}: {min(times):.0f} ms (best of {REPEATS})", flush=True)

    def show(tab_key: str) -> None:
        if tab_key == "Console":
            window.tab_widget.setCurrentWidget(window.console_page)
            return
        for index in range(window.tab_widget.count()):
            if window.tab_widget.tabText(index) == tab_key:
                window.tab_widget.setCurrentIndex(index)
                return
        raise KeyError(tab_key)

    # ``_render_all`` as the stage count grows (comparable with the baseline
    # in commit 0a3161c, which measured the same on the first tab).
    timed("full render (no stages)", window._render_all)
    prof = cProfile.Profile()
    for n in range(1, STAGES + 1):
        organ.add_crescendo_stage()
        if n in (1, 4, 8, 12):
            if profile:
                prof.enable()
            timed(f"render with {n} stages", window._render_all)
            if profile:
                prof.disable()

    # Realistic actions at 12 stages (stage 0 is the "off" stage).
    full = len(organ.state.crescendo_stages)
    crescendo_panel.confirm_delete = lambda *_a, **_k: True
    show(PANEL_TAB_KEYS[Panel.CRESCENDO])
    app.processEvents()
    stage_ids: list[str] = []

    def drop_last_stage() -> None:
        organ.remove_crescendo_stage(organ.state.crescendo_stages[-1].stage_id)
        window._render_all()

    best("add stage 11->12 (Crescendo tab)", window._add_crescendo_stage,
         before=drop_last_stage)

    def remember_last_stage() -> None:
        while len(organ.state.crescendo_stages) < full:
            organ.add_crescendo_stage()
        window._render_all()
        stage_ids.append(organ.state.crescendo_stages[-1].stage_id)

    best("remove stage 12->11 (Crescendo tab)",
         lambda: window._remove_crescendo_stage(stage_ids[-1]),
         before=remember_last_stage)
    while len(organ.state.crescendo_stages) < full:
        organ.add_crescendo_stage()
    window._render_all()

    show(PANEL_TAB_KEYS[Panel.KEYBOARDS])
    app.processEvents()
    keyboard = organ.state.keyboards[0]
    names = iter(f"Great {i}" for i in range(1000))
    keyboards_panel.ask_text = lambda *_a, **_k: (next(names), True)
    best("rename keyboard (Keyboards tab)",
         lambda: window._rename_keyboard(keyboard))
    # Move the Swell keyboard to a new device. Its old device keeps its
    # logical channel reserved in the running driver, so each move also takes
    # a free channel (5, 6, 7; 1-4 belong to the keyboards).
    swell = organ.state.keyboards[1]
    moves = iter((f"device-{i}", 5 + i) for i in range(REPEATS))
    best("change keyboard device (Keyboards tab)",
         lambda: window._assign_keyboard(swell, *next(moves)))

    show("Console")
    app.processEvents()
    best("_render_all (Console tab)", window._render_all)

    # Tab switches: leaving the Console after _render_all there catches up
    # every panel; a clean switch renders nothing; a switch onto a tab with
    # one dirty panel renders only that panel.
    best("switch Console -> Registers (after _render_all on Console)",
         lambda: show(PANEL_TAB_KEYS[Panel.VOICES]),
         before=lambda: (show("Console"), window._render_all()))
    best("switch Registers -> Keyboards (clean)",
         lambda: show(PANEL_TAB_KEYS[Panel.KEYBOARDS]),
         before=lambda: show(PANEL_TAB_KEYS[Panel.VOICES]))
    best("switch Keyboards -> Crescendo (after keyboard rename)",
         lambda: show(PANEL_TAB_KEYS[Panel.CRESCENDO]),
         before=lambda: (
             show(PANEL_TAB_KEYS[Panel.KEYBOARDS]),
             window._rename_keyboard(keyboard),
         ))
    best("switch Keyboards -> Console",
         lambda: show("Console"),
         before=lambda: show(PANEL_TAB_KEYS[Panel.KEYBOARDS]))

    if profile:
        pstats.Stats(prof).sort_stats("tottime").print_stats(14)
    sys.stdout.flush()
    window.close()
    midi.shutdown()
    os._exit(0)


if __name__ == "__main__":
    main()
