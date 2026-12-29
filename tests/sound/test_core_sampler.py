"""Sampler mode of the engine core, against a recording loader and mixer."""
import pytest

from sound.core import SoundEngineCore
from sound.native_mixer import DEFAULT_GAIN
from sound.protocol import (
    DrawnState, FullSync, KeyboardPlacement, KeyboardsChanged, LoadCancel, NoteEvent,
    PlacementChanged, SamplerConfig,
    SamplerStatus, SettingsChanged, TuningChanged, VoiceAdded, VoiceChanged,
    VoiceRemoved, VoiceSample,
)
from sound.sample_loader import SamplesLoaded
from sound.sampler_voice import LoadedLayer, LoadedVoice, SampledPipe
from sound.samples import SourceRef
from sound.spatial import pipe_pan
from sound.synth.pipe import SynthPipe
from voicelib.pitch import SourceTuning
from tests.sound.fakes import MixerFactory, RecordingLoader

A = VoiceSample("lib-a", "imp/a.voice")
SRC = SourceTuning(440.0, (0.0,) * 12, "measured", None, 10)


def full_sync(mode="sampler", samples=None):
    samples = {1: A} if samples is None else samples
    voices = tuple(VoiceAdded(vid, f"V{vid}", "principal", "8", s) for vid, s in samples.items())
    return FullSync(voices, KeyboardsChanged((("GO", 1, tuple(samples)),)),
                    DrawnState(frozenset(samples)), mode=mode)


def loaded_voice(source_id=7, rate=48000):
    return LoadedVoice({60: (LoadedLayer(source_id, rate, 60, -5.0),)}, SRC)


class Rig:
    def __init__(self):
        self.factory = MixerFactory()
        self.loader = RecordingLoader()
        self.reports = []
        self.core = SoundEngineCore(self.factory, sampler=self.loader, report=self.reports.append)
        self.core.handle(SamplerConfig("C:/lib", 16, 75))

    def handle(self, *messages):
        for message in messages:
            self.core.handle(message)

    def result(self, job_id=None, voices=None, reasons=None):
        job = self.loader.jobs[-1]
        self.core.handle(SamplesLoaded(
            job.job_id if job_id is None else job_id,
            {1: loaded_voice()} if voices is None else voices, reasons or {}, 1000, True, None))

    @property
    def mixer(self):
        return self.factory.mixer

    def statuses(self):
        return [r for r in self.reports if isinstance(r, SamplerStatus)]


@pytest.fixture
def rig():
    return Rig()


def test_full_sync_in_sampler_mode_submits_one_job_after_flush(rig):
    rig.handle(full_sync())
    assert rig.loader.jobs == []
    rig.core.flush_pending()
    rig.core.flush_pending()
    assert len(rig.loader.jobs) == 1
    assert rig.loader.jobs[0].voices == {1: A}
    assert rig.statuses()[-1].voices == ((1, "loading"),)


def test_voice_is_silent_until_its_samples_arrive(rig):
    rig.handle(full_sync(), NoteEvent(1, 60, True))
    rig.core.flush_pending()
    assert not [c for c in rig.mixer.calls if c[0] == "on" and c[2].audible]
    rig.result()
    sounding = [c for c in rig.mixer.calls if c[0] == "on" and c[2].audible]
    assert len(sounding) == 1 and isinstance(sounding[0][2], SampledPipe)
    assert rig.mixer.gains[("GO", 1, 60)] == 1.0
    assert rig.statuses()[-1].voices == ()


def test_stale_results_are_ignored(rig):
    rig.handle(full_sync(), NoteEvent(1, 60, True))
    rig.core.flush_pending()
    first = rig.loader.jobs[-1].job_id
    rig.handle(VoiceChanged(1, "V1", "principal", "8", VoiceSample("lib-b", "imp/b.voice")))
    rig.core.flush_pending()
    rig.result(job_id=first)
    assert not [c for c in rig.mixer.calls if c[0] == "on" and c[2].audible]


def test_volume_and_cents_change_needs_no_job(rig):
    rig.handle(full_sync(), NoteEvent(1, 60, True))
    rig.core.flush_pending()
    rig.result()
    jobs = len(rig.loader.jobs)
    before = len([c for c in rig.mixer.calls if c[0] == "on"])
    rig.handle(VoiceChanged(1, "V1", "principal", "8", VoiceSample("lib-a", "imp/a.voice", 3.0, 0.0)))
    rig.core.flush_pending()
    assert len(rig.loader.jobs) == jobs
    ons = [c for c in rig.mixer.calls if c[0] == "on"]
    assert len(ons) == before + 1
    layer = ons[-1][2].layers()[0]
    assert layer.gain == pytest.approx(10 ** ((-5 + 3 - 12) / 20))


