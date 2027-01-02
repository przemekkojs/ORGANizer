"""The app's harmonizer: settings in the profile and the chords on two keyboards."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from harmonizer.session import Harmonizer  # noqa: E402
from harmonizer.types import Key  # noqa: E402
from organizer.models import OrganState  # noqa: E402
from organizer.models.harmonizer_settings import HarmonizerSettings  # noqa: E402
from tests.test_keyboard_inputs import play, rig, sync  # noqa: E402, F401

PRESS = lambda note: [0x90, note, 64]  # noqa: E731
LIFT = lambda note: [0x80, note, 0]  # noqa: E731


def _organ(rig, bass_device="", enable=True):
    organ, midi = rig
    solo = organ.add_keyboard("Solo", "Manual", "Keys")
    chords = organ.add_keyboard("Chords", "Manual", "Pads")
    bass = organ.add_keyboard("Pedal", "Pedal", bass_device)
    sync(midi)
    organ.set_harmonizer(
        solo=solo.object_id, chords=chords.object_id, bass=bass.object_id)
    midi.sync_couplers_and_wait()
    if enable:
        assert midi.accompaniment.set_enabled(True)
    return organ, midi, (solo.channel, chords.channel, bass.channel)


def _sounding(midi, action):
    """The accompaniment notes on after ``action``, from the note tap."""
    on = set()

    def listen(channel, note, state):
        (on.add if state else on.discard)((channel, note))

    remove = midi.driver.add_virtual_note_listener(listen)
    action()
    remove()
    return on


def test_settings_round_trip_and_default_is_not_written(rig):
    organ, _midi = rig
    assert "harmonizer" not in organ.state.to_dict()
    organ.set_harmonizer(solo="a", tonic=7, mode="minor")
    loaded = OrganState.from_dict(organ.state.to_dict())
    assert loaded.harmonizer == HarmonizerSettings(solo="a", tonic=7, mode="minor")


@pytest.mark.parametrize("junk", [
    "x", [], {"tonic": "C", "mode": "dorian", "solo": 3}, {"tonic": 12}])
def test_junk_reads_as_default(junk):
    from organizer.models.harmonizer_settings import read_harmonizer
    assert read_harmonizer(junk) == HarmonizerSettings()


def test_chord_and_bass_reach_their_keyboards(rig):
    _o, midi, (solo, chords, bass) = _organ(rig)
    expected = Harmonizer(Key(0, "major")).press(76)
    sounding = _sounding(midi, lambda: play(midi, "Keys", PRESS(76)))
    # _sounding sees the inner listener of play() too; only the notes matter.
    assert {(chords, n) for n in expected.inner} <= sounding
    assert (bass, expected.bass) in sounding
    assert _sounding(midi, lambda: play(midi, "Keys", LIFT(76))) == set()


def test_problems_refuse_the_switch(rig):
    organ, midi, _channels = _organ(rig, enable=False)
    first = organ.state.keyboards[0].object_id
    organ.set_harmonizer(chords=first)
    assert midi.accompaniment.problem() == "Choose three keyboards"
    shared = organ.add_keyboard("Echo", "Manual", "Keys")
    organ.set_harmonizer(chords=shared.object_id)
    assert midi.accompaniment.problem() == "The keyboards must be on different channels"
    assert not midi.accompaniment.set_enabled(True)


def test_disabled_adds_nothing(rig):
    _o, midi, (solo, _c, _b) = _organ(rig, enable=False)
    assert play(midi, "Keys", PRESS(76)) == [(solo, 76, True)]


@pytest.mark.parametrize("action", [
    lambda midi: midi.accompaniment.set_enabled(False),
    lambda midi: midi.panic_keyboards(),
    lambda midi: midi.panic_registers(),
    lambda midi: midi._reset_note_inputs(),
    lambda midi: midi.organ_service.set_harmonizer(tonic=2) or midi.accompaniment.sync(),
])
def test_everything_that_ends_it_releases_the_notes(rig, action):
    _o, midi, (_solo, chords, bass) = _organ(rig)
    play(midi, "Keys", PRESS(76))
    released = []
    remove = midi.driver.add_virtual_note_listener(lambda *n: released.append(n))
    action(midi)
    remove()
    # Whatever ends it, no accompaniment key stays held in the driver.
    assert not [k for k in midi.driver._note_holds.held_keys() if k[0] == "\0harmony"]


def test_a_new_state_starts_switched_off(rig):
    organ, midi, _channels = _organ(rig)
    organ.state = OrganState.from_dict(organ.state.to_dict())
    midi.accompaniment.sync()
    assert not midi.accompaniment.enabled


def test_a_failing_algorithm_keeps_the_melody(rig, monkeypatch):
    _o, midi, (solo, _c, _b) = _organ(rig)
    monkeypatch.setattr(Harmonizer, "press", lambda self, note: 1 / 0)
    assert play(midi, "Keys", PRESS(76)) == [(solo, 76, True)]


def test_end_of_phrase_reaches_the_session(rig, monkeypatch):
    _o, midi, _channels = _organ(rig)
    called = []
    monkeypatch.setattr(Harmonizer, "end_phrase", lambda self: called.append(1))
    midi.accompaniment.end_phrase()
    assert called == [1]


def test_a_bass_keyboard_chosen_while_playing_sounds_at_once(rig):
    organ, midi, _channels = _organ(rig)
    other = organ.add_keyboard("Other pedal", "Manual", "")
    organ.set_harmonizer(bass=other.object_id)
    midi.accompaniment.sync()
    sounding = _sounding(midi, lambda: play(midi, "Keys", PRESS(76)))
    assert any(channel == other.channel for channel, _note in sounding)
