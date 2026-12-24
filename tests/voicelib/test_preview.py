import shutil
from types import SimpleNamespace

import pytest

from tests.voicelib.builders import OdfBuilder, make_mini_set, write_temperament, write_wav
from voicelib.preview import build_preview
from voicelib.progress import CancelToken, ImportCancelled
from voicelib.source import SampleSetSource, scan_installation
from voicelib.temperament import BUILTIN_TEMPERAMENTS

WERCK = BUILTIN_TEMPERAMENTS["werckmeister3"].offsets_cents
HBW = b"\xff\xff\xff\xffHPW3" + bytes(64)


def _preview(made, **kwargs):
    return build_preview(SampleSetSource.installed(made.root), made.definition, **kwargs)


def _voices(pv):
    return {v.name: v for v in pv.voices}


def _codes(problems):
    return [p.code for p in problems]


def _package(made, package=901):
    return made.root / "OrganInstallationPackages" / f"{package:06d}"


def _tiny_set(root, *, keyboards=1, stops=1, path="a.wav", stop_fields=None,
              compacted=True):
    """One shared pipe per keyboard; the stops are spread over the keyboards."""
    (root / "OrganDefinitions").mkdir(parents=True)
    definition = root / "OrganDefinitions" / "Tiny.Organ_Hauptwerk_xml"
    package = root / "OrganInstallationPackages" / "000001"
    package.mkdir(parents=True)
    write_wav(package / "a.wav", [0.1] * 100, bits=16, loops=[(10, 89)], unity_note=60)
    odf = OdfBuilder(compacted=compacted)
    odf.general(Identification_Name="Tiny")
    for k in range(1, keyboards + 1):
        odf.add("Keyboard", keyboard_id=k, name=f"K{k}", key_count=1, first_note=60,
                division_id=k)
        odf.add("Division", division_id=k, name=f"D{k}")
        odf.add("DivisionInput", division_id=k, note=60)
        odf.add("Rank", rank_id=k, name=f"Rank {k}")
        odf.add("Pipe_SoundEngine01", pipe_id=k, rank_id=k, note=60, harmonic=8)
        odf.add("Pipe_SoundEngine01_Layer", layer_id=k, pipe_id=k)
        odf.add("Pipe_SoundEngine01_AttackSample", uid=k, layer_id=k, sample_id=1,
                start_type=4, end_type=7)
    odf.add("Sample", sample_id=1, package_id=1, path=path)
    for s in range(1, stops + 1):
        division = (s - 1) % keyboards + 1
        odf.add("Stop", stop_id=s, name=f"Principal {s}", division_id=division,
                **(stop_fields or {}))
        odf.add("StopRank", stop_id=s, rank_id=division)
    odf.write(definition)
    return SimpleNamespace(root=root, definition=definition)


def test_preview_lists_voices_with_defaults(mini_set):
    pv = _preview(mini_set)
    v = _voices(pv)
    assert pv.perspective == "front" and pv.perspectives == ("front", "rear")
    assert v["Principal 8"].voice_type == "principal" and v["Principal 8"].footage == "8"
    assert v["Trompette 8"].anches and not v["Bourdon 16"].anches
    assert not v["Blower"].selected and v["Blower"].noise
    assert v["Voix celeste 8"].partial_compass is False
    assert v["Principal 8"].keys == tuple(range(36, 60))
    assert v["Principal 8"].layer_count == 24 and v["Principal 8"].keyboard_id == 2
    assert v["Principal 8"].division == "Manual" and v["Trompette 8"].enclosure_id == 1
    assert pv.keyboard_enclosure == {2: 1} and pv.enclosures == {1: "Swell"}
    assert (pv.organ, pv.organ_id, pv.builder, pv.supplier) == ("Mini", "9001", "Test", "Test")


def test_rear_perspective_needs_only_rear_package(mini_set):
    shutil.rmtree(_package(mini_set, 902))
    assert "missing-package" not in _codes(_preview(mini_set).problems)
    pv = _preview(mini_set, perspective="rear")
    assert _codes(pv.problems).count("missing-package") == 1
    voice = _voices(pv)["Principal 8"]
    assert not voice.selected and voice.layer_count == 0
    assert {p.severity for p in voice.problems} == {"error"}


def test_unknown_perspective_raises(mini_set):
    with pytest.raises(ValueError):
        _preview(mini_set, perspective="wet")


