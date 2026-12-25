import errno
import math
import os
import shutil
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from organizer.models.voice_types import normalize_footage
from tests.voicelib.builders import OdfBuilder, make_mini_set, write_temperament, write_wav
from voicelib import importer
from voicelib.importer import (ImportChoices, InsufficientSpace, VoiceOverride,
                               repair_library, run_import)
from voicelib.library import Library
from voicelib.organ.model import AttackChoice, Position, SampleRef
from voicelib.preview import build_preview
from voicelib.progress import CancelToken, ImportCancelled
from voicelib.source import SampleSetSource
from voicelib.voicefile import load_manifest
from voicelib.wav import read_wav_info


@pytest.fixture(autouse=True)
def _no_rename_delay(monkeypatch):
    monkeypatch.setattr(importer, "_RENAME_DELAY", 0)


def preview(made, **kwargs):
    return build_preview(SampleSetSource.installed(made.root), made.definition, **kwargs)


def choices(pv, **kwargs):
    return ImportChoices(frozenset(v.stop_id for v in pv.voices if v.selected), **kwargs)


def run(made, library, **kwargs):
    pv = preview(made)
    return run_import(pv, choices(pv, **kwargs), library)


def snapshot(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() if p.is_file() else None
            for p in root.rglob("*")}


def voice_named(library, report, name):
    return library.load_voice(next(r.rel_path for r in report.voices if r.name == name))


def manifest(library, folder):
    return load_manifest((library.root / folder / "import.json").read_text("utf-8"))


def source_file(made, package, path):
    return made.root / "OrganInstallationPackages" / f"{package:06d}" / path


def test_import_writes_voices_and_copies_needed_files_once(mini_set, tmp_library):
    pv = preview(mini_set)
    source_before = snapshot(mini_set.root)
    rep = run_import(pv, choices(pv), tmp_library)
    refs, broken = tmp_library.voices()
    selected = [v for v in pv.voices if v.selected]
    assert not broken and len(refs) == len(selected) == len(rep.voices)
    assert {r.rel_path for r in refs} == {r.rel_path for r in rep.voices}
    folder = tmp_library.root / rep.folder
    assert rep.folder == "mini-front" and rep.replaced is None and not rep.skipped
    files = {f for v in selected for f in v.files}
    assert rep.copied_files == len(files)
    assert not list(folder.rglob("*rear*"))
    assert len([p for p in folder.rglob("*.wav")]) == len(files)
    for package, path in files:
        copied = folder / "audio" / f"{package:06d}" / path
        assert copied.read_bytes() == source_file(mini_set, package, path).read_bytes()
    assert rep.copied_bytes == sum(p.stat().st_size for p in folder.rglob("*.wav"))
    voice = voice_named(tmp_library, rep, "Principal 8")
    layer = voice.keys[0].layers[0]
    assert layer.attack.loop == (1000, 4800) and layer.gain_db == -5.0
    assert layer.pitch_source == "smpl" and layer.release.file.startswith("audio/000901/")
    assert voice.compass == (36, 59) and voice.source.perspective == "front"
    assert (voice.source.keyboard, voice.source.division) == ("Manual", "Manual")
    assert voice.source.supplier_id == "5"
    for ref in refs:
        assert tmp_library.missing_audio(ref.rel_path) == []
    saved = manifest(tmp_library, rep.folder)
    assert sorted(saved.voices) == sorted(r.rel_path.split("/")[1] for r in refs)
    assert saved.previous is None and len(saved.files) == rep.copied_files
    assert snapshot(mini_set.root) == source_before
    assert [p.name for p in tmp_library.root.iterdir()] == [rep.folder]


def test_tuning_deviation_of_constant_percent_scheme(mini_set, tmp_library):
    rep = run(mini_set, tmp_library)
    celeste = voice_named(tmp_library, rep, "Voix celeste 8")
    assert celeste.keys[0].layers[0].tuning_deviation_cents == 5.0
    assert voice_named(tmp_library, rep, "Principal 8").keys[0].layers[0] \
        .tuning_deviation_cents is None


