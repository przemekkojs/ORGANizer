"""The recorded tremulant: planning, loading, and which recording a key plays."""
import pytest

from sound.native_mixer import NativeMixer
from sound.protocol import (KeyboardModulation, ModulationChanged, NoteEvent, SamplerConfig,
                            VoiceSample)
from sound.sample_loader import LoadJob, SampleLoader, SamplesLoaded
from sound.sampler_voice import LoadedLayer, LoadedVoice, SamplerVoice
from sound.samples import plan_voice
from sound.tuning import EQUAL_440
from tests.sound.fakes import FakeNativeEngine
from tests.sound.test_core_sampler import SRC, Rig, full_sync
from tests.voicelib.realism_set import make_realism_set
from voicelib.importer import ImportChoices, run_import
from voicelib.library import Library
from voicelib.preview import build_preview
from voicelib.source import SampleSetSource


@pytest.fixture
def library(tmp_path):
    definition = make_realism_set(tmp_path / "set")
    library = Library(tmp_path / "library")
    preview = build_preview(SampleSetSource.installed(tmp_path / "set"), definition)
    run_import(preview, ImportChoices(frozenset(v.stop_id for v in preview.voices)), library)
    return library


def _ref(library, name="Principal 8"):
    return next(r for r in library.voices()[0] if r.name == name)


def test_plan_has_a_second_spec_for_the_recorded_tremulant(library):
    ref = _ref(library)
    plan = plan_voice(library.load_voice(ref.rel_path), ref.rel_path, library, 16)
    layer = plan.keys[36][0]
    assert layer.tremmed.attack_path.replace("\\", "/").endswith("r2/036.wav")
    assert layer.tremmed.release_path.replace("\\", "/").endswith("r2/036-rel.wav")
    assert layer.tremmed.loops and layer.tremmed_rate == 48000
    assert plan.keys[39][0].tremmed is None


def test_loader_loads_the_recordings_too(library):
    ref = _ref(library)
    engine, events = FakeNativeEngine(), []
    done = __import__("threading").Event()

    def event(message):
        events.append(message)
        done.set()

    loader = SampleLoader(engine, event, lambda _m: None)
    try:
        sample = VoiceSample(ref.voice_id, ref.rel_path)
        loader.submit(LoadJob(1, {1: sample}, SamplerConfig(str(library.root), 16, 95)))
        assert done.wait(10)
    finally:
        loader.stop()
    loaded = next(e for e in events if isinstance(e, SamplesLoaded)).voices[1]
    assert loaded.keys[36][0].tremmed_id is not None
    assert loaded.keys[36][0].tremmed_id != loaded.keys[36][0].source_id
    assert loaded.keys[39][0].tremmed_id is None
    # four pipes and three recordings
    assert sum(name == "add_sample" for name, _ in engine.calls) == 7


def _voice():
    loaded = LoadedVoice({
        60: (LoadedLayer(7, 48000, 60, 0.0, tremmed_id=8, tremmed_rate=96000),),
        62: (LoadedLayer(9, 48000, 62, 0.0),),
    }, SRC)
    return SamplerVoice(1, "V", loaded, VoiceSample("lib-a", "a.voice"), 48000, EQUAL_440)


def test_pipe_takes_the_recording_only_when_asked_and_there():
    voice = _voice()
    (plain,), (shaken,), (none,) = (voice.pipe(60).layers(), voice.pipe(60, True).layers(),
                                    voice.pipe(62, True).layers())
    assert plain.source_key == ("sample", 7) and plain.lfo
    assert shaken.source_key == ("sample", 8) and not shaken.lfo
    assert shaken.rate == pytest.approx(2 * plain.rate)
    assert none.source_key == ("sample", 9) and none.lfo
    assert voice.has_tremmed(60) and not voice.has_tremmed(62)


def test_the_mixer_starts_a_recording_without_the_lfo():
    engine = FakeNativeEngine()
    mixer = NativeMixer(engine, 48000, 64)
    voice = _voice()
    mixer.note_on(("GO", 1, 60), voice.pipe(60))
    mixer.note_on(("GO", 1, 62), voice.pipe(60, True))
    first, second = [args for name, args in engine.calls if name == "start"]
    assert engine.dry_handles == {second[0]} and first[0] not in engine.dry_handles


def _tremolo(on):
    return ModulationChanged((KeyboardModulation("GO", None, on),))


def _sources(rig):
    return {key[2]: pipe.layers()[0].source_key[1] for key, pipe in rig.mixer.sounding.items()}


def _rig():
    rig = Rig()
    rig.handle(full_sync())
    rig.core.flush_pending()
    rig.result(voices={1: _voice().loaded})
    return rig


def test_tremolo_plays_the_recording_and_restarts_only_keys_that_have_one():
    rig = _rig()
    rig.handle(NoteEvent(1, 60, True), NoteEvent(1, 62, True))
    assert _sources(rig) == {60: 7, 62: 9}
    rig.mixer.calls.clear()
    rig.handle(_tremolo(True))
    assert _sources(rig) == {60: 8, 62: 9}
    assert [c[1][2] for c in rig.mixer.calls if c[0] == "on"] == [60]
    rig.handle(_tremolo(False))
    assert _sources(rig) == {60: 7, 62: 9}


def test_a_key_pressed_under_tremolo_takes_the_recording():
    rig = _rig()
    rig.handle(_tremolo(True), NoteEvent(1, 60, True))
    assert _sources(rig) == {60: 8}
