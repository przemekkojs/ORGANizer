import pickle
from fractions import Fraction

import pytest

from sound.core import SoundEngineCore, parse_footage
from sound.native_mixer import NativeMixer
from sound.protocol import (
    DrawnState, Failed, FullSync, KeyboardModulation, KeyboardsChanged,
    ModulationChanged, NoteEvent, Ready, ReleaseAll, SettingsChanged, Shutdown,
    Stage, Stats, TuningChanged, VoiceAdded, VoiceChanged, VoiceRemoved,
)
from sound.tuning import EQUAL_440, Tuning
from tests.sound.fakes import FakeNativeEngine, MixerFactory

PRINCIPAL = VoiceAdded(1, "Principal", "principal", "8")
QUINT = VoiceAdded(2, "Quint", "flute", "2 2/3")
GAMBA = VoiceAdded(3, "Gamba", "string", "8")


def make_core(voices=(PRINCIPAL, QUINT, GAMBA), keyboards=(("GO", 1, (1, 2, 3)),),
              drawn=(1, 2)):
    factory = MixerFactory()
    core = SoundEngineCore(factory)
    for v in voices:
        core.handle(v)
    core.handle(KeyboardsChanged(tuple(keyboards)))
    core.handle(DrawnState(frozenset(drawn)))
    return core, factory


def test_parse_footage():
    assert parse_footage("2 2/3") == Fraction(8, 3)
    assert parse_footage("8") == Fraction(8)
    assert parse_footage("1 3/5") == Fraction(8, 5)
    assert parse_footage(None) is None
    assert parse_footage("") is None
    assert parse_footage("eight") is None


def test_messages_are_frozen_and_picklable():
    msgs = [PRINCIPAL, VoiceChanged(1, "P", "principal", None), VoiceRemoved(1),
            KeyboardsChanged((("GO", 1, (1, 2)),)), DrawnState(frozenset({1})),
            NoteEvent(1, 60, True), SettingsChanged(48000, 128, 0.5), Shutdown(),
            FullSync((PRINCIPAL,), KeyboardsChanged(()), DrawnState(frozenset())),
            Stage("compiling", 0.5), Ready(), Failed("x"), Stats(3, 0),
            TuningChanged(415.0, "equal"),
            ModulationChanged((KeyboardModulation("GO", 64, True),))]
    for m in msgs:
        assert pickle.loads(pickle.dumps(m)) == m
    with pytest.raises(Exception):
        PRINCIPAL.name = "other"


def test_release_all_releases_held_notes_and_keeps_registry():
    core, f = make_core()
    core.handle(NoteEvent(1, 60, True))
    core.handle(NoteEvent(1, 64, True))
    assert f.mixer.sounding
    core.handle(ReleaseAll())
    assert f.mixer.sounding == {}
    assert len(f.created) == 1  # same mixer: pipes ramp out, no click
    # Held table cleared: a late Note Off is ignored, the same key re-sounds.
    core.handle(NoteEvent(1, 60, False))
    core.handle(DrawnState(frozenset({1, 2, 3})))
    assert f.mixer.sounding == {}
    core.handle(NoteEvent(1, 60, True))
    assert set(f.mixer.sounding) == {("GO", 1, 60), ("GO", 2, 60), ("GO", 3, 60)}
    assert pickle.loads(pickle.dumps(ReleaseAll())) == ReleaseAll()


def test_note_on_starts_drawn_voices_with_footage_pitch():
    core, f = make_core()
    core.handle(NoteEvent(1, 60, True))
    m = f.mixer
    assert set(m.sounding) == {("GO", 1, 60), ("GO", 2, 60)}
    assert m.frequency(("GO", 2, 60)) / m.frequency(("GO", 1, 60)) == pytest.approx(3.0)
    assert m.frequency(("GO", 1, 60)) == pytest.approx(261.63, abs=0.01)


def test_undrawn_voice_not_started():
    core, f = make_core()
    core.handle(NoteEvent(1, 60, True))
    assert ("GO", 3, 60) not in f.mixer.sounding


def test_drawing_while_held_starts_and_undrawing_releases():
    core, f = make_core()
    core.handle(NoteEvent(1, 60, True))
    core.handle(DrawnState(frozenset({1, 2, 3})))
    assert ("GO", 3, 60) in f.mixer.sounding
    core.handle(DrawnState(frozenset({1, 3})))
    assert set(f.mixer.sounding) == {("GO", 1, 60), ("GO", 3, 60)}
    assert ("off", ("GO", 2, 60)) in f.mixer.calls