@pytest.mark.parametrize("phase,done", [("copy", 2), ("pitch", 1), ("write", 1), ("write", 6)])
def test_cancel_leaves_library_unchanged(tmp_path, tmp_library, phase, done):
    made = make_mini_set(tmp_path / "quiet", with_smpl_pitch=False)
    before = snapshot(tmp_library.root)
    token = CancelToken()
    seen = []

    def progress(p):
        if p.phase == phase and p.done == done:
            seen.append(p)
            token.cancel()

    pv = preview(made)
    with pytest.raises(ImportCancelled):
        run_import(pv, choices(pv), tmp_library, progress=progress, cancel=token)
    assert seen and snapshot(tmp_library.root) == before


def test_copy_progress_counts_files_and_bytes(mini_set, tmp_library):
    seen = []
    pv = preview(mini_set)
    rep = run_import(pv, choices(pv), tmp_library, progress=seen.append)
    last = [p for p in seen if p.phase == "copy"][-1]
    assert last.done == last.total == rep.copied_files
    assert last.bytes_done == last.bytes_total == rep.copied_bytes


def test_replace_keeps_voice_ids_and_old_folder_on_success(mini_set, tmp_library):
    first = run(mini_set, tmp_library)
    old_id = manifest(tmp_library, first.folder).import_id
    pv = preview(mini_set)
    bourdon = next(v.stop_id for v in pv.voices if v.name == "Bourdon 16")
    again = run_import(pv, ImportChoices(
        choices(pv).selected_stop_ids - {bourdon},
        mode="replace", replace_folder=first.folder), tmp_library)
    assert again.folder == first.folder and again.replaced == old_id
    assert manifest(tmp_library, again.folder).previous == old_id
    ids = {r.name: r.voice_id for r in first.voices}
    assert {r.name: r.voice_id for r in again.voices} == {
        n: i for n, i in ids.items() if n != "Bourdon 16"}
    assert [p.name for p in tmp_library.root.iterdir()] == [first.folder]
    assert not list((tmp_library.root / first.folder).glob("bourdon*"))


def _fail_commit(monkeypatch, *, rollback_too=False):
    real = os.replace

    def replace(source, target):
        name = Path(source).name
        if name.startswith(".tmp-") or (rollback_too and name.startswith(".trash-")):
            raise PermissionError("locked")
        real(source, target)

    monkeypatch.setattr(os, "replace", replace)


def test_replace_failure_keeps_old_import(mini_set, tmp_library, monkeypatch):
    first = run(mini_set, tmp_library)
    before = snapshot(tmp_library.root)
    _fail_commit(monkeypatch)
    with pytest.raises(PermissionError):
        run(mini_set, tmp_library, mode="replace", replace_folder=first.folder)
    assert snapshot(tmp_library.root) == before


def test_crash_between_the_two_renames_is_recovered(mini_set, tmp_library, monkeypatch):
    first = run(mini_set, tmp_library)
    before = snapshot(tmp_library.root)
    with monkeypatch.context() as patch:
        _fail_commit(patch, rollback_too=True)  # as if the process died there
        with pytest.raises(PermissionError):
            run(mini_set, tmp_library, mode="replace", replace_folder=first.folder)
    assert not (tmp_library.root / first.folder).exists()
    stranded = next(tmp_library.root.glob(".trash-*"))
    os.utime(stranded, (0, 0))  # old, but it is the only copy
    monkeypatch.setattr(shutil, "disk_usage",
                        lambda p: shutil._ntuple_diskusage(10**9, 10**9 - 10, 10))
    with pytest.raises(InsufficientSpace):
        run(mini_set, tmp_library)
    assert snapshot(tmp_library.root) == before


@pytest.mark.parametrize("folder", [
    None, "", "..", ".", "../library", "nothing", "mini-front/audio", ".tmp-x", "ABSOLUTE",
    "plain"])
