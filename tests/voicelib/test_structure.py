from fractions import Fraction
from pathlib import Path

import pytest

from tests.voicelib.builders import OdfBuilder, make_mini_set
from voicelib.odf.reader import read_definition
from voicelib.organ.model import PipeRef, Position, StopInfo
from voicelib.organ.structure import build_structure, resolve_position, stop_footage
from voicelib.wav import Loop, WavInfo, read_wav_info


def structure(mini_set, **kwargs):
    return build_structure(read_definition(mini_set.definition), **kwargs)


def stop(s, name):
    return next(x for x in s.stops if x.name == name)


def principal_layer(mini_set, key):
    s = structure(mini_set)
    (pipe,) = s.filtered_keys(stop(s, "Principal 8"), "front")[key]
    (layer,) = pipe.layers
    return layer


def wav_of(mini_set, sample):
    return read_wav_info(mini_set.root / "OrganInstallationPackages"
                         / f"{sample.package_id:06d}" / sample.path)


def test_keyboards_divisions_and_key_actions(mini_set):
    s = structure(mini_set)
    kb = {k.name: k for k in s.keyboards}
    assert kb["Pedal"].notes == (36, 37, 38, 39, 40) and kb["Manual"].notes == tuple(range(36, 60))
    assert kb["Pedal"].division_ids == (1,)  # the conditional key action is not followed
    assert kb["Manual"].division_ids == (2, 3)
    assert s.divisions[3].anches and not s.divisions[2].anches
    assert s.divisions[1].input_notes == (36, 37, 38, 39, 40)
    assert stop(s, "Bourdon 16").keyboard_id == 1 and stop(s, "Trompette 8").keyboard_id == 2


def test_general_and_package_data(mini_set):
    s = structure(mini_set)
    assert s.gain_db == -3.0 and s.version == "9.00000"
    assert s.required_packages == {901: "Mini main", 902: "Mini rear"}
    assert s.ranks[7].perspective == "front" and s.ranks[8].noise


def test_stoprank_mapping_with_increment_and_count(mini_set):
    s = structure(mini_set)
    octave = stop(s, "Octave 4")
    assert sorted(octave.keys) == list(range(36, 56))  # 56..59 would need pipes 68..71: holes
    assert [p.note for p in octave.keys[36]] == [48]
    assert sorted(stop(s, "Bourdon 16").keys) == [36, 37, 38, 39, 40]


def test_perspective_filter_and_default(mini_set):
    s = structure(mini_set)
    assert s.perspectives() == ("front", "rear") and s.default_perspective() == "front"
    principal = stop(s, "Principal 8")
    assert len(principal.keys[36]) == 2
    rear = s.filtered_keys(principal, "rear")[36]
    assert {s.ranks[p.rank_id].perspective for p in rear} == {"rear"}


def test_noise_stop_and_noise_rank(mini_set):
    s = structure(mini_set)
    blower = stop(s, "Blower")
    assert blower.noise and s.filtered_keys(blower, "front") == {}
    assert not stop(s, "Principal 8").noise


def test_celeste_keeps_partial_compass(mini_set):
    s = structure(mini_set)
    celeste = stop(s, "Voix celeste 8")
    assert sorted(celeste.keys) == list(range(38, 60))
    pipe = celeste.keys[38][0]
    assert (pipe.tuning_scheme, pipe.tuning_deviation, pipe.harmonic) == (3, 5.0, 8.0)


def test_mixture_has_two_pipes_per_key(mini_set):
    s = structure(mini_set)
    assert len(s.filtered_keys(stop(s, "Mixtur II"), "front")[36]) == 2


def test_enclosure_and_tremulant(mini_set):
    s = structure(mini_set)
    assert s.enclosures == {1: "Swell"}
    assert s.stop_enclosure == {stop(s, "Trompette 8").stop_id: 1}
    (tremulant,) = s.tremulants
    assert (tremulant.name, tremulant.frequency_hz, tremulant.keyboard_ids) == ("Tremulant", 5.0, (2,))


def test_attack_choice_follows_control_default(mini_set):
    layer = principal_layer(mini_set, key=36)
    assert layer.attack.uid == 11
    assert (layer.attack.start, layer.attack.end) == (Position(4, None), Position(7, None))


def test_release_without_limit_is_chosen(mini_set):
    layer = principal_layer(mini_set, key=36)
    assert layer.release.uid == mini_set.unlimited_release_uid(1, 36)


