"""Benchmark MainWindow._render_all with a large organ (run from repo root).

    python -m tools.profile_render
"""
import cProfile
import os
import pathlib
import pstats
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication  # noqa: E402

from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.ui.main_window import MainWindow  # noqa: E402
from organizer.ui.theming.bootstrap import install_theme  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402


def main() -> None:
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
    window._render_all()
    app.processEvents()
    print("voices", len(organ.state.voices), "couplers", len(organ.state.couplers))

    def timed(label: str, fn) -> None:
        start = time.perf_counter()
        fn()
        app.processEvents()
        print(f"{label}: {(time.perf_counter() - start) * 1000:.0f} ms", flush=True)

    timed("full render (no stages)", window._render_all)
    prof = cProfile.Profile()
    for n in range(1, 13):
        organ.add_crescendo_stage()
        if n in (1, 4, 8, 12):
            prof.enable()
            timed(f"render with {n} stages", window._render_all)
            prof.disable()
        else:
            timed(f"render with {n} stages", window._render_all)
    pstats.Stats(prof).sort_stats("tottime").print_stats(14)
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    main()
