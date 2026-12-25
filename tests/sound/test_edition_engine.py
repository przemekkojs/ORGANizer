"""The engine's compiled capabilities and limits, and who passes the voice of a
source to it."""
import pytest

from sound import native
from sound.native_mixer import NativeMixer
from tests.sound.fakes import FakeNativeEngine
from tools import build_engine


def test_engine_reports_full_capabilities():
    try:
        module = native.load_native()
    except native.NativeEngineUnavailable as exc:
        if "could not be imported" in str(exc):
            pytest.skip("native engine not built")
        raise
    assert (module.MAX_VOICES, module.MAX_POLYPHONY) == (256, 16384)
    assert module.HAS_SYNTH is True and module.HAS_SAMPLER is True


def test_mixer_passes_the_voice_of_each_source():
    from sound.voice import Voice
    from fractions import Fraction

    engine = FakeNativeEngine()
    mixer = NativeMixer(engine, 48000, 64)
    voice = Voice(7, "Principal", "principal", Fraction(8), 48000)
    mixer.note_on(("great", 7, 60), voice.pipe(60))
    ((_tables, _statics, block, _rate, voice_id),) = engine.named("add_synth")
    assert (block, voice_id) == (7, 7)


@pytest.mark.parametrize("features, expected", [
    (None, False),
    (["synth"], True),
    ([], True),
])
def test_build_command_selects_features(monkeypatch, features, expected):
    calls = []

    def call(command, **kwargs):
        calls.append((command, kwargs))
        return 1  # stop before installing

    monkeypatch.setattr(build_engine.subprocess, "call", call)
    env = {"ORGAN_MAX_VOICES": "32"}
    assert build_engine.build(False, features=features, env=env) == 1
    command, kwargs = calls[0]
    assert ("--no-default-features" in command) is expected
    if expected:
        wanted = ",".join([*features, "python", "pyo3/extension-module"])
        assert command[command.index("--features") + 1] == wanted
    assert kwargs["env"]["ORGAN_MAX_VOICES"] == "32"
    assert "PATH" in {key.upper() for key in kwargs["env"]}