def test_release_from_cue(mini_set):
    release = stop(structure(mini_set), "Trompette 8").keys[36][0].layers[0].release
    assert release.uid == mini_set.cue_release_uid
    assert release.start == Position(1, 1.0) and release.end == Position(6, None)


def test_gain_combines_general_and_layer(mini_set):
    assert principal_layer(mini_set, key=37).gain_db == -5.0


def test_sample_paths_and_wav_files(mini_set):
    info = wav_of(mini_set, principal_layer(mini_set, key=37).attack.sample)
    assert (info.channels, info.bits, info.sample_rate, info.frames) == (1, 16, 48000, 4800)
    assert info.loops == (Loop(1000, 4800),) and info.unity_note == 37


def test_mini_set_without_smpl_pitch(tmp_path):
    made = make_mini_set(tmp_path, with_smpl_pitch=False)
    sample = stop(structure(made), "Principal 8").keys[37][0].layers[0].attack.sample
    info = wav_of(made, sample)
    assert info.unity_note == 0 and info.loops == (Loop(1000, 4800),) and sample.pitch_method == 1


def test_switch_walker_is_united_with_stop_ranks(mini_set):
    blower = stop(structure(mini_set), "Blower")
    blower_pipe = blower.keys[36][0].pipe_id
    s = structure(mini_set, switch_walker=lambda doc: {
        1: {36: [blower_pipe], 99: [123456789]}, 555: {36: [blower_pipe]}})
    principal = stop(s, "Principal 8")
    assert [p.rank_id for p in principal.keys[36]] == [1, 2, 8] and 99 not in principal.keys


def test_malformed_data_is_skipped(tmp_path):
    odf = OdfBuilder()
    odf.general(AudioOut_AmplitudeLevelAdjustDecibels="nan")
    odf.add("Keyboard", name="no id")
    odf.add("Keyboard", keyboard_id=1, key_count="1e+300", first_note=120, division_id=1)
    odf.add("Division", division_id=1, name="D", input_count="2e+9", first_input_note=36)
    odf.add("Division", name="no id")
    odf.add("Stop", name="no id")
    odf.add("Stop", stop_id=1, division_id=1, name="Flute 8")
    odf.add("Stop", stop_id=2, division_id=77, name="Nowhere 8")
    odf.add("StopRank", stop_id=1, rank_id=1)
    odf.add("StopRank", stop_id=1, rank_id=42)
    odf.add("StopRank", stop_id=42, rank_id=1)
    odf.add("Rank", rank_id=1, name="Flute")
    odf.add("Pipe_SoundEngine01", pipe_id=1, rank_id=1, note=36, harmonic="x")
    odf.add("Pipe_SoundEngine01", rank_id=1, note=37)
    odf.add("Pipe_SoundEngine01_Layer", layer_id=1, pipe_id=1, attack_control_id=99)
    odf.add("Pipe_SoundEngine01_AttackSample", uid=1, layer_id=1, sample_id=404)
    odf.add("Pipe_SoundEngine01_ReleaseSample", layer_id=1, sample_id=1)
    odf.add("Sample", sample_id=1, path="a.wav")
    odf.add("EnclosurePipe", enclosure_id=9, pipe_id=1)
    odf.add("TremulantWaveformPipe", pipe_id=1, waveform_id=9)
    odf.add("RequiredInstallationPackage", name="no id")
    s = build_structure(read_definition(odf.write(tmp_path / "bad.xml")))
    assert [k.notes for k in s.keyboards] == [tuple(range(120, 128))]
    assert s.divisions[1].input_notes == tuple(range(36, 128))
    flute, nowhere = s.stops
    assert list(flute.keys) == [36] and nowhere.keys == {} and nowhere.keyboard_id is None
    (layer,) = flute.keys[36][0].layers
    assert layer.attack is None and layer.release is None and layer.gain_db == 0.0
    assert s.stop_enclosure == {} and s.required_packages == {}
    assert s.default_perspective() is None


def wav_info(frames=4800, loops=(Loop(1000, 4800),), cues={1: 40}):
    return WavInfo(path=Path("x.wav"), format_tag=1, channels=1, sample_rate=48000, bits=16,
                   block_align=2, data_offset=44, frames=frames, loops=loops, unity_note=60,
                   pitch_fraction=0, cues=cues, truncated=False, file_size=44 + frames * 2)


