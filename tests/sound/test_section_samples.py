"""Sampler mode: accessories played from WAV sets and library voices."""
import shutil

import numpy as np
import pytest

from sound.core import SoundEngineCore
from sound.native_mixer import DEFAULT_GAIN
from sound.percussion import _LEVELS
from sound.protocol import (
    DrawnState, Feed, FullSync, KeyboardsChanged, SamplerConfig, SamplerStatus,
    SectionEntry, UnisonNote, VoiceAdded, VoiceChanged, VoiceSample,
)
from sound.sample_loader import SamplesLoaded
from sound.sampler_voice import LoadedLayer, LoadedVoice
from sound.section_samples import SAMPLE_LEVELS
from sound.sources import PcmData
from tests.sound.fakes import MixerFactory, RecordingLoader
from voicelib.percussion import PercussionStore
from voicelib.pitch import SourceTuning
from voicelib.wav import write_wav24

RATE = 48000
SRC = SourceTuning(440.0, (0.0,) * 12, "measured", None, 10)
KEYBOARDS = KeyboardsChanged((("I", 1, ()),))


def make_set(tmp_path, accessory, names, value=0.5, rate=RATE):
    folder = tmp_path / "source"
    folder.mkdir(exist_ok=True)
    paths = []
    for name in names:
        tone = value * np.sin(np.arange(4800) * 2 * np.pi * 440 / rate)
        write_wav24(folder / name, np.stack([tone, tone], axis=1), rate)
        paths.append(folder / name)
    return PercussionStore(tmp_path / "library").import_files(accessory, paths)


def voice(voice_id, set_id=None, sample=None, cls=VoiceAdded):
    return cls(voice_id, "Accessory", "flute", "4", sample=sample, percussion=set_id)


class Rig:
    def __init__(self, tmp_path, *voices, section=()):
        self.factory = MixerFactory()
        self.loader = RecordingLoader()
        self.reports = []
        self.core = SoundEngineCore(self.factory, sampler=self.loader, report=self.reports.append)
        self.root = tmp_path / "library"
        self.core.handle(SamplerConfig(str(self.root), 16, 75))
        self.core.handle(FullSync(voices, KEYBOARDS, DrawnState(frozenset()), mode="sampler",
                                  section=tuple(section)))

    def play(self, note, on=True):
        self.core.handle(UnisonNote(1, note, on))

    @property
    def mixer(self):
        return self.factory.mixer

    def layer(self, key):
        (layer,) = self.mixer.sounding[key].layers()
        return layer

    def audible(self):
        return {key for key, pipe in self.mixer.sounding.items() if pipe.audible}

    def status(self):
        self.core.flush_pending()
        return dict([r for r in self.reports if isinstance(r, SamplerStatus)][-1].voices)


def bells(*channels):
    return SectionEntry(267, tuple(Feed(c, 48, 79) for c in channels))


@pytest.mark.parametrize("note, file_note", [(60, 60), (64, 60), (70, 72), (48, 60), (79, 72)])
def test_a_missing_note_is_the_nearest_one_at_its_pitch(tmp_path, note, file_note):
    set_id = make_set(tmp_path, "bells", ["60.wav", "72.wav"])
    rig = Rig(tmp_path, voice(267, set_id), section=[bells(1)])
    rig.play(note)
    layer = rig.layer(("floating", 267, note))
    assert layer.source_key == ("pcm", 267, file_note)
    assert layer.rate == pytest.approx(2 ** ((note - file_note) / 12), rel=0.001)
    data = layer.build()
    assert isinstance(data, PcmData)
    assert (data.sample_rate, data.loop, data.release_ms, data.voice) == (RATE, False, None, 267)
    assert data.samples.dtype == np.float32 and data.samples.ndim == 1
    assert len(data.samples) == 4800


def test_the_level_is_the_synthesized_one_whatever_the_file_peaks_at(tmp_path):
    assert SAMPLE_LEVELS == {**_LEVELS, "orage": DEFAULT_GAIN * 0.5}
    for value in (0.9, 0.09):
        shutil.rmtree(tmp_path / "source", ignore_errors=True)
        set_id = make_set(tmp_path, "bells", ["60.wav"], value=value)
        rig = Rig(tmp_path, voice(267, set_id), section=[bells(1)])
        rig.play(60)
        gain = rig.mixer.gains[("floating", 267, 60)]
        assert gain * value == pytest.approx(SAMPLE_LEVELS["bells"], rel=0.01)


@pytest.mark.parametrize("voice_id, accessory, names, note, release_ms, loop", [
    (261, "zimbelstern", ["stars.wav"], 60, 400.0, True),
    (262, "orage", ["36.wav", "37.wav", "38.wav"], 37, 400.0, True),
    (264, "celesta", ["60.wav"], 60, 120.0, False),
    (266, "grancassa", ["boom.wav"], 36, None, False),
])
def test_how_each_accessory_plays(tmp_path, voice_id, accessory, names, note, release_ms, loop):
    set_id = make_set(tmp_path, accessory, names)
    feed = Feed(1, 36, 96)
    rig = Rig(tmp_path, voice(voice_id, set_id), section=[SectionEntry(voice_id, (feed,))])
    rig.play(40 if voice_id == 266 else note)
    owner = "floating"
    layer = rig.layer((owner, voice_id, note))
    assert layer.rate == pytest.approx(1.0)
    data = layer.build()
    assert (data.loop, data.release_ms) == (loop, release_ms)
    assert np.isfinite(data.samples).all() and len(data.samples)


