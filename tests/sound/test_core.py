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
    assert [c[0] for c in calls] == ["off", "remove_sources", "set_param_block", "on"]
    assert calls[0][1] == calls[3][1] == ("GO", 1, 60)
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


def test_rate_only_change_is_a_modulation_change():
    core, f = make_core(keyboards=TWO)
    core.handle(modulation(("GO", None, True, None), ("SW", None, True, None)))
    before = len(modulation_calls(f.mixer))
    core.handle(modulation(("GO", None, True, 6.5), ("SW", None, True, None)))
    assert modulation_calls(f.mixer)[before:] == [("GO", None, True)]
    assert f.mixer.tremolo_rates["GO"] == 6.5


def test_depth_only_change_reaches_the_mixer():
    core, f = make_core(keyboards=TWO)
    core.handle(modulation(("GO", None, True), ("SW", None, True)))
    before = len(modulation_calls(f.mixer))
    core.handle(modulation(("GO", None, True, None, 30.0), ("SW", None, True)))
    assert modulation_calls(f.mixer)[before:] == [("GO", None, True)]
    assert f.mixer.tremolo_depths["GO"] == 30.0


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


# -- synth voices, live blocks, removal, prewarm ---------------------------

from sound.synth.params import live_block  # noqa: E402


def calls_named(f, name):
    return [c for c in f.mixer.calls if c[0] == name]


def test_voice_added_sends_its_live_block_without_glide():
    core, f = make_core(voices=(), keyboards=(), drawn=())
    core.handle(VoiceAdded(1, "P", "principal", "8", synth=(("brightness", 0.9),)))
    (call,) = calls_named(f, "set_param_block")
    assert call[1] == 1 and call[3] is False
    assert call[2] == pytest.approx(live_block("principal", {"brightness": 0.9}))


def test_param_only_change_updates_the_block_without_restarting():
    core, f = make_core()
    core.handle(NoteEvent(1, 60, True))
    before = len(f.mixer.calls)
    core.handle(VoiceChanged(1, "Principal", "principal", "8", synth=(("brightness", 0.9),)))
    calls = f.mixer.calls[before:]
    assert [c[0] for c in calls] == ["set_param_block"]
    assert calls[0][3] is True
    assert calls[0][2] == pytest.approx(live_block("principal", {"brightness": 0.9}))


def test_rebuild_removes_the_voice_sources():
    mix = VoiceAdded(1, "Mix", "mixture", "2")
    core, f = make_core(voices=(mix, QUINT), drawn=(1, 2))
    core.handle(NoteEvent(1, 60, True))
    before = len(f.mixer.calls)
    core.handle(VoiceChanged(1, "Mix", "mixture", "2", synth=(("choruses", 5),)))
    calls = f.mixer.calls[before:]
    names = [c[0] for c in calls]
    assert names[:3] == ["off", "remove_sources", "set_param_block"]
    assert calls[2][3] is False and names[3] == "on"
    pred = f.mixer.removed[-1]
    assert pred(("synth", 1, 60, 4)) and pred(("table", 1, 60, object()))
    assert not pred(("synth", 2, 60, 0))
    assert len(calls[3][2].ranks) == 5


def test_voice_removed_frees_its_sources():
    core, f = make_core()
    core.handle(NoteEvent(1, 60, True))
    core.handle(VoiceRemoved(1))
    pred = f.mixer.removed[-1]
    assert pred(("synth", 1, 60, 0)) and not pred(("synth", 2, 60, 0))


def test_new_mixer_resends_blocks_after_modulation():
    core, f = make_core()
    core.handle(ModulationChanged((KeyboardModulation("GO", 64, True),)))
    core.handle(NoteEvent(1, 60, True))
    core.handle(SettingsChanged(48000, 256, 1.0))
    names = [c[0] for c in f.mixer.calls]  # the new mixer's calls
    assert names.index("set_modulation") < names.index("set_param_block") < names.index("on")
    assert [c[3] for c in calls_named(f, "set_param_block")] == [False] * 3


def test_drawn_voices_are_prewarmed_in_idle_time():
    core, f = make_core(drawn=())
    core.handle(DrawnState(frozenset({1})))
    assert core.idle(10.0) is False
    prepared = calls_named(f, "prepare")
    assert len(prepared) == 61
    assert sorted(p[1].note for p in prepared) == list(range(36, 97))
    assert core.idle(10.0) is False and len(calls_named(f, "prepare")) == 61


