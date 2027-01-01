"""Width per voice and placement per keyboard in the core."""
import pickle

import pytest

from sound.core import SoundEngineCore
from sound.native_mixer import DEFAULT_GAIN
from sound.protocol import (
    DrawnState, FullSync, KeyboardPlacement, KeyboardsChanged, NoteEvent,
    PlacementChanged, SettingsChanged, TuningChanged, VoiceAdded, VoiceChanged,
)
from sound.spatial import NEUTRAL_CUES, Placement, bus_cues, pipe_pan
from tests.sound.fakes import MixerFactory

VOICE = VoiceAdded(1, "Principal", "principal", "8")
KEYBOARDS = KeyboardsChanged((("L", 1, (1,)), ("R", 2, (1,))))
PLACEMENT = PlacementChanged((
    KeyboardPlacement("L", "left", "middle", "middle", False),
    KeyboardPlacement("R", "right", "middle", "far", False)))


def make_core(width=0, placement=PLACEMENT):
    factory = MixerFactory()
    core = SoundEngineCore(factory)
    core.handle(FullSync((VoiceAdded(1, "Principal", "principal", "8", width=width),),
                         KEYBOARDS, DrawnState(frozenset({1})), placement=placement))
    return core, factory


def press(core, note=60):
    core.handle(NoteEvent(1, note, True))
    core.handle(NoteEvent(2, note, True))


def starts_and_stops(mixer):
    return [c[0] for c in mixer.calls if c[0] in ("on", "off", "remove_sources")]


def changed(width):
    return VoiceChanged(1, "Principal", "principal", "8", width=width)


def test_messages_are_picklable():
    for m in (PLACEMENT, changed(-40), FullSync((VOICE,), KEYBOARDS,
                                                DrawnState(frozenset()), placement=PLACEMENT)):
        assert pickle.loads(pickle.dumps(m)) == m


def test_full_sync_places_the_buses_and_pans_each_note():
    core, f = make_core(width=50)
    assert f.mixer.placements["L"] == bus_cues(Placement("left"))
    assert f.mixer.placements["R"] == bus_cues(Placement("right", depth="far"))
    press(core)
    assert f.mixer.pans[("L", 1, 60)] == pytest.approx(pipe_pan(60, 50, -35.0))
    assert f.mixer.pans[("R", 1, 60)] == pytest.approx(pipe_pan(60, 50, 35.0))


def test_width_change_repans_held_keys_without_restart():
    core, f = make_core()
    press(core)
    before = starts_and_stops(f.mixer)
    core.handle(changed(100))
    assert starts_and_stops(f.mixer) == before
    assert f.mixer.pans[("L", 1, 60)] == pytest.approx(pipe_pan(60, 100, -35.0))
    assert f.mixer.pans[("R", 1, 60)] == pytest.approx(pipe_pan(60, 100, 35.0))
    press(core, 62)
    assert f.mixer.pans[("L", 1, 62)] == pytest.approx(pipe_pan(62, 100, -35.0))


def test_placement_change_repans_and_replaces_cues_without_restart():
    core, f = make_core()
    press(core)
    before = starts_and_stops(f.mixer)
    core.handle(PlacementChanged((
        KeyboardPlacement("L", "center", "top", "near", False),
        PLACEMENT.keyboards[1])))
    assert starts_and_stops(f.mixer) == before
    assert f.mixer.placements["L"] == bus_cues(Placement("center", "top", "near"))
    assert f.mixer.pans[("L", 1, 60)] == pytest.approx(pipe_pan(60, 0, 0.0))


def test_keyboard_without_placement_is_neutral():
    core, f = make_core(placement=PlacementChanged(()))
    press(core)
    assert f.mixer.placements.get("L", NEUTRAL_CUES) == NEUTRAL_CUES
    assert f.mixer.pans[("L", 1, 60)] == pytest.approx(pipe_pan(60, 0, 0.0))


@pytest.mark.parametrize("message", [SettingsChanged(48000, 256, 1.0),
                                     TuningChanged(415.0, "equal")])
def test_a_new_mixer_gets_width_and_placement_again(message):
    core, f = make_core(width=30)
    press(core)
    core.handle(message)
    assert len(f.created) > 1
    assert f.mixer.placements["R"] == bus_cues(Placement("right", depth="far"))
    assert f.mixer.pans[("R", 1, 60)] == pytest.approx(pipe_pan(60, 30, 35.0))


def test_synth_pedal_plays_louder():
    placement = PlacementChanged((
        KeyboardPlacement("L", "center", "bottom", "middle", True),
        PLACEMENT.keyboards[1]))
    core, f = make_core(placement=placement)
    press(core)
    assert f.mixer.gains[("L", 1, 60)] == pytest.approx(DEFAULT_GAIN * 10 ** (3 / 20))
    assert f.mixer.gains[("R", 1, 60)] == DEFAULT_GAIN


def test_no_placement_means_no_pedal_boost():
    core, f = make_core(placement=PlacementChanged(()))
    press(core)
    assert f.mixer.gains[("L", 1, 60)] == DEFAULT_GAIN


def test_pedal_volume_scales_only_the_pedal_bus():
    placement = PlacementChanged((
        KeyboardPlacement("L", "center", "bottom", "middle", True),
        PLACEMENT.keyboards[1]))
    core, f = make_core(placement=placement)
    core.handle(SettingsChanged(48000, 2048, 0.8))
    press(core)
    pedal, manual = f.mixer.placements["L"].gain, f.mixer.placements["R"].gain
    f.mixer.calls.clear()
    core.handle(SettingsChanged(48000, 2048, 0.8, pedal_volume_db=-6.0))
    assert f.mixer.placements["L"].gain == pytest.approx(pedal * 10 ** (-6 / 20))
    assert f.mixer.placements["R"].gain == manual
    assert starts_and_stops(f.mixer) == []