def test_ref_change_submits_a_job_and_silences_the_voice(rig):
    rig.handle(full_sync(), NoteEvent(1, 60, True))
    rig.core.flush_pending()
    rig.result()
    rig.handle(VoiceChanged(1, "V1", "principal", "8", VoiceSample("lib-b", "imp/b.voice")))
    assert ("off", ("GO", 1, 60)) in rig.mixer.calls
    rig.core.flush_pending()
    assert len(rig.loader.jobs) == 2 and rig.loader.jobs[-1].voices[1].library_voice_id == "lib-b"
    assert rig.statuses()[-1].voices == ((1, "loading"),)


def test_tuning_change_recomputes_rates_without_a_job(rig):
    rig.handle(full_sync(), NoteEvent(1, 60, True))
    rig.core.flush_pending()
    rig.result()
    base = [c for c in rig.mixer.calls if c[0] == "on"][-1][2].layers()[0].rate
    jobs = len(rig.loader.jobs)
    rig.handle(TuningChanged(415.0, "equal"))
    rig.core.flush_pending()
    assert len(rig.loader.jobs) == jobs
    rate = [c for c in rig.mixer.calls if c[0] == "on"][-1][2].layers()[0].rate
    assert rate == pytest.approx(base * 415 / 440)


def test_sample_rate_change_keeps_samples(rig):
    rig.handle(full_sync(), NoteEvent(1, 60, True))
    rig.core.flush_pending()
    rig.result()
    jobs = len(rig.loader.jobs)
    rig.handle(SettingsChanged(96000, 256, 1.0))
    rig.core.flush_pending()
    assert len(rig.loader.jobs) == jobs
    layer = [c for c in rig.mixer.calls if c[0] == "on"][-1][2].layers()[0]
    assert layer.rate == pytest.approx(48000 / 96000)
    assert layer.build() == SourceRef(7)


def test_mode_switch_to_synth_frees_the_bank(rig):
    rig.handle(full_sync())
    rig.core.flush_pending()
    rig.result()
    rig.handle(full_sync(mode="synth"))
    rig.core.flush_pending()
    assert rig.loader.jobs[-1].voices == {}
    assert rig.statuses()[-1] == SamplerStatus((), 0, True, None)
    rig.result(voices={})  # its result changes nothing in synth mode
    rig.core.flush_pending()
    assert len(rig.loader.jobs) == 2


def test_voices_without_ref_are_reported_no_sample(rig):
    rig.handle(full_sync(samples={1: A, 2: None}))
    rig.core.flush_pending()
    assert dict(rig.statuses()[-1].voices) == {1: "loading", 2: "no-sample"}
    assert rig.loader.jobs[-1].voices == {1: A}


def test_config_bits_change_resubmits_and_limit_change_does_not(rig):
    rig.handle(full_sync())
    rig.core.flush_pending()
    rig.handle(SamplerConfig("C:/lib", 16, 50))
    rig.core.flush_pending()
    assert len(rig.loader.jobs) == 1
    rig.handle(SamplerConfig("C:/lib", 24, 50))
    rig.core.flush_pending()
    assert len(rig.loader.jobs) == 2 and rig.loader.jobs[-1].config.sample_bits == 24


def test_load_cancel_reaches_the_loader(rig):
    rig.handle(LoadCancel())
    assert rig.loader.cancels == 1


def test_synth_mode_ignores_sample_refs(rig):
    rig.handle(full_sync(mode="synth"), NoteEvent(1, 60, True))
    rig.core.flush_pending()
    assert rig.loader.jobs == []
    pipe = [c for c in rig.mixer.calls if c[0] == "on"][-1][2]
    assert pipe.audible and not isinstance(pipe, SampledPipe)


def test_removed_voice_frees_its_samples_through_a_job(rig):
    rig.handle(full_sync(samples={1: A}))
    rig.core.flush_pending()
    rig.result()
    rig.handle(VoiceRemoved(1))
    rig.core.flush_pending()
    assert rig.loader.jobs[-1].voices == {}


def test_sampled_notes_are_panned_by_note_and_width(rig):
    rig.handle(full_sync(), VoiceChanged(1, "P", "principal", "8", VoiceSample("lib", "a.voice"),
                                         width=40))
    rig.core.flush_pending()
    rig.handle(rig.result(voices={1: loaded_voice()}), NoteEvent(1, 60, True))
    (key, pan), = rig.mixer.pans.items()
    assert pan == pytest.approx(pipe_pan(key[2], 40, 0.0))


def sample(**kwargs):
    return VoiceSample("lib-a", "imp/a.voice", **kwargs)


