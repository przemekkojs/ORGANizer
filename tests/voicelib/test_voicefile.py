import json

import pytest

from voicelib.pitch import SourceTuning
from voicelib.progress import CancelToken, ImportCancelled
from voicelib.voicefile import (ImportManifest, VoiceFormatError, dumps, load_manifest,
                                load_voice)


def test_voice_round_trip_is_lossless(sample_voice):
    text = dumps(sample_voice)
    assert load_voice(text) == sample_voice and json.loads(text)["version"] == 1


def test_manifest_round_trip():
    manifest = ImportManifest("id", "Caen", "2026-12-16", "Caen", "12", "d.xml", None,
                              SourceTuning(440.0, (0.0,) * 12, "unknown", None, 0),
                              ("a.voice",), {"audio/a.wav": 10}, None)
    assert load_manifest(dumps(manifest)) == manifest


def test_newer_version_and_wrong_format_raise():
    with pytest.raises(VoiceFormatError, match="version 2"):
        load_voice(json.dumps({"format": "organizer-voice", "version": 2}))
    with pytest.raises(VoiceFormatError):
        load_voice(json.dumps({"format": "something", "version": 1}))


def test_unknown_keys_survive_round_trip(sample_voice):
    data = json.loads(dumps(sample_voice))
    data["future"] = {"x": [1]}
    data["keys"][0]["layers"][0]["attack"]["curve"] = "log"
    voice = load_voice(json.dumps(data))
    assert voice.extra == {"future": {"x": [1]}}
    assert json.loads(dumps(voice)) == data


def test_generated_is_optional(sample_voice):
    data = json.loads(dumps(sample_voice))
    del data["keys"][0]["layers"][0]["generated"]
    assert load_voice(json.dumps(data)) == sample_voice


@pytest.mark.parametrize("key, value", [
    ("name", None), ("name", 3), ("anches", 1), ("compass", [1]), ("compass", [1, 2.5]),
    ("keys", {}), ("keys", [1]), ("source", []), ("warnings", "no"),
    ("source_tuning", {"a4_hz": "x"}), ("compass", [True, 2]),
])
def test_wrong_types_raise_format_error(sample_voice, key, value):
    data = json.loads(dumps(sample_voice))
    data[key] = value
    with pytest.raises(VoiceFormatError, match=key):
        load_voice(json.dumps(data))


def test_missing_field_raises(sample_voice):
    data = json.loads(dumps(sample_voice))
    del data["voice_id"]
    with pytest.raises(VoiceFormatError, match="voice_id"):
        load_voice(json.dumps(data))


@pytest.mark.parametrize("text", [
    "", "{", "[]", "null", "[" * 100000, "1" * 5000,
    '{"format": "organizer-voice", "version": true}',
    '{"format": "organizer-voice", "version": "1"}',
])
def test_garbage_raises_format_error(text):
    with pytest.raises(VoiceFormatError):
        load_voice(text)


@pytest.mark.parametrize("bad", ["NaN", "Infinity", "1" + "0" * 400])
def test_non_finite_numbers_are_rejected(sample_voice, bad):
    text = dumps(sample_voice).replace('"a4_hz": 440.0', f'"a4_hz": {bad}')
    with pytest.raises(VoiceFormatError):
        load_voice(text)


def test_cancel_token():
    token = CancelToken()
    token.check()
    assert not token.cancelled
    token.cancel()
    assert token.cancelled
    with pytest.raises(ImportCancelled):
        token.check()


def test_releases_by_hold_round_trip_and_are_optional(sample_voice):
    data = json.loads(dumps(sample_voice))
    layer = data["keys"][0]["layers"][0]
    layer["releases_by_hold"] = [{"max_hold_ms": 150, "release": dict(layer["release"])}]
    voice = load_voice(json.dumps(data))
    (short,) = voice.keys[0].layers[0].releases_by_hold
    assert short.max_hold_ms == 150 and short.release == voice.keys[0].layers[0].release
    assert json.loads(dumps(voice)) == data
    del layer["releases_by_hold"]
    assert load_voice(json.dumps(data)).keys[0].layers[0].releases_by_hold == ()