def test_note_off_releases_all_pipes_of_key():
    core, f = make_core()
    core.handle(NoteEvent(1, 60, True))
    core.handle(NoteEvent(1, 62, True))
    core.handle(NoteEvent(1, 60, False))
    assert set(f.mixer.sounding) == {("GO", 1, 62), ("GO", 2, 62)}
    # Released key does not come back when the drawn state changes.
    core.handle(DrawnState(frozenset({1, 2, 3})))
    assert set(f.mixer.sounding) == {("GO", 1, 62), ("GO", 2, 62), ("GO", 3, 62)}


def test_duplicate_and_unknown_note_events_are_noops():
    core, f = make_core()
    core.handle(NoteEvent(1, 60, True))
    before = list(f.mixer.calls)
    core.handle(NoteEvent(1, 60, True))   # already held
    core.handle(NoteEvent(1, 61, False))  # never held
    core.handle(NoteEvent(5, 60, True))   # no keyboard on channel 5
    core.handle(NoteEvent(5, 60, False))
    assert f.mixer.calls == before
    core.handle(NoteEvent(1, 60, False))
    calls = list(f.mixer.calls)
    core.handle(NoteEvent(1, 60, False))  # duplicate off
    assert f.mixer.calls == calls
    assert f.mixer.sounding == {}


def test_voice_changed_footage_restarts_at_new_pitch():
    core, f = make_core()
    core.handle(NoteEvent(1, 60, True))
    old = f.mixer.frequency(("GO", 1, 60))
    core.handle(VoiceChanged(1, "Principal", "principal", "4"))
    assert ("off", ("GO", 1, 60)) in f.mixer.calls
    assert f.mixer.frequency(("GO", 1, 60)) == pytest.approx(2 * old)
    assert ("GO", 2, 60) in f.mixer.sounding


def test_voice_rename_only_does_not_restart():
    core, f = make_core()
    core.handle(NoteEvent(1, 60, True))
    before = list(f.mixer.calls)
    core.handle(VoiceChanged(1, "Prinzipal", "principal", "8"))
    assert f.mixer.calls == before


def test_keyboard_channel_change_releases():
    core, f = make_core()
    core.handle(NoteEvent(1, 60, True))
    core.handle(KeyboardsChanged((("GO", 2, (1, 2, 3)),)))
    assert f.mixer.sounding == {}
    assert ("off", ("GO", 1, 60)) in f.mixer.calls
    core.handle(NoteEvent(2, 64, True))
    assert set(f.mixer.sounding) == {("GO", 1, 64), ("GO", 2, 64)}
    core.handle(NoteEvent(1, 60, False))  # old channel: ignored
    assert set(f.mixer.sounding) == {("GO", 1, 64), ("GO", 2, 64)}


def test_keyboard_voice_list_change_releases_and_restarts_valid():
    core, f = make_core()
    core.handle(NoteEvent(1, 60, True))
    core.handle(KeyboardsChanged((("GO", 1, (1,)),)))
    assert set(f.mixer.sounding) == {("GO", 1, 60)}
    assert ("off", ("GO", 1, 60)) in f.mixer.calls
    assert ("off", ("GO", 2, 60)) in f.mixer.calls
    assert f.mixer.calls[-1][0] == "on"


def test_unchanged_keyboards_do_not_restart():
    core, f = make_core()
    core.handle(NoteEvent(1, 60, True))
    before = list(f.mixer.calls)
    core.handle(KeyboardsChanged((("GO", 1, (1, 2, 3)),)))
    assert f.mixer.calls == before


def test_voice_in_two_keyboards():
    core, f = make_core(keyboards=(("GO", 1, (1,)), ("SW", 2, (1, 2))))
    core.handle(NoteEvent(1, 60, True))
    core.handle(NoteEvent(2, 60, True))
    assert set(f.mixer.sounding) == {("GO", 1, 60), ("SW", 1, 60), ("SW", 2, 60)}


def test_full_sync_releases_all_and_rebuilds():
    core, f = make_core()
    core.handle(NoteEvent(1, 60, True))
    core.handle(FullSync(voices=(GAMBA,),
                         keyboards=KeyboardsChanged((("SW", 3, (3,)),)),
                         drawn=DrawnState(frozenset({3}))))
    assert ("release_all",) in f.created[0].calls
    assert f.mixer.sounding == {}
    core.handle(NoteEvent(1, 60, True))
    assert f.mixer.sounding == {}
    core.handle(NoteEvent(3, 60, True))
    assert set(f.mixer.sounding) == {("SW", 3, 60)}
    # Old voices are gone.
    core.handle(KeyboardsChanged((("SW", 3, (1, 3)),)))
    core.handle(DrawnState(frozenset({1, 3})))
    assert set(f.mixer.sounding) == {("SW", 3, 60)}