def test_corrupt_and_hbw_files_are_reported_voice_partial(mini_set):
    (_package(mini_set) / "pipe/r1/040.wav").write_bytes(HBW)
    voice = _voices(_preview(mini_set))["Principal 8"]
    assert voice.selected and voice.layer_count == 23
    problem, = [p for p in voice.problems if p.code == "unsupported-audio"]
    assert problem.severity == "warning" and ".hbw" in problem.message
    assert problem.path == "pipe/r1/040.wav" and problem.voice_stop_id == voice.stop_id
    assert (901, problem.path) not in voice.files


def test_missing_and_unreadable_files(mini_set, monkeypatch):
    import voicelib.preview as preview

    (_package(mini_set) / "pipe/r1/040.wav").unlink()
    real = preview.read_wav_info

    def failing(path):
        if path.name == "041.wav" and path.parent.name == "r1":
            raise OSError("locked")
        return real(path)

    monkeypatch.setattr(preview, "read_wav_info", failing)
    voice = _voices(_preview(mini_set))["Principal 8"]
    assert voice.layer_count == 22
    assert {"missing-file", "unreadable-audio"} <= set(_codes(voice.problems))


def test_unusable_release_keeps_the_layer(mini_set):
    (_package(mini_set) / "pipe/r6/rel/040.wav").write_bytes(b"junk")
    voice = _voices(_preview(mini_set))["Trompette 8"]
    assert voice.layer_count == 24 and "unsupported-audio" in _codes(voice.problems)


@pytest.mark.parametrize("bad", ["../outside.wav", "pipe/../../x.wav", "C:/x.wav",
                                 "/x.wav", "\\\\host\\share\\x.wav", "pipe/.. /x.wav"])
def test_unsafe_sample_paths_are_missing_files(tmp_path, bad):
    made = _tiny_set(tmp_path, path=bad)
    voice, = _preview(made).voices
    assert _codes(voice.problems) == ["missing-file", "no-attack"] and not voice.selected
    assert SampleSetSource.installed(made.root).sample_path(1, bad) is None


def test_ram_and_disk_totals_count_shared_files_once(mini_set):
    pv = _preview(mini_set)
    chosen = [v for v in pv.voices if v.selected]
    files = set().union(*(v.files for v in chosen))
    assert 0 < pv.ram_16_selected < sum(v.bytes_16 for v in chosen)
    assert pv.ram_24_selected * 2 == pv.ram_16_selected * 3
    assert pv.disk_bytes_selected == sum(pv.wav_info[f].file_size for f in files)
    bourdon = _voices(pv)["Bourdon 16"]  # attack up to the loop end + whole release
    assert bourdon.bytes_16 == 5 * (4800 + 4800) * 2


def test_totals_follow_selection(mini_set):
    pv = _preview(mini_set)
    before = pv.ram_16_selected
    principal = _voices(pv)["Principal 8"]
    others = set().union(*(v.ranges for v in pv.voices if v.selected and v is not principal))
    principal.selected = False
    pv.recompute_totals()
    unique = principal.ranges - others
    lost = sum(pv.range_frames[r] * 2 for r in unique)
    assert unique and pv.ram_16_selected == before - lost


def test_tuning_from_set_file_wins(mini_set):
    folder = mini_set.root / "Temperaments"
    folder.mkdir()
    path = folder / "Mini.Temperament_Hauptwerk_xml"
    write_temperament(path, name="Mini original", supplier_id=5, a4=440.0,
                      offsets_cents=WERCK)
    pv = _preview(mini_set)
    assert pv.tuning.source == "file" and "tuning-file-mismatch" not in _codes(pv.problems)
    write_temperament(path, name="Mini original", supplier_id=5, a4=390.0,
                      offsets_cents=WERCK)
    pv = _preview(mini_set)
    assert pv.tuning.source == "file" and pv.tuning.a4_hz == pytest.approx(390)
    assert "tuning-file-mismatch" in _codes(pv.problems)


def test_tuning_estimated_from_smpl(tmp_path):
    pv = _preview(make_mini_set(tmp_path / "mini", a4=415.0, offsets=WERCK))
    assert pv.tuning.source == "measured"
    assert pv.tuning.a4_hz == pytest.approx(415.0, abs=0.5)
    assert pv.tuning.offsets_cents == pytest.approx(WERCK, abs=1.5)


def test_tuning_unknown_claims_no_retuning(tmp_path):
    pv = _preview(make_mini_set(tmp_path / "mini", with_smpl_pitch=False))
    assert pv.tuning.source == "unknown"
    problem, = [p for p in pv.problems if p.code == "tuning-unknown"]
    assert "not retuned" in problem.message and "440" not in problem.message


