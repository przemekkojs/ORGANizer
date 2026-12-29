"""Noise voices: blower, stop action and key action."""
import threading

import pytest

from sound.native import load_native
from sound.protocol import (DrawnState, FullSync, KeyboardPlacement, KeyboardsChanged, NoteEvent,
                            PlacementChanged, ReleaseAll, SamplerConfig, VoiceChanged, VoiceAdded,
                            VoiceSample)
from sound.sample_loader import LoadJob, SampleLoader, SamplesLoaded
from sound.sampler_voice import LoadedLayer, LoadedVoice, SamplerVoice
from sound.samples import plan_voice
from sound.tuning import EQUAL_440
from tests.sound.fakes import FakeNativeEngine
from tests.sound.test_core_sampler import SRC, Rig
from tests.voicelib.realism_set import make_realism_set
from voicelib.importer import ImportChoices, run_import
from voicelib.library import Library
from voicelib.preview import build_preview
from voicelib.source import SampleSetSource


@pytest.fixture(scope="module")
def library(tmp_path_factory):
    root = tmp_path_factory.mktemp("noises")
    definition = make_realism_set(root / "set")
    library = Library(root / "library")
    preview = build_preview(SampleSetSource.installed(root / "set"), definition)
    run_import(preview, ImportChoices(frozenset(v.stop_id for v in preview.voices)), library)
    return library


def _role(library, role):
    return next(r for r in library.voices()[0] if r.noise_role == role)


def _plan(library, role, **kwargs):
    ref = _role(library, role)
    return plan_voice(library.load_voice(ref.rel_path), ref.rel_path, library, 16,
                      noise_role=role, **kwargs)


def _first(plan):
    return plan.keys[min(plan.keys)][0]


@pytest.mark.parametrize("role", ["key", "stop"])
def test_a_one_shot_noise_has_no_loop_and_keeps_its_release_apart(library, role):
    layer = _first(_plan(library, role))
    assert layer.spec.loop_start is None and layer.spec.release_path is None
    assert layer.off is not None and layer.off.loop_start is None
    assert layer.off.attack_path != layer.spec.attack_path
    assert layer.off_rate == 48000
    assert layer.sounding_note is None and layer.retune_cents == 0.0


def test_the_blower_keeps_its_loop(library):
    layer = _first(_plan(library, "blower"))
    assert layer.spec.loop_start is not None and layer.off is None


def _load(engine, library, role):
    ref = _role(library, role)
    events, done = [], threading.Event()

    def event(message):
        events.append(message)
        if isinstance(message, SamplesLoaded):
            done.set()

    loader = SampleLoader(engine, event, lambda _m: None)
    try:
        sample = VoiceSample(ref.voice_id, ref.rel_path, noise_role=role)
        loader.submit(LoadJob(1, {1: sample}, SamplerConfig(str(library.root), 16, 95)))
        assert done.wait(10)
    finally:
        loader.stop()
    loaded = next(e for e in events if isinstance(e, SamplesLoaded)).voices[1]
    return SamplerVoice(1, "N", loaded, sample, 48000, EQUAL_440)


def test_the_loader_loads_the_release_noise_too(library):
    voice = _load(FakeNativeEngine(), library, "key")
    note = min(voice.loaded.keys)
    (press,), (release,) = voice.noise(note, False).layers(), voice.noise(note, True).layers()
    assert press.source_key != release.source_key
    assert not press.lfo and not release.lfo
    # a key the set has no noise for takes the nearest one
    assert voice.noise(120, False).layers()[0].source_key == voice.noise(
        max(voice.loaded.keys), False).layers()[0].source_key


def test_a_key_noise_ends_by_itself_in_the_engine(library):
    native = load_native()
    engine = native.Engine(48000, 64, threads=1, seed=1)
    voice = _load(engine, library, "key")
    (layer,) = voice.noise(min(voice.loaded.keys), False).layers()
    engine.start(1, layer.build().source_id, 0, layer.rate, layer.gain)
    import numpy as np
    out = np.zeros((480, 2), dtype=np.float32)
    engine.render(out)
    assert np.abs(out).max() > 0
    for _ in range(20):
        engine.render(out)
    assert engine.stats().active == 0


# -- the core ----------------------------------------------------------------

PIPE, BLOWER, STOP, KEY = 1, 2, 3, 4
ROLES = {BLOWER: "blower", STOP: "stop", KEY: "key"}
NAMES = (PIPE, BLOWER, STOP, KEY)


def _sample(vid):
    return VoiceSample(f"lib-{vid}", f"{vid}.voice")


