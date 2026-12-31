"""Chamades and Tubas through the core and the built engine: loud, and apart."""
import json
from functools import lru_cache
from pathlib import Path

import numpy as np
import pytest

from sound.core import SoundEngineCore, parse_footage
from sound.native_mixer import NativeMixer
from sound.protocol import (
    DrawnState, Feed, FullSync, KeyboardsChanged, NoteEvent, SectionEntry, SettingsChanged,
    UnisonNote, VoiceAdded,
)
from sound.section import STOPS
from sound.synth.presets import effective_params, suggest

RATE = 48000
CHORD = (60, 64, 67)
# Low enough that the limiter never acts, so the level is the one before it.
QUIET = 0.02
LARGE = Path(__file__).resolve().parents[2] / "organizer/assets/instruments/large.json"
STOP = {voice.key: voice for voice in STOPS}


def voice_added(voice_id, name, voice_type, footage):
    synth = effective_params(name, voice_type, parse_footage(footage), {})
    return VoiceAdded(voice_id, name, voice_type, footage,
                      synth=tuple(sorted(synth.items())), synthesized=True)


def stop_added(key):
    stop = STOP[key]
    return voice_added(stop.voice_id, stop.name, stop.voice_type, stop.footage)


def render(native, voices, *, section=(), drawn=(), notes=CHORD, master=QUIET, seconds=1.5):
    engine = native.Engine(RATE, 4096, threads=1, seed=1)
    try:
        core = SoundEngineCore(lambda r, p: NativeMixer(engine, r, p))
        core.handle(SettingsChanged(RATE, 4096, master))
        core.handle(FullSync(
            voices=tuple(voices),
            keyboards=KeyboardsChanged((("I", 1, tuple(drawn)),)),
            drawn=DrawnState(frozenset(drawn)),
            section=tuple(section),
        ))
        warm_up = np.zeros((RATE // 10, 2), np.float32)
        engine.render(warm_up)  # the master glides to its value
        for note in notes:
            core.handle(NoteEvent(1, note, True))
            core.handle(UnisonNote(1, note, True))
        out = np.zeros((int(seconds * RATE), 2), np.float32)
        engine.render(out)
        return out[RATE // 2:]  # past the attack
    finally:
        engine.close()


def rms(audio) -> float:
    return float(np.sqrt(np.mean(np.square(audio, dtype=np.float64))))


def centroid(audio) -> float:
    power = np.abs(np.fft.rfft(audio.mean(axis=1))) ** 2
    return float((np.fft.rfftfreq(len(audio), 1 / RATE) * power).sum() / power.sum())


def on(*keys):
    return [SectionEntry(STOP[key].voice_id, (Feed(1),)) for key in keys]


@lru_cache(maxsize=None)
def chord_on(native, key):
    return render(native, [stop_added(key)], section=on(key))


@lru_cache(maxsize=None)
def tutti_level(native) -> float:
    stops = [stop for keyboard in json.loads(LARGE.read_text("utf-8"))["keyboards"]
             for stop in keyboard["voices"]]
    voices = [voice_added(index, *stop) for index, stop in enumerate(stops)]
    assert len(voices) > 30
    return rms(render(native, voices, drawn=range(len(voices))))


@pytest.mark.parametrize("name, family", [
    ("Chamade", "Chamade"), ("Trompette en chamade", "Chamade"), ("Tuba", "Tuba"),
    ("Tuba mirabilis", "Tuba")])
def test_the_names_have_presets(name, family):
    assert suggest(name, "reed", 8).family == family


@pytest.mark.parametrize("key", ["chamade8", "tuba8"])
def test_a_chord_covers_the_tutti_of_the_large_organ(native, key):
    assert rms(chord_on(native, key)) >= tutti_level(native)


def test_the_stops_are_not_wildly_louder_than_needed(native):
    for key in STOP:
        level = rms(chord_on(native, key))
        assert 0.7 * tutti_level(native) <= level <= 2.0 * tutti_level(native), key


def test_the_chamade_is_brighter_than_the_tuba(native):
    assert centroid(chord_on(native, "chamade8")) > 1.25 * centroid(chord_on(native, "tuba8"))


def test_all_five_stops_and_ten_keys_stay_clean(native):
    notes = (36, 43, 48, 55, 60, 64, 67, 72, 76, 84)
    voices = [stop_added(key) for key in STOP]
    audio = render(native, voices, section=on(*STOP), notes=notes, master=1.0)
    assert np.isfinite(audio).all()
    assert 0.3 < np.abs(audio).max() <= 1.0
