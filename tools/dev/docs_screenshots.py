"""Screenshots for the user manual: every tab of the real app on a demo profile.

    python tools/dev/docs_screenshots.py [--out docs/manual/images]

The app runs with a temporary home folder, a stand-in MIDI backend and no sound
engine, so the owner's settings, devices and library are never touched.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
SIZE = (1280, 860)
CONSOLE_SIZE = (1600, 1180)  # wide: the coupler blocks share rows, the stops show


def isolate_home(folder: Path) -> None:
    """Call before anything from ``organizer`` is imported."""
    os.environ["USERPROFILE"] = os.environ["HOME"] = str(folder)
    os.environ["ORGANIZER_DISABLE_SOUND"] = "1"


def build_demo(organ, midi) -> None:
    from organizer.models.voice_types import VoiceType

    organ.create_profile("Demo organ")
    organ.set_engine_mode("synth")
    boards = []
    for name, kind, device in (("Great", "Manual", "Upper manual"),
                               ("Swell", "Manual", "Lower manual"),
                               ("Pedal", "Pedal", "Pedalboard")):
        info = midi.add_device_profile(device)
        boards.append(organ.add_keyboard(name, kind, info.device_id))
    great, swell, pedal = boards
    stops = {
        "Great": (("Principal", "8", VoiceType.PRINCIPAL), ("Bourdon", "16", VoiceType.FLUTE),
                ("Gedackt", "8", VoiceType.FLUTE), ("Gamba", "8", VoiceType.STRING),
                ("Octave", "4", VoiceType.PRINCIPAL), ("Quint", "2 2/3", VoiceType.PRINCIPAL),
                ("Mixture IV", None, VoiceType.MIXTURE), ("Trompete", "8", VoiceType.REED)),
        "Swell": (("Rohrflöte", "8", VoiceType.FLUTE), ("Salicional", "8", VoiceType.STRING),
                ("Vox Celeste", "8", VoiceType.STRING), ("Flûte harmonique", "4", VoiceType.FLUTE),
                ("Nazard", "2 2/3", VoiceType.FLUTE), ("Oboe", "8", VoiceType.REED)),
        "Pedal": (("Subbass", "16", VoiceType.FLUTE), ("Octavbass", "8", VoiceType.PRINCIPAL),
                ("Choralbass", "4", VoiceType.PRINCIPAL), ("Posaune", "16", VoiceType.REED)),
    }
    ids = {}
    for board in boards:
        for name, footage, kind in stops[board.name]:
            voice = organ.add_voice(board.object_id, name, kind, footage,
                                    anches=kind == VoiceType.REED)
            ids[name] = voice.voice_id
    for source, destination, shift in ((great, swell, 0), (great, swell, 12),
                                       (pedal, great, 0)):
        organ.set_coupler(source.object_id, destination.object_id, shift, True)
    expression = organ.add_controller("Swell", "Swell", "", 11)
    organ.set_keyboard_swell(swell.object_id, expression.object_id)
    for name, drawn in (("Plenum", ("Principal", "Octave", "Quint", "Mixture IV", "Subbass")),
                        ("Soft", ("Gedackt", "Rohrflöte", "Subbass"))):
        general = organ.create_general(name)
        for voice in drawn:
            organ.set_general_voice_state(general.general_id, ids[voice], True)
    for voices in (("Gedackt",), ("Principal",), ("Octave",), ("Quint",),
                   ("Mixture IV",), ("Trompete",)):
        stage = organ.add_crescendo_stage()
        for voice in voices:
            organ.set_crescendo_route(stage.stage_id, "voice", ids[voice], True)
    for voice in ("Principal", "Octave", "Rohrflöte", "Subbass"):
        organ.set_voice_enabled(ids[voice], True)
    pistons = midi.add_device_profile("Thumb pistons")
    organ.add_controller("Combinations", "Pistons", pistons.device_id)
    organ.save_profile()


def capture(app, window, out: Path) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    saved = []

    def shot(name: str, widget=window) -> None:
        for _ in range(20):
            app.processEvents()
        path = out / f"{name}.png"
        if not widget.grab().save(str(path)):
            raise RuntimeError(f"Could not write {path}")
        saved.append(path)

    tabs = window.tab_widget
    for index in range(tabs.count()):
        tabs.setCurrentIndex(index)
        name = tabs.tabText(index).lower()
        if name == "console":
            window.resize(*CONSOLE_SIZE)
        shot(name)
        window.resize(*SIZE)
        if name == "registers":
            for _ in range(20):
                app.processEvents()
            tabs.currentWidget().verticalScrollBar().setValue(window.voices_section.y())
            shot("registers-voices")
            voice = window.organ_service.state.voices[0]
            window._open_synth_params(voice)
            dialog = window._synth_dialogs[voice.voice_id]
            shot("voice-parameters", dialog)
            dialog.close()
    window._set_concert_mode(True)
    shot("concert")
    window._set_concert_mode(False)
    window.second_console_action.setChecked(True)
    window.second_console.resize(1280, 1040)
    shot("second-console", window.second_console)
    window.second_console_action.setChecked(False)
    return saved


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=ROOT / "docs" / "manual" / "images")
    out = parser.parse_args(argv).out.resolve()

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as home:
        isolate_home(Path(home))
        from PySide6.QtWidgets import QApplication

        from organizer.services.midi_service import MidiService
        from organizer.services.organ_service import OrganService
        from organizer.ui.main_window import MainWindow
        from organizer.ui.theming.bootstrap import install_theme
        from organizer.ui.theming.settings import UiSettings
        from tests.fakes import FakeRtMidi

        app = QApplication.instance() or QApplication([])
        settings = UiSettings()
        settings.save_theme("midnight")
        install_theme(app, settings)
        organ = OrganService()
        ports = ["ORGANizer-Input", "ORGANizer-Output"]
        midi = MidiService(organ, rtmidi_module=FakeRtMidi(ports, ports))
        build_demo(organ, midi)
        window = MainWindow(organ, midi, ui_settings=settings, device_lister=lambda: [])
        window.resize(*SIZE)
        window.show()
        for path in capture(app, window, out):
            print(path.name)
        window.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
