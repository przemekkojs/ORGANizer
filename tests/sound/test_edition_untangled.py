"""The engine runs in an edition without the sampler or the synthesizer."""
import pytest

from tests.blocked_imports import run

SAMPLER_MODULES = ["sound.sampler_part", "sound.sample_loader", "sound.sampler_voice"]
SYNTH_MODULES = ["sound.synth_part", "sound.synth.pipe", "sound.synth.params",
                 "sound.voice", "sound.pipes"]

PLAY = """
from sound.core import SoundEngineCore
from sound.protocol import (DrawnState, FullSync, KeyboardModulation, KeyboardsChanged,
    ModulationChanged, NoteEvent, PlacementChanged, ReverbChanged, TuningChanged,
    VoiceAdded, VoiceChanged, VoiceRemoved, VoiceSample)
from tests.sound.fakes import MixerFactory, RecordingLoader

mixers, loader = MixerFactory(), RecordingLoader()
core = SoundEngineCore(mixers, sampler=loader)
voices = (VoiceAdded(1, "Principal", "principal", "8",
                     sample=VoiceSample("id", "path")),
          VoiceAdded(2, "Flute", "flute", "8", synthesized=True))
for mode in ("synth", "sampler"):
    core.handle(FullSync(voices=voices,
        keyboards=KeyboardsChanged((("great", 1, (1, 2)),)),
        drawn=DrawnState(frozenset({1, 2})), tuning=TuningChanged(440.0, "equal"),
        modulation=ModulationChanged(()), mode=mode,
        reverb=ReverbChanged("none", 100, 0), placement=PlacementChanged(())))
    core.handle(NoteEvent(1, 60, True))
    core.flush_pending()
    while core.idle(1.0):
        pass
    core.handle(VoiceChanged(1, "Principal", "principal", "4", synth={},
                             sample=VoiceSample("id", "path")))
    pipes = sorted(voice for _kb, voice, _note in mixers.mixer.sounding)
    print(mode, pipes, len(loader.jobs))
    core.handle(VoiceRemoved(2))
    core.handle(NoteEvent(1, 60, False))
"""


@pytest.mark.parametrize("off, blocked, expected", [
    # synth mode plays both voices; sampler mode is silent, nothing is loaded
    ("SAMPLER", SAMPLER_MODULES, ["synth [1, 2] 0", "sampler [] 0"]),
    # synth mode is silent (the switch from it frees nothing); sampler mode asks
    # for the samples and the synthesized voice stays silent
    ("SYNTH", SYNTH_MODULES, ["synth [] 0", "sampler [1, 2] 1"]),
])
def test_core_plays_without(off, blocked, expected):
    assert run(PLAY, blocked, **{off: False}).split("\n")[:2] == expected


@pytest.mark.parametrize("values, blocked", [
    ({"SAMPLER": False}, SAMPLER_MODULES),
    ({"SYNTH": False}, SYNTH_MODULES),
])
def test_engine_process_imports_without(values, blocked):
    run("import sound.process, sound.native_mixer, sound.sources", blocked, **values)


def test_importing_voicelib_temperaments_loads_no_importer():
    run("""
    import sound.tuning
    from voicelib.reverbs import ReverbLibrary
    assert "voicelib.importer" not in sys.modules, sorted(sys.modules)
    import voicelib
    assert voicelib.run_import.__name__ == "run_import"
    assert voicelib.Library.__name__ == "Library"
    """, ["voicelib.importer_never"])
