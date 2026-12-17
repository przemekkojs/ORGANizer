import json
from dataclasses import replace

import pytest

from tests.voicelib.compass_lib import FOLDER, VOICE, make_voice_library
from voicelib.compass import extend as ext
from voicelib.compass.dsp import ShiftParams
from voicelib.compass.extend import (extend_voice, regenerate, remove_extension,
                                     worker_hook)
from voicelib.progress import CancelToken, ImportCancelled
from voicelib.worker_protocol import ImportedVoice, ReportSummary


def voice_text(library):
    return (library.root / VOICE).read_text("utf-8")


def generated_files(library):
    folder = library.root / FOLDER / "audio" / "generated"
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()) \
        if folder.exists() else []


@pytest.fixture
def library(tmp_path):
    return make_voice_library(tmp_path / "lib", keys=range(66, 90), seconds=1.2)


def test_extend_adds_keys_90_to_96(library):
    result = extend_voice(library, VOICE)
    assert result.keys == tuple(range(90, 97)) and result.skipped == ()
    voice = library.load_voice(VOICE)
    assert [k.key for k in voice.keys][-7:] == list(range(90, 97))
    assert all(l.generated for k in voice.keys[-7:] for l in k.layers)
    assert not any(l.generated for k in voice.keys[:-7] for l in k.layers)
    assert voice.extra["compass_extension"]["keys"] == list(range(90, 97))
    assert voice.extra["compass_extension"]["target_top"] == 96
    assert library.missing_audio(VOICE) == []
    assert len(generated_files(library)) == 14  # attack + release per key


def test_extended_voice_plays_through_plan4_plan_voice(library):
    from sound.samples import plan_voice

    extend_voice(library, VOICE)
    voice = library.load_voice(VOICE)
    plan = plan_voice(voice, VOICE, library, 24)
    assert plan.problem is None and sorted(plan.keys)[-1] == 96
    spec = plan.keys[96][0].spec
    assert spec.loop_xfade == 0 and spec.loop_end == spec.attack_end
    assert spec.release_path is not None


def test_same_parameters_give_the_same_bytes_and_paths(library):
    extend_voice(library, VOICE)
    first = {f: (library.root / FOLDER / "audio" / "generated" / f).read_bytes()
             for f in generated_files(library)}
    text = voice_text(library)
    extend_voice(library, VOICE)
    again = {f: (library.root / FOLDER / "audio" / "generated" / f).read_bytes()
             for f in generated_files(library)}
    assert first == again and voice_text(library) == text


def test_changed_parameters_give_new_paths(library):
    extend_voice(library, VOICE)
    old = set(generated_files(library))
    extend_voice(library, VOICE, params=ShiftParams(envelope_strength=0.5))
    new = set(generated_files(library))
    assert old.isdisjoint(new) and len(new) == 14


def test_remove_restores_the_imported_voice_exactly(library):
    before = voice_text(library)
    assert remove_extension(library, VOICE) is False
    extend_voice(library, VOICE)
    assert voice_text(library) != before
    assert remove_extension(library, VOICE) is True
    assert voice_text(library) == before
    assert not (library.root / FOLDER / "audio" / "generated" / "principal").exists()
    assert json.loads(before)  # still valid


def test_regenerate_is_extend_again(library):
    extend_voice(library, VOICE)
    text = voice_text(library)
    regenerate(library, VOICE)
    assert voice_text(library) == text


def test_cancel_leaves_the_voice_untouched(library):
    before = voice_text(library)
    token = CancelToken()
    calls = []

    def progress(p):
        calls.append(p)
        if len(calls) == 2:
            token.cancel()

    with pytest.raises(ImportCancelled):
        extend_voice(library, VOICE, progress=progress, cancel=token)
    assert voice_text(library) == before
    assert generated_files(library) == []
    folder = library.root / FOLDER / "audio" / "generated"
    assert not folder.exists() or not any(folder.iterdir())


def _report(voice_stop=1):
    iv = ImportedVoice(voice_stop, "test:1:none", VOICE, "Principal 8", "principal", "8", False)
    return ReportSummary(FOLDER, (iv,), 0, 0, (), 0, None, None)


def test_partial_voice_is_extended_only_when_asked(library):
    before = voice_text(library)
    report = worker_hook(library, _report(), frozenset({99}), lambda p: None, CancelToken())
    assert voice_text(library) == before and report.extension_notes == ()
    worker_hook(library, _report(), frozenset({1}), lambda p: None, CancelToken())
    assert voice_text(library) != before


def test_hook_turns_a_failure_into_a_note(library, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(ext, "extend_voice", boom)
    report = worker_hook(library, _report(), frozenset({1}), lambda p: None, CancelToken())
    assert len(report.extension_notes) == 1 and "disk full" in report.extension_notes[0]


def test_skipped_keys_become_a_note(tmp_path):
    lib = make_voice_library(tmp_path / "lib", keys=range(66, 70), seconds=1.2)
    result = extend_voice(lib, VOICE)
    assert result.skipped and any("skipped" in n for n in result.notes)