def test_limits_reported(tmp_path):
    pv = _preview(_tiny_set(tmp_path, keyboards=7, stops=260))
    assert {"too-many-keyboards", "too-many-voices"} <= set(_codes(pv.problems))
    assert "no-release" in _codes(pv.voices[0].problems)


def test_recompute_totals_updates_too_many_voices(tmp_path):
    pv = _preview(_tiny_set(tmp_path, keyboards=7, stops=260))
    for voice in pv.voices[200:]:
        voice.selected = False
    pv.recompute_totals()
    assert "too-many-voices" not in _codes(pv.problems)
    assert "too-many-keyboards" in _codes(pv.problems)
    for voice in pv.voices:
        voice.selected = True
    pv.recompute_totals()
    pv.recompute_totals()
    assert _codes(pv.problems).count("too-many-voices") == 1


def test_unknown_fields_only_for_new_letters(tmp_path):
    described = _preview(_tiny_set(tmp_path / "a", stop_fields={"e": 1, "f": 2}))
    assert "unknown-fields" not in _codes(described.problems)
    new = _preview(_tiny_set(tmp_path / "b", stop_fields={"e": 1, "zz": 2}))
    problem, = [p for p in new.problems if p.code == "unknown-fields"]
    assert problem.severity == "info" and "Stop:zz" in problem.message
    assert "Stop:e" not in problem.message


def test_uncompacted_definition_is_an_error(tmp_path):
    pv = _preview(_tiny_set(tmp_path, compacted=False))
    assert [(p.severity, p.code) for p in pv.problems] == [("error", "uncompacted")]
    assert pv.voices == [] and pv.ram_16_selected == 0


def test_no_keyboard_voice(tmp_path):
    made = _tiny_set(tmp_path)
    text = made.definition.read_text(encoding="utf-8")
    start = text.index('<ObjectList ObjectType="Keyboard">')
    end = text.index("</ObjectList>", start) + len("</ObjectList>")
    made.definition.write_text(text[:start] + text[end:], encoding="utf-8")
    voice, = _preview(made).voices
    assert voice.keyboard_id is None and not voice.partial_compass and voice.selected
    assert "no-keyboard" in _codes(voice.problems)


def test_cancel_during_headers_raises(mini_set):
    token, seen = CancelToken(), []

    def progress(p):
        seen.append(p)
        token.cancel()

    with pytest.raises(ImportCancelled):
        _preview(mini_set, progress=progress, cancel=token)
    assert len(seen) == 1 and seen[0].phase == "headers" and seen[0].total > 1


def test_switch_set_preview(switch_set):
    pv = _preview(switch_set)
    voice = _voices(pv)["Koppelflöte 8'"]
    assert voice.keys == (36, 37, 38, 39)
    assert not [path for _, path in voice.files
                if "tremmed" in path or "noise" in path or "rear" in path]
    assert pv.tuning.source == "definition"
    assert pv.tuning.a4_hz == pytest.approx(440, abs=0.5)


def test_scan_installation_reports_broken_definition(tmp_path):
    made = make_mini_set(tmp_path)
    (made.root / "OrganDefinitions" / "Broken.Organ_Hauptwerk_xml").write_text(
        "<Hauptwerk FileFormat='Organ'><ObjectList", encoding="utf-8")
    shutil.rmtree(_package(made, 902))
    broken, mini = scan_installation(SampleSetSource.installed(made.root))
    assert broken.version == "error" and broken.organ == "Broken"
    assert (mini.organ, mini.organ_id, mini.supplier, mini.version) == (
        "Mini", "9001", "Test", "9.00000")
    assert mini.required_packages == {901: "Mini main", 902: "Mini rear"}
    assert mini.missing_packages == (902,) and mini.path == made.definition


def test_scan_without_folders_is_empty(tmp_path):
    assert scan_installation(SampleSetSource.installed(tmp_path)) == []


def test_totals_without_multiple_releases_leave_out_the_short_ones(mini_set):
    pv = _preview(mini_set)
    with_all = (pv.ram_16_selected, pv.disk_bytes_selected)
    principal = _voices(pv)["Principal 8"]
    assert principal.single_bytes_16 < principal.bytes_16
    assert principal.single_bytes_24 * 2 == principal.single_bytes_16 * 3
    assert not [f for f in principal.single_files if "rel00300" in f[1]]
    pv.recompute_totals(multiple_releases=False)
    assert pv.ram_16_selected < with_all[0] and pv.disk_bytes_selected < with_all[1]
    pv.recompute_totals()
    assert (pv.ram_16_selected, pv.disk_bytes_selected) == with_all