def test_replace_folder_must_be_an_import_of_the_library(mini_set, tmp_library, folder):
    run(mini_set, tmp_library)
    (tmp_library.root / "plain").mkdir()
    (tmp_library.root / ".tmp-x").mkdir()
    if folder == "ABSOLUTE":
        folder = str(tmp_library.root / "mini-front")
    before = snapshot(tmp_library.root)
    with pytest.raises(ValueError):
        run(mini_set, tmp_library, mode="replace", replace_folder=folder)
    assert snapshot(tmp_library.root) == before


def test_new_version_gets_suffix(mini_set, tmp_library):
    first = run(mini_set, tmp_library)
    second = run(mini_set, tmp_library)
    assert second.folder == f"{first.folder}-2"
    assert manifest(tmp_library, second.folder).previous is None
    assert {r.voice_id for r in first.voices}.isdisjoint(r.voice_id for r in second.voices)


def test_folder_name_is_slugged(mini_set, tmp_library):
    rep = run(mini_set, tmp_library, folder_name="../../Żółć Organ")
    assert rep.folder == "zolc-organ"
    assert (tmp_library.root / rep.folder / "import.json").is_file()


@pytest.mark.parametrize("exists", [True, False])
def test_insufficient_space_refuses_before_copy(mini_set, tmp_path, monkeypatch, exists):
    library = Library(tmp_path / "deep" / "library")
    if exists:
        library.root.mkdir(parents=True)
    monkeypatch.setattr(shutil, "disk_usage",
                        lambda p: shutil._ntuple_diskusage(10**9, 10**9 - 10, 10))
    pv = preview(mini_set)
    with pytest.raises(InsufficientSpace) as error:
        run_import(pv, choices(pv), library)
    assert error.value.free == 10 and error.value.needed > 64 * 2**20
    assert library.root.exists() == exists
    assert not any(library.root.glob(".tmp-*"))


def test_non_ascii_library_root(mini_set, tmp_path):
    library = Library(tmp_path / "Przemysław" / "library")
    rep = run(mini_set, library)
    refs, broken = library.voices()
    assert not broken and len(refs) == len(rep.voices)
    assert all(library.missing_audio(r.rel_path) == [] for r in refs)


def test_missing_pitch_is_measured(tmp_path, tmp_library):
    made = make_mini_set(tmp_path / "quiet", with_smpl_pitch=False)
    pv = preview(made)
    assert pv.tuning.source == "unknown"
    rep = run_import(pv, choices(pv), tmp_library)
    voice = voice_named(tmp_library, rep, "Principal 8")
    for key in voice.keys:
        layer = key.layers[0]
        if key.key < 48:  # too far off nominal in the short loops of the test set
            continue
        assert layer.pitch_source == "measured"
        cents = 1200 * math.log2(layer.pitch_hz / made.tone_hz(layer.sounding_note))
        assert abs(cents) < 5
    low = voice.keys[0].layers[0]
    assert low.pitch_source in ("measured", "nominal")
    if low.pitch_source == "nominal":
        assert low.pitch_hz == low.nominal_hz
    assert rep.measured_layers > 0
    assert rep.tuning.source == "measured" and voice.source_tuning == rep.tuning
    assert abs(rep.tuning.a4_hz - 440) < 3


def test_overrides_apply_and_bad_footage_rejected(mini_set, tmp_library):
    pv = preview(mini_set)
    stop = next(v.stop_id for v in pv.voices if v.name == "Principal 8")
    for bad in (VoiceOverride(footage="eight"), VoiceOverride(footage="1/0"),
                VoiceOverride(voice_type="kazoo"), VoiceOverride(name="  ")):
        with pytest.raises(ValueError):
            run_import(pv, choices(pv, overrides={stop: bad}), tmp_library)
        assert not list(tmp_library.root.iterdir())
    override = VoiceOverride("Montre", "string", " 2  2/3' ", True)
    rep = run_import(pv, choices(pv, overrides={stop: override}), tmp_library)
    voice = voice_named(tmp_library, rep, "Montre")
    assert (voice.voice_type, voice.footage, voice.anches) == ("string", "2 2/3", True)
    assert voice.source.stop_name == "Principal 8"


