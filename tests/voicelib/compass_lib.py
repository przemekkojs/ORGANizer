"""A small library with one synthetic voice for the compass tests."""
from pathlib import Path

from tests.voicelib.synth_pipes import pipe
from voicelib.library import Library
from voicelib.pitch import SourceTuning
from voicelib.voicefile import (AttackData, ImportManifest, KeyLayers, LayerData, ReleaseData,
                                SourceInfo, VoiceFile, dumps)
from voicelib.wav import write_wav24

FOLDER = "imp"
VOICE = f"{FOLDER}/principal.voice"
SR = 48000


def hz(note):
    return 440.0 * 2 ** ((note - 69) / 12)


def make_voice_library(root: Path, keys=range(66, 90), compass=(36, 96), stereo=True,
                       seconds=1.4, shared_release=False, partial=False) -> Library:
    library = Library(root)
    folder = root / FOLDER
    folder.mkdir(parents=True)
    entries, files = [], {}
    for key in keys:
        frames, (loop_start, loop_end) = pipe(key, SR, seconds, stereo=stereo)
        name = f"audio/{key:03d}.wav"
        write_wav24(folder / name, frames, SR, loops=((loop_start, loop_end),), unity_note=key)
        files[name] = (folder / name).stat().st_size
        total = len(frames)
        if shared_release:
            release = ReleaseData(name, loop_end, total, None, False, False)
        else:
            rel = f"audio/{key:03d}-rel.wav"
            write_wav24(folder / rel, frames[loop_end:], SR, unity_note=key)
            files[rel] = (folder / rel).stat().st_size
            release = ReleaseData(rel, 0, total - loop_end, None, False, False)
        layer = LayerData("Principal", 1, 8.0, key, hz(key), hz(key), "measured", 0.0, 0.0,
                          AttackData(name, 0, total, (loop_start, loop_end), 12.5), release,
                          SR, 2 if stereo else 1, 24, False)
        entries.append(KeyLayers(key, (layer,)))
    source = SourceInfo("Test", "1", "", "", "", "1", "t.xml", 1, "Principal 8", "I", "I", None)
    tuning = SourceTuning(440.0, (0.0,) * 12, "measured", None, 10)
    voice = VoiceFile("test:1:none", "Principal 8", "8", "principal", False, source, compass,
                      tuple(entries), tuning, partial, ())
    (root / VOICE).write_text(dumps(voice), "utf-8")
    manifest = ImportManifest(FOLDER, "Test", "2026-12-15", "Test", "1", "t.xml", None, tuning,
                              ("principal.voice",), files, None)
    (folder / "import.json").write_text(dumps(manifest), "utf-8")
    return library