def test_removing_voice_releases_and_drops_it():
    core, f = make_core()
    core.handle(NoteEvent(1, 60, True))
    core.handle(VoiceRemoved(2))
    assert ("off", ("GO", 2, 60)) in f.mixer.calls
    assert set(f.mixer.sounding) == {("GO", 1, 60)}
    core.handle(NoteEvent(1, 62, True))
    assert set(f.mixer.sounding) == {("GO", 1, 60), ("GO", 1, 62)}
    # Re-adding it while drawn and held starts it again.
    core.handle(QUINT)
    assert ("GO", 2, 62) in f.mixer.sounding


def test_invalid_footage_plays_as_eight_foot():
    core, f = make_core(voices=(PRINCIPAL, VoiceAdded(2, "X", "flute", "bogus")))
    core.handle(NoteEvent(1, 60, True))
    assert f.mixer.frequency(("GO", 2, 60)) == pytest.approx(f.mixer.frequency(("GO", 1, 60)))


def test_reuses_cached_pipe_objects():
    core, f = make_core()
    core.handle(NoteEvent(1, 60, True))
    first = f.mixer.sounding[("GO", 1, 60)]
    core.handle(NoteEvent(1, 60, False))
    core.handle(NoteEvent(1, 60, True))
    assert f.mixer.sounding[("GO", 1, 60)] is first


def test_settings_same_rate_updates_mixer_in_place():
    core, f = make_core()
    rate = f.mixer.sample_rate
    core.handle(SettingsChanged(rate, 64, 0.5))
    assert len(f.created) == 1
    assert f.mixer.max_polyphony == 64
    assert f.mixer.master == 0.5


def test_settings_new_rate_recreates_mixer_and_restarts_held():
    core, f = make_core()
    core.handle(NoteEvent(1, 60, True))
    old = f.mixer
    core.handle(SettingsChanged(48000, 64, 0.5))
    assert len(f.created) == 2
    new = f.mixer
    assert (new.sample_rate, new.max_polyphony, new.master) == (48000, 64, 0.5)
    assert set(new.sounding) == {("GO", 1, 60), ("GO", 2, 60)}
    assert new.sounding[("GO", 1, 60)].sample_rate == 48000
    assert ("release_all",) in old.calls


def test_full_sync_replaces_and_closes_the_mixer():
    core, f = make_core()
    core.handle(SettingsChanged(f.mixer.sample_rate, 64, 0.5))
    core.handle(FullSync(voices=(GAMBA,), keyboards=KeyboardsChanged(()),
                         drawn=DrawnState(frozenset())))
    assert len(f.created) == 2
    assert f.created[-2].closed is True
    assert (f.mixer.closed, f.mixer.max_polyphony, f.mixer.master) == (False, 64, 0.5)


def test_new_rate_closes_the_old_mixer():
    core, f = make_core()
    core.handle(SettingsChanged(48000, 64, 0.5))
    assert f.created[0].closed is True
    assert f.mixer.closed is False


def test_voice_removed_frees_its_sources():
    core, f = make_core()
    core.handle(NoteEvent(1, 60, True))
    core.handle(VoiceRemoved(2))
    (predicate,) = f.mixer.removed
    assert predicate(("table", 2, 60, object()))
    assert not predicate(("table", 1, 60, object()))
    calls = f.mixer.calls
    assert calls.index(("off", ("GO", 2, 60))) < calls.index(("remove_sources",))


def test_type_change_frees_the_old_sources_and_restarts_held_notes():
    core, f = make_core()
    core.handle(NoteEvent(1, 60, True))
    before = len(f.mixer.calls)
    core.handle(VoiceChanged(1, "Principal", "flute", "8"))
    calls = f.mixer.calls[before:]
    assert [c[0] for c in calls] == ["off", "remove_sources", "on"]
    assert calls[0][1] == calls[2][1] == ("GO", 1, 60)
    (predicate,) = f.mixer.removed
    assert predicate(("table", 1, 60, object()))
    assert not predicate(("table", 2, 60, object()))


def test_shutdown_releases_all():
    core, f = make_core()
    core.handle(NoteEvent(1, 60, True))
    core.handle(Shutdown())
    assert f.mixer.sounding == {}
    assert core.shut_down


TWO = (("GO", 1, (1,)), ("SW", 2, (1,)))


def modulation(*entries):
    return ModulationChanged(tuple(KeyboardModulation(*e) for e in entries))


def modulation_calls(mixer):
    return [c[1:] for c in mixer.calls if c[0] == "set_modulation"]


def test_tuning_change_closes_the_old_mixer_and_restarts_held_notes():
    core, f = make_core()
    core.handle(NoteEvent(1, 69, True))
    core.handle(TuningChanged(415.0, "equal"))
    assert len(f.created) == 2 and f.created[-2].closed
    assert f.mixer.frequency(("GO", 1, 69)) == pytest.approx(415.0)
    assert core.tuning == Tuning(415.0, "equal")


