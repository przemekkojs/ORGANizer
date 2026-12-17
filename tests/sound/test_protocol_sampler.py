import pickle

from sound.protocol import (LoadCancel, LoadFinished, LoadProgress, SamplerConfig,
                            SamplerStatus, VoiceAdded, VoiceChanged, VoiceSample)


def test_new_messages_pickle_round_trip():
    sample = VoiceSample("abc", "set/x.voice", -3.0, 5.0)
    for message in (sample, SamplerConfig("C:/lib", 24, 75), LoadCancel(),
                    LoadProgress(1, "samples", 2, 10, 100, 1000), LoadFinished(1, "ok", ""),
                    SamplerStatus(((3, "partial"),), 1024, True, None),
                    VoiceAdded(1, "P", "principal", "8", sample),
                    VoiceChanged(1, "P", "principal", "8", sample)):
        assert pickle.loads(pickle.dumps(message)) == message


def test_voice_messages_default_to_no_sample():
    assert VoiceAdded(1, "P", "principal", "8").sample is None
    assert VoiceChanged(1, "P", "principal", "8").sample is None