def test_idle_never_exceeds_its_budget():
    clock = [0.0]
    factory = MixerFactory()
    core = SoundEngineCore(factory, clock=lambda: clock[0])
    core.handle(PRINCIPAL)
    core.handle(KeyboardsChanged((("GO", 1, (1,)),)))
    core.handle(DrawnState(frozenset({1})))
    orig = factory.mixer.prepare

    def slow(pipe):
        clock[0] += 0.001
        orig(pipe)

    factory.mixer.prepare = slow
    assert core.idle(0.004) is True
    assert len([c for c in factory.mixer.calls if c[0] == "prepare"]) <= 5


def test_undrawn_voice_leaves_the_prewarm_queue():
    core, f = make_core(drawn=(1,))
    core.handle(DrawnState(frozenset()))
    assert core.idle(10.0) is False
    assert calls_named(f, "prepare") == []


# -- reverb ---------------------------------------------------------------

def reverb_core(resolver=None):
    from sound.protocol import ReverbChanged  # noqa: F401 - imported for the tests below
    calls = []

    def default(reverb_id, rate):
        calls.append((reverb_id, rate))
        return ([0.5, 0.0], [0.25, 0.0]) if reverb_id.startswith("builtin:") else None

    factory = MixerFactory()
    core = SoundEngineCore(factory, reverb_resolver=resolver or default)
    core.handle(SettingsChanged(48000, 512, 1.0))
    return core, factory, calls


def reverb_calls(factory):
    return [c for c in factory.mixer.calls
            if c[0] in ("set_reverb", "clear_reverb", "set_mix")]


def test_reverb_applies_the_room_and_levels():
    from sound.protocol import ReverbChanged
    core, factory, calls = reverb_core()
    core.handle(ReverbChanged("builtin:small", 100, 35))
    assert reverb_calls(factory) == [("set_reverb", 2, 2), ("set_mix", 1.0, 0.35)]
    assert calls == [("builtin:small", 48000)]


def test_reverb_level_change_does_not_reload_the_impulse():
    from sound.protocol import ReverbChanged
    core, factory, calls = reverb_core()
    core.handle(ReverbChanged("builtin:small", 100, 35))
    core.handle(ReverbChanged("builtin:small", 80, 50))
    assert [c[0] for c in reverb_calls(factory)] == ["set_reverb", "set_mix", "set_mix"]
    assert reverb_calls(factory)[-1] == ("set_mix", 0.8, 0.5)
    assert len(calls) == 1


def test_reverb_none_clears():
    from sound.protocol import ReverbChanged
    core, factory, _ = reverb_core()
    core.handle(ReverbChanged("builtin:large", 100, 35))
    core.handle(ReverbChanged("none", 100, 35))
    assert ("clear_reverb",) in reverb_calls(factory)


def test_reverb_none_from_the_start_sends_nothing():
    from sound.protocol import ReverbChanged
    core, factory, _ = reverb_core()
    core.handle(ReverbChanged("none", 100, 0))
    assert reverb_calls(factory) == []


def test_unknown_or_failing_room_falls_back_to_none():
    from sound.protocol import ReverbChanged

    def boom(reverb_id, rate):
        raise OSError("unreadable")

    core, factory, _ = reverb_core(boom)
    core.handle(ReverbChanged("library:gone", 100, 40))
    assert not any(c[0] == "set_reverb" for c in reverb_calls(factory))
    core, factory, _ = reverb_core()
    core.handle(ReverbChanged("library:gone", 100, 40))
    assert not any(c[0] == "set_reverb" for c in reverb_calls(factory))


def test_reverb_in_full_sync():
    from sound.protocol import ReverbChanged
    core, factory, calls = reverb_core()
    core.handle(FullSync((), KeyboardsChanged(()), DrawnState(frozenset()),
                         reverb=ReverbChanged("builtin:medium", 90, 20)))
    assert ("set_reverb", 2, 2) in reverb_calls(factory)
    assert reverb_calls(factory)[-1] == ("set_mix", 0.9, 0.2)


def test_reverb_is_rebuilt_at_a_new_sample_rate():
    from sound.protocol import ReverbChanged
    core, factory, calls = reverb_core()
    core.handle(ReverbChanged("builtin:small", 100, 35))
    core.handle(SettingsChanged(44100, 512, 1.0))
    assert calls == [("builtin:small", 48000), ("builtin:small", 44100)]
    assert any(c[0] == "set_reverb" for c in factory.mixer.calls)  # on the new mixer