@pytest.mark.parametrize("text", ["8", "8'", " 2  2/3 ", "1/2", "", "x", "8''", "2/3 1"])
def test_footage_check_matches_the_app(text):
    try:
        expected = normalize_footage(text)
    except ValueError:
        with pytest.raises(ValueError):
            importer._footage(text)
    else:
        assert importer._footage(text) == expected


def test_same_names_get_distinct_files(mini_set, tmp_library):
    pv = preview(mini_set)
    same = {v.stop_id: VoiceOverride(name="Montre") for v in pv.voices}
    rep = run_import(pv, choices(pv, overrides=same), tmp_library)
    names = sorted(r.rel_path.split("/")[1] for r in rep.voices)
    assert names[:2] == ["montre-2.voice", "montre-3.voice"] and "montre.voice" in names
    assert len(set(names)) == len(tmp_library.voices()[0]) == len(rep.voices)


def test_nothing_selected_is_refused(mini_set, tmp_library):
    first = run(mini_set, tmp_library)
    before = snapshot(tmp_library.root)
    with pytest.raises(ValueError):
        run_import(preview(mini_set), ImportChoices(
            frozenset(), mode="replace", replace_folder=first.folder), tmp_library)
    assert snapshot(tmp_library.root) == before


def test_files_lost_since_the_preview_are_skipped(mini_set, tmp_library):
    pv = preview(mini_set)
    source_file(mini_set, 901, "pipe/r1/040.wav").unlink()  # an attack
    source_file(mini_set, 901, "pipe/r6/rel/040.wav").write_bytes(b"broken")
    rep = run_import(pv, choices(pv), tmp_library)
    assert {p.code for p in rep.skipped} == {"missing-file", "unsupported-audio"}
    principal = voice_named(tmp_library, rep, "Principal 8")
    assert 40 not in [k.key for k in principal.keys] and len(principal.keys) == 23
    assert principal.warnings
    trompette = voice_named(tmp_library, rep, "Trompette 8")
    assert next(k for k in trompette.keys if k.key == 40).layers[0].release is None
    assert all(tmp_library.missing_audio(r.rel_path) == [] for r in rep.voices)
    assert not (tmp_library.root / rep.folder / "audio/000901/pipe/r6/rel/040.wav").exists()


def test_disk_full_while_copying_aborts(mini_set, tmp_library, monkeypatch):
    def full(source, target):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(shutil, "copyfile", full)
    with pytest.raises(OSError):
        run(mini_set, tmp_library)
    assert not list(tmp_library.root.iterdir())


def test_leftover_tmp_folders_are_cleaned(mini_set, tmp_library):
    old = time.time() - 7200
    stale = [tmp_library.root / name for name in (".tmp-abc", ".trash-abc")]
    fresh = tmp_library.root / ".tmp-running"
    for folder in (*stale, fresh):
        (folder / "audio").mkdir(parents=True)
    for folder in stale:
        os.utime(folder, (old, old))
    run(mini_set, tmp_library)
    assert not any(f.exists() for f in stale) and fresh.exists()


def test_shared_release_file_with_different_ends(switch_set, tmp_library):
    pv = preview(switch_set)
    rep = run_import(pv, choices(pv), tmp_library)
    voice = voice_named(tmp_library, rep, "Viola di Gamba 8'")
    releases = [k.layers[0].release for k in voice.keys[:2]]
    shared = f"audio/{switch_set.package:06d}/{switch_set.shared_release}"
    assert [r.file for r in releases] == [shared, shared]
    assert [r.end for r in releases] == [3000, 3100]
    files = {f for v in pv.voices if v.selected for f in v.files | v.tremmed_files}
    assert rep.copied_files == len(files) == len(manifest(tmp_library, rep.folder).files)


