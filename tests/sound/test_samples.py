import dataclasses

import pytest

from sound.samples import SampleSpec, ShortRelease, plan_voice


def _plan(mini, name="Principal 8", bits=16):
    ref = mini.refs[name]
    voice = mini.library.load_voice(ref.rel_path)
    return voice, ref, plan_voice(voice, ref.rel_path, mini.library, bits)


def test_principal_layer_spec_matches_the_voice_file(mini_library):
    voice, ref, plan = _plan(mini_library, bits=24)
    layer = next(k for k in voice.keys if k.key == 36).layers[0]
    spec = plan.keys[36][0].spec
    assert (spec.attack_end, spec.loop_end, spec.loop_start) == (4800, 4800, 1000)
    assert spec.attack_start == 0 and spec.storage_bits == 24
    assert spec.release_path is not None and spec.release_rate_mul == 1.0
    assert spec.release_end == layer.release.end
    assert spec.period == pytest.approx(48000 / layer.pitch_hz)
    assert spec.attack_format[1] == layer.channels and spec.attack_format[5] > 0
    assert plan.problem is None


def test_loop_xfade_is_clamped(mini_library):
    ref = mini_library.refs["Principal 8"]
    voice = mini_library.library.load_voice(ref.rel_path)
    keys = []
    for key in voice.keys:
        layers = tuple(dataclasses.replace(
            l, attack=dataclasses.replace(l.attack, loop_crossfade_ms=500.0)) for l in key.layers)
        keys.append(dataclasses.replace(key, layers=layers))
    voice = dataclasses.replace(voice, keys=tuple(keys))
    mini_library.library.save_voice(ref.rel_path, voice)
    voice = mini_library.library.load_voice(ref.rel_path)
    plan = plan_voice(voice, ref.rel_path, mini_library.library, 16)
    # 100 ms = 4800 frames, but only 1000 frames precede the loop and half the loop is 1900
    assert plan.keys[36][0].spec.loop_xfade == 1000


def test_layers_shared_by_two_voices_have_equal_specs(mini_library):
    _, _, principal = _plan(mini_library, "Principal 8")
    _, _, octave = _plan(mini_library, "Octave 4")
    assert octave.keys[36][0].spec == principal.keys[48][0].spec


def _delete_attack(mini, plan, key):
    from pathlib import Path
    Path(plan.keys[key][0].spec.attack_path).unlink()


def test_missing_attack_file_drops_the_layer_and_marks_partial(mini_library):
    _, _, plan = _plan(mini_library)
    _delete_attack(mini_library, plan, 36)
    _, _, again = _plan(mini_library)
    assert 36 not in again.keys and again.problem == "partial"
    assert 37 in again.keys


def test_all_files_missing_is_missing_audio(mini_library):
    _, _, plan = _plan(mini_library)
    for layers in plan.keys.values():
        for layer in layers:
            from pathlib import Path
            Path(layer.spec.attack_path).unlink(missing_ok=True)
    _, _, again = _plan(mini_library)
    assert again.keys == {} and again.problem == "missing-audio"