def test_reverb_message_pickles():
    from sound.protocol import ReverbChanged
    msg = ReverbChanged("library:x", 10, 20)
    assert pickle.loads(pickle.dumps(msg)) == msg


def test_dropping_a_detune_restarts_the_held_note_at_concert_pitch():
    core, f = make_core(voices=(VoiceAdded(1, "P", "principal", "8", synth=(("detune_cents", 7.0),)),), drawn=(1,))
    core.handle(NoteEvent(1, 69, True))
    core.handle(VoiceChanged(1, "P", "principal", "8"))
    on = [c for c in f.mixer.calls if c[0] == "on"]
    assert on[-1][2].frequency == pytest.approx(440.0)
    assert on[0][2].frequency == pytest.approx(440.0 * 2 ** (7 / 1200))


FIT = tuple((3.0,) * 32 for _ in range(6))
FITTED = VoiceAdded(1, "Principal", "principal", "8", correction=FIT)


def test_added_voice_gets_its_correction():
    core, f = make_core(voices=(FITTED, QUINT))
    core.handle(NoteEvent(1, 60, True))
    assert f.mixer.sounding[("GO", 1, 60)].correction == FIT
    assert f.mixer.sounding[("GO", 2, 60)].correction is None
    assert pickle.loads(pickle.dumps(FITTED)) == FITTED


@pytest.mark.parametrize("before, after", [((), FIT), (FIT, ())])
def test_changed_correction_rebuilds_and_restarts_held_keys(before, after):
    core, f = make_core(voices=(VoiceAdded(1, "Principal", "principal", "8", correction=before),))
    core.handle(NoteEvent(1, 60, True))
    start = len(f.mixer.calls)
    core.handle(VoiceChanged(1, "Principal", "principal", "8", correction=after))
    names = [c[0] for c in f.mixer.calls[start:]]
    assert names == ["off", "remove_sources", "set_param_block", "on"]
    assert f.mixer.sounding[("GO", 1, 60)].correction == (after or None)


def test_unchanged_correction_keeps_sources():
    core, f = make_core(voices=(FITTED,))
    core.handle(NoteEvent(1, 60, True))
    start = len(f.mixer.calls)
    core.handle(VoiceChanged(1, "Principal", "principal", "8",
                             synth=(("brightness", 0.9),), correction=FIT))
    assert [c[0] for c in f.mixer.calls[start:]] == ["set_param_block"]


def test_change_of_an_unknown_voice_keeps_its_correction():
    core, f = make_core(voices=())
    core.handle(VoiceChanged(1, "Principal", "principal", "8", correction=FIT))
    core.handle(NoteEvent(1, 60, True))
    assert f.mixer.sounding[("GO", 1, 60)].correction == FIT


def test_full_sync_carries_corrections():
    core, f = make_core(voices=())
    core.handle(FullSync((FITTED,), KeyboardsChanged((("GO", 1, (1,)),)),
                         DrawnState(frozenset({1}))))
    core.handle(NoteEvent(1, 60, True))
    assert f.mixer.sounding[("GO", 1, 60)].correction == FIT


def test_new_high_note_slope_rebuilds_pipes():
    from sound.synth import balance
    core, f = make_core()
    core.handle(SettingsChanged(48000, 2048, 0.8))
    core.handle(NoteEvent(1, 84, True))
    first = f.mixer
    try:
        core.handle(SettingsChanged(48000, 2048, 0.8, high_note_db=2.0))
        assert f.mixer is first
        core.handle(SettingsChanged(48000, 2048, 0.8, high_note_db=0.0))
        assert first.closed and f.mixer is not first and f.mixer.sounding
        assert balance.level_db(4000.0) == 0.0
    finally:
        balance.set_high_note_db(balance.DEFAULT_HIGH_NOTE_DB)


def test_reverb_width_reaches_the_mixer_when_it_changes():
    from sound.protocol import ReverbChanged
    core, factory, _ = reverb_core()
    core.handle(ReverbChanged("builtin:small", 100, 35))
    core.handle(ReverbChanged("builtin:small", 80, 35))
    core.handle(ReverbChanged("builtin:small", 80, 35, 100))
    # The default width goes to the first mixer, at construction: the engine
    # keeps it when the mixer is replaced, so look at every mixer.
    assert [c for mixer in factory.created for c in mixer.calls
            if c[0] == "set_reverb_width"] == [
        ("set_reverb_width", 1.4), ("set_reverb_width", 1.0)]