def test_same_tuning_is_a_noop():
    core, f = make_core()
    core.handle(TuningChanged(440.0, "equal"))
    assert len(f.created) == 1 and core.tuning == EQUAL_440


def test_temperament_reaches_pipe_frequencies():
    core, f = make_core()
    core.handle(NoteEvent(1, 60, True))
    core.handle(TuningChanged(440.0, "meantone4"))
    expected = Tuning(440.0, "meantone4").key_frequency(60)
    assert f.mixer.frequency(("GO", 1, 60)) == pytest.approx(expected)
    # A voice added later is built with the tuning too.
    core.handle(VoiceAdded(3, "Gamba", "string", "8"))
    core.handle(DrawnState(frozenset({3})))
    assert f.mixer.frequency(("GO", 3, 60)) == pytest.approx(expected)


def test_modulation_changes_only_send_differences():
    core, f = make_core(keyboards=TWO)
    core.handle(modulation(("GO", None, False), ("SW", 10, False)))
    before = len(modulation_calls(f.mixer))
    core.handle(modulation(("GO", None, False), ("SW", 20, False)))
    assert modulation_calls(f.mixer)[before:] == [("SW", 20, False)]


def test_new_mixer_reapplies_modulation_before_notes():
    core, f = make_core(keyboards=TWO)
    core.handle(modulation(("GO", None, False), ("SW", 0, True)))
    core.handle(NoteEvent(2, 60, True))
    core.handle(SettingsChanged(48000, 64, 0.5))
    kinds = [c[0] for c in f.mixer.calls]
    assert ("set_modulation", "SW", 0, True) in f.mixer.calls[:kinds.index("on")]
    assert kinds[:2] == ["set_modulation", "set_modulation"]


def test_full_sync_applies_tuning_mode_and_modulation():
    core, f = make_core()
    core.handle(modulation(("GO", 1, True)))
    core.handle(FullSync(
        voices=(PRINCIPAL,), keyboards=KeyboardsChanged((("GO", 1, (1,)),)),
        drawn=DrawnState(frozenset({1})),
        tuning=TuningChanged(432.0, "vallotti"),
        modulation=modulation(("GO", 64, False)), mode="synth"))
    assert core.tuning == Tuning(432.0, "vallotti")
    assert core.mode == "synth"
    assert modulation_calls(f.mixer) == [("GO", 64, False)]  # no stale entry
    core.handle(NoteEvent(1, 69, True))
    assert f.mixer.frequency(("GO", 1, 69)) == pytest.approx(432.0)


def test_modulation_sent_before_its_keyboard_is_applied_when_it_appears():
    core, f = make_core(keyboards=(("GO", 1, (1,)),))
    core.handle(NoteEvent(2, 60, True))
    core.handle(modulation(("GO", None, False), ("SW", 5, False)))
    assert modulation_calls(f.mixer) == [("GO", None, False)]
    core.handle(KeyboardsChanged(TWO))
    assert modulation_calls(f.mixer)[-1] == ("SW", 5, False)


def test_removed_keyboard_releases_its_bus_after_its_notes_and_drops_modulation():
    core, f = make_core(keyboards=TWO)
    core.handle(modulation(("GO", None, False), ("SW", 0, True)))
    core.handle(NoteEvent(2, 60, True))
    core.handle(KeyboardsChanged((TWO[0],)))
    calls = f.mixer.calls
    assert calls.index(("off", ("SW", 1, 60))) < calls.index(("release_bus", "SW"))
    core.handle(SettingsChanged(48000, 64, 0.5))
    assert [c[0] for c in modulation_calls(f.mixer)] == ["GO"]


def test_keyboard_churn_reuses_the_freed_bus():
    engine = FakeNativeEngine()
    core = SoundEngineCore(lambda rate, poly: NativeMixer(engine, rate, poly))
    core.handle(PRINCIPAL)
    core.handle(DrawnState(frozenset({1})))
    boards = [(f"kb{i}", i + 1, (1,)) for i in range(8)]
    core.handle(KeyboardsChanged(tuple(boards)))
    core.handle(modulation(*[(b[0], 0, True) for b in boards]))
    core.handle(NoteEvent(4, 60, True))
    # kb3 is replaced by a new keyboard on its channel, in one message.
    boards[3] = ("new", 4, (1,))
    start = len(engine.named("set_bus_param"))
    core.handle(KeyboardsChanged(tuple(boards)))
    assert engine.named("start")[-1][2] == 3
    reset = {(b, p): v for b, p, v in engine.named("set_bus_param")[start:]}
    assert {b for b, _ in reset} == {3}
    assert (reset[3, 1], reset[3, 3], reset[3, 4]) == (1.0, 0.0, 0.0)