def change(new):
    return VoiceChanged(1, "V1", "principal", "8", new)


def keys_loaded():
    return LoadedVoice({n: (LoadedLayer(n, 48000, n, 0.0),) for n in (48, 49)}, SRC)


def ons(rig):
    return [c for c in rig.mixer.calls if c[0] == "on" and c[2].audible]


def layer_of(call):
    return call[2].layers()[0]


def limits(rig):
    return [c[1:] for c in rig.mixer.calls if c[0] == "set_release_limit"]


def playing(rig, *notes, voices=None):
    rig.handle(full_sync(), *(NoteEvent(1, n, True) for n in notes))
    rig.core.flush_pending()
    rig.result(voices=voices)


def test_key_offsets_change_only_that_key(rig):
    playing(rig, 48, 49, voices={1: keys_loaded()})
    base = {c[1][2]: layer_of(c) for c in ons(rig)}
    jobs = len(rig.loader.jobs)
    rig.handle(change(sample(notes=((48, 3.0, 10.0),))))
    rig.core.flush_pending()
    now = {c[1][2]: layer_of(c) for c in ons(rig)[2:]}  # held notes restart
    assert now[48].gain == pytest.approx(base[48].gain * 10 ** (3 / 20))
    assert now[48].rate == pytest.approx(base[48].rate * 2 ** (10 / 1200))
    assert (now[49].gain, now[49].rate) == (base[49].gain, base[49].rate)
    assert len(rig.loader.jobs) == jobs


def test_release_limit_alone_restarts_and_reloads_nothing(rig):
    playing(rig, 48, voices={1: keys_loaded()})
    jobs, calls = len(rig.loader.jobs), len(rig.mixer.calls)
    rig.handle(change(sample(release_ms=200)))
    rig.core.flush_pending()
    assert rig.mixer.calls[calls:] == [("set_release_limit", ("GO", 1, 48), 200.0)]
    assert len(rig.loader.jobs) == jobs
    rig.handle(NoteEvent(1, 48, False), NoteEvent(1, 48, True), NoteEvent(1, 49, True))
    assert [layer_of(c).release_limit_ms for c in ons(rig)[1:]] == [200.0, 200.0]
    rig.handle(change(sample()))
    assert limits(rig)[1:] == [(("GO", 1, 48), 0.0), (("GO", 1, 49), 0.0)]


def test_release_limit_survives_a_tuning_and_rate_rebuild(rig):
    playing(rig, 60)
    rig.handle(change(sample(release_ms=200)), TuningChanged(415.0, "equal"))
    assert layer_of(ons(rig)[-1]).release_limit_ms == 200.0
    rig.handle(SettingsChanged(96000, 256, 1.0))
    assert layer_of(ons(rig)[-1]).release_limit_ms == 200.0


def test_settings_changed_while_loading_apply_to_the_loaded_voice(rig):
    rig.handle(full_sync(), NoteEvent(1, 60, True))
    rig.core.flush_pending()
    rig.handle(change(sample(release_ms=300, notes=((60, -6.0, 0.0),))))
    rig.core.flush_pending()
    assert len(rig.loader.jobs) == 1
    rig.result()
    layer = layer_of(ons(rig)[-1])
    assert layer.release_limit_ms == 300.0
    assert layer.gain == pytest.approx(10 ** ((-5 - 6 - 12) / 20))


def test_offsets_outside_the_compass_are_ignored(rig):
    playing(rig, 60)
    before = layer_of(ons(rig)[-1])
    rig.handle(change(sample(notes=((100, 10.0, 50.0),))), NoteEvent(1, 100, True))
    after = layer_of(ons(rig)[-1])
    assert (after.gain, after.rate) == (before.gain, before.rate)
    assert {c[1][2] for c in ons(rig)} == {60}


# -- synthesized voices inside a sampled instrument (stage 7) -------------


def synthesized(vid=2, sample=None, cls=VoiceAdded, **kwargs):
    return cls(vid, f"V{vid}", "string", "8", sample, synthesized=True, **kwargs)


def hybrid(sample=None, **kwargs):
    voices = (VoiceAdded(1, "V1", "principal", "8", A), synthesized(sample=sample, **kwargs))
    return FullSync(voices, KeyboardsChanged((("GO", 1, (1, 2)),)),
                    DrawnState(frozenset((1, 2))), mode="sampler")


def pipe_of(rig, voice_id, note=60):
    return [c for c in rig.mixer.calls if c[0] == "on" and c[1] == ("GO", voice_id, note)][-1][2]