def _loaded(vid):
    if vid == PIPE:
        return LoadedVoice({60: (LoadedLayer(10, 48000, 60, 0.0),)}, SRC)
    return LoadedVoice({
        note: (LoadedLayer(vid * 100 + note, 48000, None, 0.0,
                           off_id=None if vid == BLOWER else vid * 100 + 50 + note,
                           off_rate=48000),)
        for note in (60, 61)}, SRC)


class NoiseRig(Rig):
    def __init__(self, drawn=NAMES, mode="sampler"):
        super().__init__()
        self.now = 0.0
        self.core._clock = lambda: self.now
        voices = tuple(VoiceAdded(v, f"V{v}", "principal", "8", _sample(v),
                                  noise_role=ROLES.get(v)) for v in NAMES)
        self.handle(FullSync(voices, KeyboardsChanged((("GO", 1, NAMES),)),
                             DrawnState(frozenset(drawn)), mode=mode))
        if mode == "sampler":
            self.core.flush_pending()
            self.result(voices={v: _loaded(v) for v in NAMES})

    def draw(self, *voices):
        self.now += 1.0
        self.handle(DrawnState(frozenset(voices)))

    def started(self):
        """(voice, note, source id) of every start since the last call."""
        out = [(c[1][1], c[1][2], c[2].layers()[0].source_key[1])
               for c in self.mixer.calls if c[0] == "on" and c[2].audible]
        self.mixer.calls.clear()
        return out


def test_the_blower_runs_while_its_voice_is_drawn():
    rig = NoiseRig()
    assert rig.started() == [(BLOWER, -1, 260)]
    rig.draw(PIPE, STOP, KEY)
    assert ("off", ("GO", BLOWER, -1)) in rig.mixer.calls
    rig.mixer.calls.clear()
    rig.draw(*NAMES)
    assert (BLOWER, -1, 260) in rig.started()


def test_release_all_brings_the_blower_back():
    rig = NoiseRig()
    rig.started()
    rig.handle(ReleaseAll())
    assert rig.started() == [(BLOWER, -1, 260)]


def test_noise_voices_never_play_as_pipes_and_key_noise_is_a_one_shot():
    rig = NoiseRig()
    rig.started()
    rig.handle(NoteEvent(1, 60, True))
    assert rig.started() == [(PIPE, 60, 10), (KEY, 60, 460)]
    rig.handle(NoteEvent(1, 60, False))
    rig.mixer.calls[:] = [c for c in rig.mixer.calls if c[0] == "off"]
    assert ("off", ("GO", KEY, 60)) not in rig.mixer.calls


def test_releasing_a_key_plays_the_release_noise():
    rig = NoiseRig()
    rig.handle(NoteEvent(1, 61, True))
    rig.started()
    rig.handle(NoteEvent(1, 61, False))
    calls = list(rig.mixer.calls)
    assert [c for c in calls if c[0] == "off"] == [("off", ("GO", PIPE, 61))]
    assert rig.started() == [(KEY, 189, 511)]


def test_a_register_change_makes_one_noise():
    rig = NoiseRig(drawn=(STOP, KEY))
    assert rig.started() == []  # not on FullSync
    rig.draw(PIPE, STOP, KEY)
    assert [(v, s) for v, _n, s in rig.started()] == [(STOP, 361)]  # key 1 % 2
    rig.now += 0.05
    rig.handle(DrawnState(frozenset((STOP, KEY))))
    assert rig.started() == []  # too soon after the last one
    rig.draw(PIPE, STOP, KEY)
    rig.started()
    rig.draw(STOP, KEY)
    assert [(v, s) for v, _n, s in rig.started()] == [(STOP, 411)]  # the release noise


def test_drawing_a_noise_voice_is_not_a_register_change():
    rig = NoiseRig(drawn=(STOP,))
    rig.draw(STOP, KEY)
    assert rig.started() == []


def test_a_role_voice_is_silent_outside_sampler_mode():
    rig = NoiseRig(mode="synth")
    rig.started()
    rig.handle(NoteEvent(1, 60, True))
    assert {key[1] for key in rig.mixer.sounding} == {PIPE}


def test_taking_the_role_away_reloads_the_voice():
    rig = NoiseRig()
    rig.handle(VoiceChanged(KEY, "V4", "principal", "8", _sample(KEY), noise_role=None))
    rig.core.flush_pending()
    assert rig.loader.jobs[-1].voices[KEY].noise_role is None
    assert rig.loader.jobs[-1].voices[BLOWER].noise_role == "blower"


def test_the_blower_on_the_pedal_is_not_boosted():
    rig = NoiseRig()
    rig.handle(PlacementChanged((KeyboardPlacement("GO", "center", "bottom", "middle", True),)))
    rig.started()
    assert rig.mixer.gains[("GO", BLOWER, -1)] == 1.0
