import pytest

from sound.protocol import VoiceSample
from sound.sample_pitch import layer_gain, playback_rate
from sound.sampler_voice import LoadedLayer, LoadedVoice, SamplerVoice, SilentVoice
from sound.samples import SourceRef
from sound.tuning import Tuning
from voicelib.pitch import SourceTuning

SRC = SourceTuning(440.0, (0.0,) * 12, "measured", None, 10)


def voice(**kwargs):
    loaded = LoadedVoice({60: (LoadedLayer(7, 48000, 60, -5.0), LoadedLayer(8, 44100, 60, 0.0))}, SRC)
    sample = VoiceSample("id", "x/y.voice", kwargs.pop("volume_db", 0.0), kwargs.pop("cents", 0.0))
    return SamplerVoice(1, "P", loaded, sample, 48000, Tuning())


def test_pipe_layers_carry_rate_gain_and_source_ref():
    v = voice(volume_db=2.0, cents=10.0)
    pipe = v.pipe(60)
    assert pipe.audible and len(pipe.layers()) == 2
    first = pipe.layers()[0]
    assert first.rate == pytest.approx(playback_rate(60, 48000, 48000, SRC, Tuning(), 10.0))
    assert first.gain == pytest.approx(layer_gain(-5.0, 2.0))
    assert first.build() == SourceRef(7)
    assert pipe.mixer_gain == 1.0


def test_keys_outside_the_compass_are_inaudible():
    assert not voice().pipe(61).audible


def test_tuning_and_rate_changes_recompute_without_new_sources():
    v = voice()
    before = [l.rate for l in v.pipe(60).layers()]
    v.set_tuning(Tuning(450.0))
    v.set_sample_rate(44100)
    after = v.pipe(60).layers()
    assert [l.build() for l in after] == [SourceRef(7), SourceRef(8)]
    assert [l.rate for l in after] != before


def test_adjust_changes_gain_and_cents():
    v = voice()
    base = v.pipe(60).layers()[0]
    v.set_adjust(6.0, 100.0)
    changed = v.pipe(60).layers()[0]
    assert changed.gain == pytest.approx(base.gain * 10 ** (6 / 20))
    assert changed.rate == pytest.approx(base.rate * 2 ** (100 / 1200))


def test_silent_voice_is_always_inaudible():
    silent = SilentVoice(3, "S")
    assert not silent.pipe(60).audible
    silent.set_tuning(Tuning())
    silent.set_sample_rate(44100)
    silent.set_adjust(1.0, 2.0)
    silent.update(name="x")


def test_retune_adds_to_the_voice_cents():
    loaded = LoadedVoice({60: (LoadedLayer(7, 48000, 60, 0.0, 180.0),)}, SRC)
    v = SamplerVoice(1, "P", loaded, VoiceSample("id", "x/y.voice", 0.0, 10.0), 48000, Tuning())
    assert v.pipe(60).layers()[0].rate == pytest.approx(
        playback_rate(60, 48000, 48000, SRC, Tuning(), 190.0))