def test_a_synthesized_voice_plays_the_synth_and_loads_nothing(rig):
    correction = tuple((3.0,) * 32 for _ in range(6))
    rig.handle(hybrid(sample=A, correction=correction))
    rig.core.flush_pending()
    assert set(rig.loader.jobs[-1].voices) == {1}
    assert dict(rig.statuses()[-1].voices) == {1: "loading"}
    rig.handle(NoteEvent(1, 60, True))
    assert isinstance(pipe_of(rig, 2), SynthPipe)
    assert rig.mixer.gains[("GO", 2, 60)] == DEFAULT_GAIN
    assert rig.core._voices[2].correction == correction
    assert [c for c in rig.mixer.calls if c[0] == "set_param_block" and c[1] == 2]


def test_loaded_samples_leave_the_synthesized_voice_alone(rig):
    rig.handle(hybrid(), NoteEvent(1, 60, True))
    rig.core.flush_pending()
    synth = pipe_of(rig, 2)
    rig.mixer.calls.clear()
    rig.result()
    assert isinstance(pipe_of(rig, 1), SampledPipe)
    assert not [c for c in rig.mixer.calls if c[1:2] == (("GO", 2, 60),)]
    assert isinstance(rig.core._voices[2].pipe(60), type(synth))
    assert dict(rig.statuses()[-1].voices) == {}


def test_a_synthesized_voice_follows_the_tuning_and_the_sample_rate(rig):
    rig.handle(hybrid(), NoteEvent(1, 69, True))
    before = pipe_of(rig, 2, 69).ranks[0][1]
    rig.handle(TuningChanged(415.0, "equal"))
    assert pipe_of(rig, 2, 69).ranks[0][1] == pytest.approx(before * 415.0 / 440.0)
    rig.handle(SettingsChanged(48000, 256, 1.0))
    assert pipe_of(rig, 2, 69).sample_rate == 48000


def test_a_changed_type_rebuilds_the_synthesized_voice(rig):
    rig.handle(hybrid(), NoteEvent(1, 60, True))
    rig.handle(VoiceChanged(2, "V2", "flute", "4", synthesized=True))
    assert rig.core._voices[2].voice_type == "flute"
    assert isinstance(pipe_of(rig, 2), SynthPipe)


def test_setting_the_flag_swaps_the_voice_and_restarts_its_key(rig):
    rig.handle(full_sync(), NoteEvent(1, 60, True))
    rig.core.flush_pending()
    rig.result()
    rig.mixer.calls.clear()
    rig.handle(synthesized(1, A, cls=VoiceChanged))
    assert ("off", ("GO", 1, 60)) in rig.mixer.calls
    assert isinstance(pipe_of(rig, 1), SynthPipe)
    rig.core.flush_pending()
    assert rig.loader.jobs[-1].voices == {}  # its samples are freed


def test_clearing_the_flag_loads_the_samples_again(rig):
    rig.handle(hybrid(sample=A), NoteEvent(1, 60, True))
    rig.core.flush_pending()
    rig.mixer.calls.clear()
    rig.handle(VoiceChanged(2, "V2", "string", "8", A))
    assert ("off", ("GO", 2, 60)) in rig.mixer.calls
    rig.core.flush_pending()
    assert set(rig.loader.jobs[-1].voices) == {1, 2}
    rig.result(voices={1: loaded_voice(), 2: loaded_voice(8)})
    assert isinstance(pipe_of(rig, 2), SampledPipe)


def test_a_late_result_does_not_replace_a_voice_marked_meanwhile(rig):
    rig.handle(full_sync(), NoteEvent(1, 60, True))
    rig.core.flush_pending()
    rig.handle(synthesized(1, A, cls=VoiceChanged))
    rig.result()
    assert isinstance(rig.core._voices[1].pipe(60), SynthPipe)


def test_the_flag_changes_nothing_in_synth_mode_and_full_sync_forgets_it(rig):
    rig.handle(full_sync(mode="synth"), NoteEvent(1, 60, True))
    rig.mixer.calls.clear()
    rig.handle(VoiceChanged(1, "V1", "principal", "8", A, synthesized=True))
    assert not [c for c in rig.mixer.calls if c[0] in ("on", "off")]
    rig.handle(hybrid(), full_sync(samples={2: A}))
    rig.core.flush_pending()
    assert set(rig.loader.jobs[-1].voices) == {2}


def test_sampled_pipes_on_the_pedal_are_not_boosted(rig):
    rig.handle(PlacementChanged((KeyboardPlacement("GO", "center", "bottom", "middle", True),)))
    playing(rig, 48, voices={1: keys_loaded()})
    (call,) = ons(rig)
    assert rig.mixer.gains[call[1]] == call[2].mixer_gain == 1.0