def test_estimated_bytes_layout():
    spec = SampleSpec("a", (44, 2, 16, False, 4, 1000), 0, 1000, None, None, 0,
                      "r", (44, 2, 16, False, 4, 500), 0, 500, 1.0, 0.0, None, 16)
    assert spec.estimated_bytes() == 8192  # 4096-rounded (1508 * 4 + 8)
    assert spec.estimated_bytes() == -(-((1 + 1000 + 3 + 1 + 500 + 3) * 4 + 8) // 4096) * 4096
    short = ShortRelease(150, "s", (44, 2, 16, False, 4, 2000), 0, 2000, 1.0, 0.0)
    longer = dataclasses.replace(spec, short_releases=(short, short))
    assert longer.estimated_bytes() == -(-((1508 + 2 * 2004) * 4 + 8) // 4096) * 4096


def test_to_native_has_every_key_the_engine_reads(mini_library):
    _, _, plan = _plan(mini_library)
    spec = plan.keys[36][0].spec
    assert set(spec.to_native(True)) == {
        "attack_path", "attack_format", "attack_start", "attack_end", "loop_start", "loop_end",
        "loop_xfade", "release_path", "release_format", "release_start", "release_end",
        "release_rate_mul", "release_xfade_ms", "period", "storage_bits", "lock",
        "short_releases", "loops"}
    assert spec.to_native(True)["lock"] is True


def _with_pitch(voice, key, cents):
    keys = []
    for entry in voice.keys:
        if entry.key == key:
            layers = tuple(dataclasses.replace(
                l, pitch_hz=l.nominal_hz * 2 ** (cents / 1200)) for l in entry.layers)
            entry = dataclasses.replace(entry, layers=layers)
        keys.append(entry)
    return dataclasses.replace(voice, keys=tuple(keys))


def test_plan_voice_sets_retune_for_a_mismatched_layer(mini_library):
    ref = mini_library.refs["Principal 8"]
    voice = mini_library.library.load_voice(ref.rel_path)
    voice = dataclasses.replace(voice, source_tuning=dataclasses.replace(
        voice.source_tuning, a4_hz=440.0, offsets_cents=(0.0,) * 12, source="measured"))
    voice = _with_pitch(voice, 37, -180.0)
    voice = _with_pitch(voice, 38, 20.0)
    plan = plan_voice(voice, ref.rel_path, mini_library.library, 16)
    assert plan.keys[37][0].retune_cents == pytest.approx(180.0, abs=1e-6)
    assert plan.keys[38][0].retune_cents == 0.0
    assert plan.keys[36][0].retune_cents == 0.0


def test_plan_carries_the_short_releases(mini_library):
    voice, ref, plan = _plan(mini_library)
    layer = next(k for k in voice.keys if k.key == 36).layers[0]
    spec = plan.keys[36][0].spec
    (short,) = spec.short_releases
    assert short.max_hold_ms == 300 and "rel00300" in short.path
    assert (short.start, short.end) == (layer.releases_by_hold[0].release.start,
                                        layer.releases_by_hold[0].release.end)
    assert short.rate_mul == 1.0 and short.format[5] > 0
    (native,) = spec.to_native(True)["short_releases"]
    assert native == {"max_hold_ms": 300, "path": short.path, "format": short.format,
                      "start": short.start, "end": short.end, "rate_mul": 1.0,
                      "xfade_ms": short.xfade_ms}


def test_a_voice_without_short_releases_plays_as_before(mini_library):
    voice, ref, plan = _plan(mini_library)
    keys = tuple(dataclasses.replace(k, layers=tuple(
        dataclasses.replace(l, releases_by_hold=()) for l in k.layers)) for k in voice.keys)
    old = plan_voice(dataclasses.replace(voice, keys=keys), ref.rel_path, mini_library.library, 16)
    assert old.keys[36][0].spec == dataclasses.replace(plan.keys[36][0].spec, short_releases=())


def test_an_unreadable_short_release_is_left_out(mini_library):
    from pathlib import Path
    _, _, plan = _plan(mini_library)
    Path(plan.keys[36][0].spec.short_releases[0].path).unlink()
    _, _, again = _plan(mini_library)
    assert again.keys[36][0].spec.short_releases == ()
    assert again.keys[36][0].spec.release_path == plan.keys[36][0].spec.release_path


def test_without_the_long_release_the_short_one_takes_its_place(mini_library):
    from pathlib import Path
    _, _, plan = _plan(mini_library)
    spec = plan.keys[36][0].spec
    Path(spec.release_path).unlink()
    _, _, again = _plan(mini_library)
    assert again.keys[36][0].spec.release_path == spec.short_releases[0].path
    assert again.keys[36][0].spec.short_releases == ()


def test_a_voice_with_several_loops_lists_them_all(tmp_path):
    from tests.voicelib.realism_set import make_realism_set
    from voicelib.importer import ImportChoices, run_import
    from voicelib.library import Library
    from voicelib.preview import build_preview
    from voicelib.source import SampleSetSource

    definition = make_realism_set(tmp_path / "set")
    library = Library(tmp_path / "library")
    preview = build_preview(SampleSetSource.installed(tmp_path / "set"), definition)
    run_import(preview, ImportChoices(frozenset(v.stop_id for v in preview.voices)), library)
    ref = next(r for r in library.voices()[0] if r.name == "Principal 8")
    spec = plan_voice(library.load_voice(ref.rel_path), ref.rel_path, library, 16).keys[36][0].spec
    assert [(a, b) for a, b, _ in spec.loops] == [(1000, 4800), (1200, 2400), (2400, 4000)]
    assert (spec.loop_start, spec.loop_end, spec.attack_end) == (1000, 4800, 4800)
    assert spec.to_native(True)["loops"] == list(spec.loops)
    without = dataclasses.replace(spec, loops=())
    tails = sum(1 + max(n, 2) + 3 for _, _, n in spec.loops)
    assert spec.estimated_bytes() == -(-((
        1 + 4800 + 3 + 1 + spec.release_end + 3 + tails) * 2 + 8) // 4096) * 4096
    assert spec.estimated_bytes() >= without.estimated_bytes()
