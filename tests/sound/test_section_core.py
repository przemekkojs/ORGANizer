"""The Floating Division and the accessories in the core: which pipes sound."""
import edition
from sound.core import SoundEngineCore
from sound.protocol import (
    DrawnState, Feed, FullSync, KeyboardPlacement, KeyboardsChanged, NoteEvent,
    PlacementChanged, ReleaseAll, SectionChanged, SectionEntry, SettingsChanged,
    TuningChanged, UnisonNote, VoiceAdded, VoiceRemoved,
)
from sound.spatial import Placement, bus_cues
from tests.sound.fakes import MixerFactory

PRINCIPAL = VoiceAdded(1, "Principal", "principal", "8")
CHAMADE = VoiceAdded(257, "Chamade", "reed", "8", synthesized=True)
ORAGE = VoiceAdded(262, "Subbass", "flute", "16", synthesized=True)
GRANCASSA = VoiceAdded(266, "Grancassa", "flute", "16", synthesized=True)
BELLS = VoiceAdded(267, "Tubular bells", "flute", "8", synthesized=True)
FIXED = (CHAMADE, ORAGE, GRANCASSA, BELLS)

KEYBOARDS = KeyboardsChanged((("I", 1, (1,)), ("II", 2, ()), ("Ped", 3, ())))
PLACEMENT = PlacementChanged((KeyboardPlacement("Ped", "center", "bottom", "middle", True),))


def make_core(section=(), voices=(PRINCIPAL, *FIXED)):
    factory = MixerFactory()
    core = SoundEngineCore(factory)
    for voice in voices:
        core.handle(voice)
    core.handle(PLACEMENT)
    core.handle(KEYBOARDS)
    core.handle(DrawnState(frozenset()))
    core.handle(SectionChanged(tuple(section)))
    return core, factory


def entry(voice_id, *feeds):
    return SectionEntry(voice_id, tuple(feeds))


def sounding(factory):
    return set(factory.mixer.sounding)


def strikes(factory, key):
    return sum(1 for call in factory.mixer.calls if call[:2] == ("on", key))


def test_two_keyboards_one_note_sounds_once_until_both_release():
    core, f = make_core([entry(257, Feed(1), Feed(2))])
    core.handle(UnisonNote(1, 60, True))
    core.handle(UnisonNote(2, 60, True))
    key = ("floating", 257, 60)
    assert sounding(f) == {key} and strikes(f, key) == 1
    core.handle(UnisonNote(1, 60, False))
    assert sounding(f) == {key} and strikes(f, key) == 1
    core.handle(UnisonNote(2, 60, False))
    assert sounding(f) == set()


def test_the_floating_bus_stands_high_far_and_centre():
    core, f = make_core([entry(257, Feed(1))])
    core.handle(UnisonNote(1, 60, True))
    assert f.mixer.placements["floating"] == bus_cues(Placement("center", "top", "far", False))


def test_switch_off_while_held_stops_the_note():
    core, f = make_core([entry(257, Feed(1))])
    core.handle(UnisonNote(1, 60, True))
    core.handle(SectionChanged((entry(257),)))  # () = off
    assert sounding(f) == set()
    core.handle(SectionChanged((entry(257, Feed(1)),)))  # back on under the held key
    assert sounding(f) == {("floating", 257, 60)}
    core.handle(SectionChanged(()))
    assert sounding(f) == set()


def test_a_coupler_removed_while_held_stops_the_note():
    core, f = make_core([entry(257, Feed(1), Feed(2))])
    core.handle(UnisonNote(2, 62, True))
    core.handle(SectionChanged((entry(257, Feed(1)),)))
    assert sounding(f) == set()


def test_pedal_bells_key_40_sounds_52_once_with_manual_52():
    core, f = make_core([entry(267, Feed(3, 36, 67, 12), Feed(1, 48, 79))])
    key = ("floating", 267, 52)
    core.handle(UnisonNote(3, 40, True))
    assert sounding(f) == {key}
    core.handle(UnisonNote(1, 52, True))
    assert sounding(f) == {key} and strikes(f, key) == 1
    core.handle(UnisonNote(3, 40, False))
    assert sounding(f) == {key}
    core.handle(UnisonNote(1, 52, False))
    assert sounding(f) == set()


def test_keys_outside_a_feed_are_silent():
    core, f = make_core([entry(267, Feed(1, 48, 79))])
    core.handle(UnisonNote(1, 47, True))
    core.handle(UnisonNote(1, 80, True))
    assert sounding(f) == set()


def test_grancassa_any_key_of_the_lowest_octave_and_none_above():
    core, f = make_core([entry(266, Feed(3, 36, 47))])
    key = ("floating", 266, 36)
    core.handle(UnisonNote(3, 48, True))
    assert sounding(f) == set()
    core.handle(UnisonNote(3, 45, True))
    assert sounding(f) == {key}
    core.handle(UnisonNote(3, 38, True))
    assert strikes(f, key) == 1  # still held: no second hit
    core.handle(UnisonNote(3, 45, False))
    core.handle(UnisonNote(3, 38, False))
    core.handle(UnisonNote(3, 38, True))
    assert strikes(f, key) == 2  # one hit per press