@pytest.mark.parametrize("pos,expected", [
    (Position(4, None), 0), (Position(2, 123), 123), (Position(3, 10.0), 480),
    (Position(1, 1), 40), (Position(5, None), 1000), (Position(6, None), 4800),
    (Position(7, None), 4800), (Position(8, None), 4800), (Position(1, 9), 0)])
def test_resolve_position(pos, expected):
    assert resolve_position(pos, wav_info(), is_end=pos.type in (6, 7, 8)) == expected


def test_resolve_position_fallbacks_and_clamping():
    short = wav_info(frames=500, loops=(Loop(1000, 4800),))
    assert resolve_position(Position(5, None), short, is_end=False) == 500
    assert resolve_position(Position(7, None), short, is_end=True) == 500
    assert resolve_position(Position(2, -5.0), short, is_end=False) == 0
    assert resolve_position(Position(2, None), short, is_end=True) == 500
    assert resolve_position(Position(8, None), wav_info(loops=()), is_end=True) == 4800
    assert resolve_position(Position(99, None), short, is_end=False) == 0


@pytest.mark.parametrize("value,expected", [(1e308, 4800), (-1e308, 0)])
def test_resolve_position_huge_milliseconds(value, expected):
    assert resolve_position(Position(3, value), wav_info(), is_end=True) == expected


def stop_named(name, harmonics):
    pipes = tuple(PipeRef(pipe_id=i, rank_id=1, note=36, harmonic=h, tuning_scheme=1,
                          tuning_deviation=None, layers=())
                  for i, h in enumerate(harmonics))
    return StopInfo(stop_id=1, raw_name=name, name=name, division_id=None, keyboard_id=None,
                    keys={36: pipes}, noise=False)


def test_footage_falls_back_to_rank_harmonic():
    assert stop_footage(stop_named("GO: Doublette", harmonics=[32])) == Fraction(2)
    assert stop_footage(stop_named("GO: Cornet V", harmonics=[8, 16, 24, 32, 40])) is None
    assert stop_footage(stop_named("Nasard 2 2/3", harmonics=[16])) == Fraction(8, 3)  # name wins
    assert stop_footage(stop_named("Doublette", harmonics=[None, 0, float("inf")])) is None
    assert stop_footage(stop_named("Doublette", harmonics=[32]), keys={}) is None


def releases_of(tmp_path, limits):
    """The layer of a one-pipe set whose releases have these limits (None = none)."""
    odf = OdfBuilder()
    odf.general()
    odf.add("Division", division_id=1, name="D")
    odf.add("Stop", stop_id=1, division_id=1, name="Flute 8")
    odf.add("StopRank", stop_id=1, rank_id=1)
    odf.add("Rank", rank_id=1, name="Flute")
    odf.add("Pipe_SoundEngine01", pipe_id=1, rank_id=1, note=36)
    odf.add("Pipe_SoundEngine01_Layer", layer_id=1, pipe_id=1)
    for uid, limit in enumerate(limits, 1):
        attrs = {} if limit is None else {"max_key_release_ms": limit}
        odf.add("Pipe_SoundEngine01_ReleaseSample", uid=uid, layer_id=1, sample_id=uid, **attrs)
        odf.add("Sample", sample_id=uid, package_id=1, path=f"{uid}.wav")
    s = build_structure(read_definition(odf.write(tmp_path / "rel.xml")))
    return stop(s, "Flute 8").keys[36][0].layers[0]


def holds(layer):
    return [r.max_hold_ms for r in layer.short_releases]


def test_short_releases_are_kept_ascending(tmp_path):
    layer = releases_of(tmp_path, [500, None, 150])
    assert layer.release.max_hold_ms is None and layer.release.uid == 2
    assert holds(layer) == [150, 500]


def test_at_most_three_short_releases_spread_over_the_range(tmp_path):
    layer = releases_of(tmp_path, [100, 200, 300, 400, 500, None])
    assert holds(layer) == [100, 300, 500]


def test_without_an_unlimited_release_the_longest_limit_is_the_release(tmp_path):
    layer = releases_of(tmp_path, [800, 150, 150, 0])
    assert layer.release.max_hold_ms == 800
    assert [(r.max_hold_ms, r.uid) for r in layer.short_releases] == [(150, 2)]
