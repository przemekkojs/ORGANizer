import pytest

from tests.voicelib.archive_fixtures import zip_mini_set
from voicelib.archives.extract import temp_base
from voicelib.archives.safety import ArchiveError
from voicelib.archives.source import ArchiveSource, entry_key, needed_files
from voicelib.importer import ImportChoices, run_import
from voicelib.library import Library
from voicelib.odf.reader import read_definition
from voicelib.organ.structure import build_structure
from voicelib.preview import build_preview
from voicelib.progress import CancelToken
from voicelib.source import SampleSetSource


def _open(source):
    return source.open(None, CancelToken())


def _files(folder):
    return {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}


@pytest.mark.parametrize("perspective", ["front", "rear"])
def test_needed_files_equal_the_preview_reads(mini_set, perspective):
    structure = build_structure(read_definition(mini_set.definition))
    preview = build_preview(SampleSetSource.installed(mini_set.root), mini_set.definition,
                            perspective=perspective)
    assert needed_files(structure, perspective) == set(preview.wav_info)
    assert needed_files(structure, perspective)


def test_entry_key_uses_one_separator_and_casefolds():
    assert entry_key(901, "Front\\Pr 8\\036.WAV") == "organinstallationpackages/000901/front/pr 8/036.wav"


def test_open_lists_definitions_from_a_zip(mini_set, tmp_path):
    source = ArchiveSource(zip_mini_set(mini_set.root, tmp_path / "z"), installed_root=None)
    try:
        entries = _open(source)
        assert [e.organ for e in entries] == ["Mini"]
        assert entries[0].missing_packages == ()
        assert entries[0].path.is_file()
        assert not any("/000901/" in f for f in _files(entries[0].path.parent.parent))
    finally:
        source.close()


def test_definition_and_packages_in_different_archives(mini_set, tmp_path):
    archives = zip_mini_set(mini_set.root, tmp_path / "z", split=True)
    source = ArchiveSource(archives, installed_root=None)
    try:
        entry = _open(source)[0]
        assert entry.missing_packages == ()
        assert source.prepare(entry.path, None, None, CancelToken()) == []
        preview = build_preview(source.sample_set_source(), entry.path)
        assert not [p for p in preview.problems if p.severity == "error"]
        assert any(v.selected for v in preview.voices)
    finally:
        source.close()


def test_missing_package_archive_is_reported_missing(mini_set, tmp_path):
    archives = zip_mini_set(mini_set.root, tmp_path / "z", split=True)[:2]  # no rear.zip
    source = ArchiveSource(archives, installed_root=None)
    try:
        assert _open(source)[0].missing_packages == (902,)
    finally:
        source.close()


def test_prepare_extracts_only_the_perspective(mini_set, tmp_path):
    source = ArchiveSource(zip_mini_set(mini_set.root, tmp_path / "z"), installed_root=None)
    try:
        entry = _open(source)[0]
        source.prepare(entry.path, "front", None, CancelToken())
        root = entry.path.parent.parent
        structure = build_structure(read_definition(mini_set.definition))
        expected = {entry_key(p, f) for p, f in needed_files(structure, "front")}
        got = {f.casefold() for f in _files(root / "OrganInstallationPackages")}
        got = {"organinstallationpackages/" + f for f in got}
        every = {f.relative_to(mini_set.root).as_posix().casefold()
                 for f in (mini_set.root / "OrganInstallationPackages").rglob("*") if f.is_file()}
        assert got == expected and got < every
    finally:
        source.close()


def test_full_import_from_zips_then_close_removes_the_root(mini_set, tmp_path):
    source = ArchiveSource(zip_mini_set(mini_set.root, tmp_path / "z"), installed_root=None)
    entry = _open(source)[0]
    root = entry.path.parent.parent
    assert root.is_dir() and list(temp_base().glob("*.owner"))
    source.prepare(entry.path, None, None, CancelToken())
    preview = build_preview(source.sample_set_source(), entry.path)
    selected = frozenset(v.stop_id for v in preview.voices if v.selected)
    library = Library(tmp_path / "library")
    report = run_import(preview, ImportChoices(selected), library, progress=None,
                        cancel=CancelToken())
    assert report.voices
    source.close()
    source.close()  # idempotent
    assert not root.exists() and not list(temp_base().glob("*.owner"))
    assert library.find_voice(report.voices[0].voice_id) is not None


def test_refused_entries_become_problems(mini_set, tmp_path):
    import stat
    import zipfile
    archive = tmp_path / "z" / "m.zip"
    archive.parent.mkdir()
    structure = build_structure(read_definition(mini_set.definition))
    victim = "OrganInstallationPackages/{:06d}/{}".format(*sorted(needed_files(structure, None))[0])
    with zipfile.ZipFile(archive, "w") as z:
        for path in sorted(mini_set.root.rglob("*")):
            name = path.relative_to(mini_set.root).as_posix()
            if path.is_file() and name != victim:
                z.writestr(name, path.read_bytes())
        link = zipfile.ZipInfo(victim)
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        z.writestr(link, "elsewhere")
    source = ArchiveSource([archive], installed_root=None)
    try:
        entry = _open(source)[0]
        problems = source.prepare(entry.path, None, None, CancelToken())
        assert [p.code for p in problems] == ["archive-link"]
    finally:
        source.close()


def test_bad_archive_raises_before_leaving_a_root(tmp_path):
    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"not a zip at all")
    source = ArchiveSource([bad], installed_root=None)
    with pytest.raises(Exception):
        _open(source)
    assert not [p for p in temp_base().iterdir()]


def test_prepare_needs_an_open_source(tmp_path):
    with pytest.raises((RuntimeError, ArchiveError)):
        ArchiveSource([], installed_root=None).prepare(tmp_path / "x", None, None, CancelToken())