def test_old_import_survives_when_its_name_was_taken(mini_set, tmp_library, monkeypatch):
    first = run(mini_set, tmp_library)
    old_id = manifest(tmp_library, first.folder).import_id
    stranded = tmp_library.root / f".trash-abc~{first.folder}"  # died between the renames
    (tmp_library.root / first.folder).rename(stranded)
    os.utime(stranded, (0, 0))
    real = os.rename

    def locked(source, target):
        if Path(source) == stranded:
            raise PermissionError("locked")
        real(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(os, "rename", locked)
        assert run(mini_set, tmp_library).folder == first.folder  # takes the name
        run(mini_set, tmp_library)
        assert stranded.is_dir()
    run(mini_set, tmp_library)
    assert not stranded.exists()
    assert old_id in [i.manifest.import_id for i in tmp_library.imports()]


def test_replaced_import_still_marked_is_deleted(mini_set, tmp_library, monkeypatch):
    first = run(mini_set, tmp_library)
    real = os.rename

    def locked(source, target):
        if Path(source).name.startswith(".trash-"):
            raise PermissionError("locked")
        real(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(os, "rename", locked)  # the marker cannot be dropped
        run(mini_set, tmp_library, mode="replace", replace_folder=first.folder)
    stranded = next(tmp_library.root.glob(".trash-*~*"))
    os.utime(stranded, (0, 0))
    run(mini_set, tmp_library)
    assert not stranded.exists() and len(tmp_library.imports()) == 2


def _locked_times(monkeypatch, prefix, times, on_fail=lambda: None):
    """os.replace of a source starting with `prefix` fails the first `times` calls."""
    real = os.replace
    failed = []

    def replace(source, target):
        if Path(source).name.startswith(prefix) and len(failed) < times:
            failed.append(source)
            on_fail()
            raise PermissionError("locked")
        real(source, target)

    monkeypatch.setattr(os, "replace", replace)
    return failed


@pytest.mark.parametrize("mode", ["new", "replace"])
def test_commit_rename_is_retried(mini_set, tmp_library, monkeypatch, mode):
    first = run(mini_set, tmp_library)
    failed = _locked_times(monkeypatch, ".tmp-", 9)
    again = run(mini_set, tmp_library, **({} if mode == "new" else
                {"mode": mode, "replace_folder": first.folder}))
    assert len(failed) == 9 and len(tmp_library.imports()) == (2 if mode == "new" else 1)
    assert (tmp_library.root / again.folder / "import.json").is_file()


def test_failed_rollback_rename_is_retried(mini_set, tmp_library, monkeypatch):
    first = run(mini_set, tmp_library)
    before = snapshot(tmp_library.root)
    real = os.replace
    failed = []

    def replace(source, target):
        name = Path(source).name
        if name.startswith(".tmp-") or (name.startswith(".trash-") and len(failed) < 3):
            failed.append(name)
            raise PermissionError("locked")
        real(source, target)

    monkeypatch.setattr(os, "replace", replace)
    with pytest.raises(PermissionError):
        run(mini_set, tmp_library, mode="replace", replace_folder=first.folder)
    assert snapshot(tmp_library.root) == before


@pytest.mark.parametrize("mode", ["new", "replace"])
def test_cancel_between_rename_tries(mini_set, tmp_library, monkeypatch, mode):
    first = run(mini_set, tmp_library)
    before = snapshot(tmp_library.root)
    token = CancelToken()
    failed = _locked_times(monkeypatch, ".tmp-", 100, token.cancel)
    pv = preview(mini_set)
    extra = {} if mode == "new" else {"mode": mode, "replace_folder": first.folder}
    with pytest.raises(ImportCancelled):
        run_import(pv, choices(pv, **extra), tmp_library, cancel=token)
    assert len(failed) == 1 and snapshot(tmp_library.root) == before


def test_repair_library_restores_a_half_replaced_import(mini_set, tmp_library):
    first = run(mini_set, tmp_library)
    before = snapshot(tmp_library.root)
    (tmp_library.root / first.folder).rename(
        tmp_library.root / f".trash-abc~{first.folder}")
    repair_library(tmp_library)
    assert snapshot(tmp_library.root) == before


def test_pitch_is_measured_in_the_tuning_of_the_set(tmp_path, tmp_library):
    offsets = (0.0,) * 12
    made = make_mini_set(tmp_path / "low", a4=415.0, with_smpl_pitch=False)
    (made.root / "Temperaments").mkdir()
    write_temperament(made.root / "Temperaments" / "Mini.Temperament_Hauptwerk_xml",
                      name="Mini original", supplier_id=5, a4=415.0, offsets_cents=offsets)
    pv = preview(made)
    assert pv.tuning.source == "file"
    rep = run_import(pv, choices(pv), tmp_library)
    voice = voice_named(tmp_library, rep, "Principal 8")
    layers = [k.layers[0] for k in voice.keys if k.key >= 48]
    for layer in layers:
        assert layer.pitch_source == "measured"
        assert abs(1200 * math.log2(layer.pitch_hz / made.tone_hz(layer.sounding_note))) < 5
        assert layer.nominal_hz == pytest.approx(
            440 * 2 ** ((layer.sounding_note - 69) / 12))


@pytest.mark.parametrize("end_type,end,expected", [
    (2, 3000, (1000, 2000)),   # the longer loops leave the attack
    (6, None, (1000, 4000)),   # end of file: only the start limits
])
def test_loop_lies_inside_the_attack(tmp_path, end_type, end, expected):
    path = write_wav(tmp_path / "a.wav", [0.0] * 4800,
                     loops=[(0, 3999), (1000, 1999), (1000, 3999)])
    info = read_wav_info(path)
    choice = AttackChoice(1, SampleRef(1, 901, "a.wav", None, None, None, None),
                          Position(2, 500), Position(end_type, end), None)
    copies = importer._Copies(paths={(901, "a.wav"): "a.wav"},
                              info={(901, "a.wav"): info})
    data = importer._attack(SimpleNamespace(attack=choice), copies)
    assert data.loop == expected and data.start == 500


def test_short_releases_are_imported(mini_set, tmp_library):
    rep = run(mini_set, tmp_library)
    voice = voice_named(tmp_library, rep, "Principal 8")
    layer = voice.keys[0].layers[0]
    (short,) = layer.releases_by_hold
    assert short.max_hold_ms == 300 and "/rel00300/" in short.release.file
    assert "/rel00300/" not in layer.release.file
    path = rep.voices[[v.name for v in rep.voices].index("Principal 8")].rel_path
    tmp_library.audio_path(path, short.release.file).unlink()
    assert tmp_library.missing_audio(path) == [short.release.file]


def test_a_lost_short_release_leaves_the_long_one(mini_set, tmp_library):
    pv = preview(mini_set)
    source_file(mini_set, 901, "pipe/r1/rel00300/040.wav").write_bytes(b"broken")
    rep = run_import(pv, choices(pv), tmp_library)
    assert "unsupported-audio" in {p.code for p in rep.skipped}
    voice = voice_named(tmp_library, rep, "Principal 8")
    layer = next(k for k in voice.keys if k.key == 40).layers[0]
    assert layer.releases_by_hold == () and "/rel/" in layer.release.file


def test_a_lost_long_release_is_replaced_by_the_short_one(mini_set, tmp_library):
    pv = preview(mini_set)
    source_file(mini_set, 901, "pipe/r1/rel/040.wav").write_bytes(b"broken")
    rep = run_import(pv, choices(pv), tmp_library)
    voice = voice_named(tmp_library, rep, "Principal 8")
    layer = next(k for k in voice.keys if k.key == 40).layers[0]
    assert "/rel00300/" in layer.release.file and layer.releases_by_hold == ()


def test_without_multiple_releases_only_the_long_one_is_imported(mini_set, tmp_library):
    pv = preview(mini_set)
    rep = run_import(pv, choices(pv, multiple_releases=False), tmp_library)
    voice = voice_named(tmp_library, rep, "Principal 8")
    assert all(l.releases_by_hold == () for k in voice.keys for l in k.layers)
    assert "/rel/" in voice.keys[0].layers[0].release.file
    assert not list((tmp_library.root / rep.folder).rglob("rel00300"))