def test_a_loop_has_no_jump_at_its_seam(tmp_path):
    folder = tmp_path / "source"
    folder.mkdir()
    write_wav24(folder / "ramp.wav", np.linspace(-0.5, 0.5, RATE), RATE)
    set_id = PercussionStore(tmp_path / "library").import_files(
        "zimbelstern", [folder / "ramp.wav"])
    rig = Rig(tmp_path, voice(261, set_id), section=[SectionEntry(261, (Feed(1),))])
    data = rig.layer(("floating", 261, 60)).build()
    assert abs(float(data.samples[0] - data.samples[-1])) < 0.01


@pytest.mark.parametrize("damage", ["deleted", "broken", "hostile", "no library"])
def test_a_set_that_cannot_be_read_is_silent_and_reported(tmp_path, damage):
    set_id = make_set(tmp_path, "bells", ["60.wav"])
    folder = tmp_path / "library" / "percussion" / set_id
    if damage == "deleted":
        shutil.rmtree(folder)
    elif damage == "broken":
        (folder / "60.wav").write_bytes(b"RIFFxxxxWAVEjunk")
    elif damage == "hostile":
        set_id = "../../source"
    else:
        shutil.rmtree(tmp_path / "library")
    rig = Rig(tmp_path, voice(267, set_id), section=[bells(1)])
    rig.play(60)
    assert rig.audible() == set()
    assert rig.status() == {267: "missing-audio"}


def test_a_set_deleted_after_loading_raises_nothing(tmp_path):
    set_id = make_set(tmp_path, "bells", ["60.wav"])
    rig = Rig(tmp_path, voice(267, set_id), section=[bells(1)])
    shutil.rmtree(tmp_path / "library" / "percussion" / set_id)
    rig.play(60)
    data = rig.layer(("floating", 267, 60)).build()
    assert not data.samples.any() and len(data.samples)


def test_without_a_sample_an_accessory_is_silent_and_not_counted(tmp_path):
    rig = Rig(tmp_path, voice(267), section=[bells(1)])
    rig.play(60)
    assert rig.audible() == set()
    assert rig.status() == {}


def test_a_changed_set_replaces_the_sound_and_a_loaded_job_keeps_it(tmp_path):
    first = make_set(tmp_path, "bells", ["60.wav"])
    second = make_set(tmp_path, "bells", ["72.wav"])
    rig = Rig(tmp_path, voice(267, first), section=[bells(1)])
    rig.play(60)
    rig.core.handle(voice(267, second, cls=VoiceChanged))
    key = ("floating", 267, 60)
    assert rig.layer(key).source_key == ("pcm", 267, 72)
    rig.core.flush_pending()
    job = rig.loader.jobs[-1]
    assert job.voices == {}  # the files are not the loader's
    rig.core.handle(SamplesLoaded(job.job_id, {}, {}, 0, True, None))
    assert rig.layer(key).source_key == ("pcm", 267, 72)
    assert rig.status() == {}
    rig.core.handle(voice(267, cls=VoiceChanged))
    assert rig.audible() == set()


def test_another_library_folder_reads_the_set_again(tmp_path):
    set_id = make_set(tmp_path, "bells", ["60.wav"])
    rig = Rig(tmp_path, voice(267, set_id), section=[bells(1)])
    rig.play(60)
    rig.core.handle(SamplerConfig(str(tmp_path / "other"), 16, 75))
    assert rig.audible() == set()
    rig.core.handle(SamplerConfig(str(rig.root), 16, 75))
    assert rig.audible() == {("floating", 267, 60)}


def library_voice(rig, voice_id, *keys):
    rig.core.flush_pending()
    job = rig.loader.jobs[-1]
    loaded = LoadedVoice({key: (LoadedLayer(key, RATE, key, 0.0),) for key in keys}, SRC)
    rig.core.handle(SamplesLoaded(job.job_id, {voice_id: loaded}, {}, 1, True, None))


@pytest.mark.parametrize("voice_id, note", [(261, 60), (266, 36)])
def test_a_library_drum_or_zimbelstern_plays_its_nearest_key(tmp_path, voice_id, note):
    ref = VoiceSample("lib", "imp/a.voice")
    rig = Rig(tmp_path, voice(voice_id, sample=ref),
              section=[SectionEntry(voice_id, (Feed(1),))])
    library_voice(rig, voice_id, 41, 90)
    rig.play(note)
    assert rig.layer(("floating", voice_id, note)).source_key == ("sample", 41)


def test_a_sampled_floating_stop_is_louder_than_recorded(tmp_path):
    ref = VoiceSample("lib", "imp/a.voice")
    rig = Rig(tmp_path, voice(257, sample=ref), section=[SectionEntry(257, (Feed(1),))])
    library_voice(rig, 257, 60)
    rig.play(60)
    assert rig.mixer.gains[("floating", 257, 60)] == pytest.approx(4.0)
