"""SoundService: sampler plumbing against the fake engine process."""
from dataclasses import replace

import pytest

from organizer.models import SampleVoiceRef
from sound.protocol import (
    FullSync, LoadCancel, LoadFinished, LoadProgress, SamplerConfig, SamplerStatus,
    VoiceChanged, VoiceSample,
)
from tests.test_sound_service import Setup, wait_for


@pytest.fixture
def setup(tmp_path):
    s = Setup(tmp_path, mode="sampler")
    s.root = tmp_path / "lib"
    s.prefs = [(s.root, 60)]
    s.service._sampler_preferences = lambda: s.prefs[0]
    s.organ.set_voice_sample(s.v1.voice_id, SampleVoiceRef("lib-a", "imp/a.voice", -3.0, 5.0))
    yield s
    s.service.shutdown()


def test_ready_sends_sampler_config_before_full_sync(setup):
    setup.run()
    assert wait_for(lambda: setup.process.messages(FullSync))
    assert wait_for(lambda: setup.process.messages(SamplerConfig))
    sent = setup.process.sent
    config = setup.process.messages(SamplerConfig)[0]
    sync = setup.process.messages(FullSync)[0]
    assert sent.index(config) < sent.index(sync)
    assert config == SamplerConfig(str(setup.root.resolve()), 16, 60)


def test_voice_messages_carry_the_sample_ref(setup):
    setup.run()
    assert wait_for(lambda: setup.process.messages(FullSync))
    sync = setup.process.messages(FullSync)[0]
    by_id = {v.voice_id: v for v in sync.voices}
    assert by_id[setup.v1.voice_id].sample == VoiceSample("lib-a", "imp/a.voice", -3.0, 5.0)
    assert by_id[setup.v2.voice_id].sample is None


def test_ref_change_is_a_voice_changed(setup):
    setup.run()
    setup.organ.set_voice_sample(setup.v1.voice_id, SampleVoiceRef("lib-b", "imp/b.voice"))
    setup.service.sync()
    assert wait_for(lambda: setup.process.messages(VoiceChanged))
    changed = setup.process.messages(VoiceChanged)
    assert changed[-1].sample == VoiceSample("lib-b", "imp/b.voice", 0.0, 0.0)


def test_voice_messages_carry_the_voicing(setup):
    notes = ((48, -3.0, 12.0),)
    setup.organ.set_voice_sample(setup.v1.voice_id, SampleVoiceRef(
        "lib-a", "imp/a.voice", release_ms=200, notes=notes))
    setup.run()
    assert wait_for(lambda: setup.process.messages(FullSync))
    by_id = {v.voice_id: v for v in setup.process.messages(FullSync)[0].voices}
    assert by_id[setup.v1.voice_id].sample == VoiceSample(
        "lib-a", "imp/a.voice", release_ms=200, notes=notes)


def test_sample_bits_change_sends_a_new_config(setup):
    setup.run()
    setup.service.apply_settings(replace(setup.service.settings, sample_bits=24))
    assert wait_for(lambda: len(setup.process.messages(SamplerConfig)) == 2)
    configs = setup.process.messages(SamplerConfig)
    assert [c.sample_bits for c in configs] == [16, 24]
    assert len(setup.processes) == 1


def test_preferences_change_resends_the_config(setup, tmp_path):
    setup.run()
    assert wait_for(lambda: len(setup.process.messages(SamplerConfig)) == 1)
    setup.service.sync_sampler_config()
    assert wait_for(lambda: len(setup.process.messages(SamplerConfig)) == 1)
    setup.prefs[0] = (tmp_path / "other", 60)
    setup.service.sync_sampler_config()
    assert wait_for(lambda: len(setup.process.messages(SamplerConfig)) == 2)


def test_load_messages_are_emitted(setup):
    progress, finished = [], []
    setup.service.load_progress.connect(progress.append)
    setup.service.load_finished.connect(finished.append)
    setup.run()
    setup.process.outbox += [LoadProgress(1, "samples", 1, 2, 10, 20), LoadFinished(1, "ok", "")]
    setup.service.poll()
    assert progress == [LoadProgress(1, "samples", 1, 2, 10, 20)]
    assert finished == [LoadFinished(1, "ok", "")]


def test_sampler_status_drives_voice_silence(setup):
    changes = []
    setup.service.sampler_status_changed.connect(lambda: changes.append(1))
    setup.run()
    v1, v2 = setup.v1.voice_id, setup.v2.voice_id
    setup.process.outbox.append(SamplerStatus(((v1, "missing-voice"),), 10, False, "warn"))
    setup.service.poll()
    assert changes
    assert setup.service.voice_silence(v1) == "missing-voice"
    assert setup.service.voice_silence(v2) == "no-sample"
    assert setup.service.sampler_memory == (10, False, "warn")
    setup.set_mode("synth")
    assert setup.service.voice_silence(v1) is None and setup.service.voice_silence(v2) is None
    assert setup.service.sampler_memory == (0, True, None)


def test_cancel_load_sends_load_cancel(setup):
    setup.run()
    setup.service.cancel_load()
    assert wait_for(lambda: setup.process.messages(LoadCancel))


def test_teardown_clears_silence_and_memory(setup):
    setup.run()
    setup.process.outbox.append(SamplerStatus(((setup.v1.voice_id, "partial"),), 99, True, None))
    setup.service.poll()
    assert setup.service.voice_silence(setup.v1.voice_id) == "partial"
    setup.service.stop()
    assert setup.service.voice_silence(setup.v1.voice_id) is None
    assert setup.service.sampler_memory == (0, True, None)