def test_orage_sounds_three_pipes_with_no_key():
    core, f = make_core([entry(262, Feed(3))])
    assert sounding(f) == {("Ped", 262, 36), ("Ped", 262, 37), ("Ped", 262, 38)}
    core.handle(SectionChanged(()))
    assert sounding(f) == set()


def test_release_all_keeps_drones():
    core, f = make_core([entry(262, Feed(3)), entry(257, Feed(1))])
    core.handle(UnisonNote(1, 60, True))
    core.handle(ReleaseAll())
    assert sounding(f) == {("Ped", 262, 36), ("Ped", 262, 37), ("Ped", 262, 38)}
    core.handle(SectionChanged((entry(257, Feed(1)),)))
    assert sounding(f) == set()  # the unison hold was forgotten


def test_keyboard_events_alone_do_not_play_fixed_voices():
    core, f = make_core([entry(257, Feed(1))])
    core.handle(DrawnState(frozenset({1})))
    core.handle(NoteEvent(1, 60, True))
    assert sounding(f) == {("I", 1, 60)}


def test_a_removed_keyboard_forgets_its_unison_holds():
    core, f = make_core([entry(257, Feed(1), Feed(2))])
    core.handle(UnisonNote(2, 60, True))
    core.handle(KeyboardsChanged((("I", 1, (1,)), ("Ped", 3, ()))))
    assert sounding(f) == set()


def test_a_removed_fixed_voice_goes_silent():
    core, f = make_core([entry(257, Feed(1))])
    core.handle(UnisonNote(1, 60, True))
    core.handle(VoiceRemoved(257))
    assert sounding(f) == set()


def test_sample_rate_change_restores_drones_and_held_notes():
    core, f = make_core([entry(262, Feed(3)), entry(257, Feed(1))])
    core.handle(UnisonNote(1, 60, True))
    wanted = sounding(f)
    assert len(wanted) == 4
    core.handle(SettingsChanged(48000, 256, 1.0))
    assert len(f.created) == 2 and sounding(f) == wanted
    assert "floating" in f.mixer.placements
    core.handle(TuningChanged(415.0, "equal"))
    assert len(f.created) == 3 and sounding(f) == wanted


def test_full_sync_starts_drones_and_clears_holds():
    core, f = make_core([entry(257, Feed(1))])
    core.handle(UnisonNote(1, 60, True))
    core.handle(FullSync(FIXED, KEYBOARDS, DrawnState(frozenset()), placement=PLACEMENT,
                         section=(entry(262, Feed(3)), entry(257, Feed(1)))))
    assert sounding(f) == {("Ped", 262, 36), ("Ped", 262, 37), ("Ped", 262, 38)}


def test_switched_on_stops_are_prewarmed():
    core, f = make_core([entry(257, Feed(1))])
    while core.idle(1.0):
        pass
    prepared = [call[1] for call in f.mixer.calls if call[0] == "prepare"]
    assert len(prepared) >= 61


def test_synth_only_edition_builds_fixed_voices(monkeypatch):
    monkeypatch.setattr(edition, "SAMPLER", False)
    core, f = make_core([entry(262, Feed(3)), entry(257, Feed(1))])
    core.handle(UnisonNote(1, 60, True))
    assert len(sounding(f)) == 4


def test_a_removed_pedal_keyboard_gets_no_new_orage():
    core, f = make_core([entry(262, Feed(3))])
    assert ("Ped", 262, 36) in sounding(f)
    core.handle(KeyboardsChanged((("I", 1, (1,)), ("II", 2, ()))))
    calls = f.mixer.calls
    released = calls.index(("release_bus", "Ped"))
    assert not [c for c in calls[released:] if c[0] == "on" and c[1][0] == "Ped"]


def _sounding(core, feeds, notes):
    core._section.set_entries((SectionEntry(257, feeds),))
    for channel, note in notes:
        core._section.note(UnisonNote(channel, note, True, True))
    return core._section.pitches(257)


def test_a_melody_feed_takes_the_highest_key():
    core, _ = make_core()
    notes = [(1, 60), (1, 64), (1, 67)]
    assert _sounding(core, (Feed(1, direct=True, melody=True),), notes) == [67]
    assert _sounding(core, (Feed(1, direct=True, bass=True),), notes) == [60]
    assert _sounding(core, (Feed(1, direct=True, bass=True, melody=True),), notes) == [60, 67]


def test_each_channel_has_its_own_outer_key():
    core, _ = make_core()
    notes = [(1, 60), (1, 67), (2, 40), (2, 45)]
    feeds = (Feed(1, direct=True, melody=True), Feed(2, direct=True, melody=True))
    assert _sounding(core, feeds, notes) == [45, 67]
