import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_voicelib_imports_nothing_heavy():
    code = ("import voicelib, voicelib.wav, voicelib.odf, voicelib.odf.reader, "
            "voicelib.odf.schema, voicelib.names, voicelib.organ, voicelib.organ.model, "
            "voicelib.organ.structure, voicelib.organ.switches, voicelib.temperament, "
            "voicelib.temperaments, voicelib.pitch, voicelib.progress, "
            "voicelib.voicefile, voicelib.library, voicelib.source, voicelib.preview, voicelib.importer, voicelib.features, "
            "voicelib.worker_protocol, voicelib.worker_session, voicelib.worker, "
            "voicelib.compass, voicelib.compass.targets, sys; "
            "print(sorted(m for m in sys.modules if m.split('.')[0] in "
            "{'numpy','PySide6','organizer','midi','sound'}))")
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT,
                            capture_output=True, text=True, check=True)
    assert result.stdout.strip() == "[]"


def test_public_names_are_reexported():
    import voicelib

    for name in ("DefinitionError", "UnsupportedAudio", "KeyboardInfo", "TremulantInfo",
                 "repair_library"):
        assert hasattr(voicelib, name), name
