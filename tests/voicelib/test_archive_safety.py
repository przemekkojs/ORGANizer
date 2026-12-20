import zipfile

import pytest

from tests.voicelib.archive_fixtures import info, symlink_info
from voicelib.archives import safety
from voicelib.archives.safety import ArchiveError, check_listing, safe_relative


@pytest.mark.parametrize("name", ["..\\..\\x.dll", "a/../../b", "C:\\x.wav", "C:x.wav",
                                  "\\\\server\\s\\x", "/etc/x", "a\\b:stream", "CON.wav",
                                  "dir/nul", "a/b. ", "a/b.", "a\x01b", "a|b", "", "a//b",
                                  "a/./b", "dir/com1.txt", "x/LPT9"])
def test_hostile_names_are_rejected(name):
    assert safe_relative(name) is None


def test_normal_hauptwerk_names_pass():
    assert safe_relative("OrganInstallationPackages/001694/Caen/GO/Montre 8/036-c.wav") is not None
    assert safe_relative("Pédale\\036.wav").parts == ("Pédale", "036.wav")


def _reasons(listing):
    return {r.path: r.reason for r in listing.rejected}


def test_links_encrypted_and_bombs_are_rejected():
    listing = check_listing([
        symlink_info("a/link.wav"),
        info("a/secret.wav", flags=0x801),
        info("a/bomb.wav", size=safety.BOMB_MIN_BYTES + 1, compressed=1),
        info("a/odd.wav", compression=99),
        info("a/ok.wav"),
        info("../escape.wav"),
    ], 20)
    assert _reasons(listing) == {"a/link.wav": "link", "a/secret.wav": "encrypted",
                                 "a/bomb.wav": "bomb", "a/odd.wav": "unsupported",
                                 "../escape.wav": "unsafe-name"}
    assert list(listing.files) == ["a/ok.wav"]
    assert listing.total_bytes == 10


def test_case_duplicates_are_rejected():
    listing = check_listing([info("a/X.wav"), info("A/x.WAV")], 20)
    assert list(listing.files) == ["a/x.wav"]
    assert _reasons(listing) == {"A/x.WAV": "duplicate"}


def test_too_long_paths_are_rejected():
    name = "d/" + "n" * 100 + ".wav"
    assert check_listing([info(name)], 100).files
    assert _reasons(check_listing([info(name)], 200)) == {name: "too-long"}


def test_caps_reject_huge_listings(monkeypatch):
    monkeypatch.setattr(safety, "MAX_ENTRIES", 2)
    with pytest.raises(ArchiveError):
        check_listing([info("a"), info("b"), info("c")], 0)
    monkeypatch.setattr(safety, "MAX_ENTRIES", 10)
    monkeypatch.setattr(safety, "MAX_TOTAL_BYTES", 15)
    with pytest.raises(ArchiveError):
        check_listing([info("a"), info("b")], 0)


def test_junk_is_dropped():
    listing = check_listing([info("a/"), info("__MACOSX/a/._x.wav"), info("a/.DS_Store"),
                             info("a/Thumbs.db"), info("desktop.ini"), info("a/x.wav")], 0)
    assert list(listing.files) == ["a/x.wav"]
    assert not listing.rejected


def test_legacy_encoded_names_are_found():
    raw = "Piszczałki/a.wav".encode("cp1250")
    entry = info(raw.decode("cp437"), flags=0)
    assert not zipfile.ZipInfo(entry.filename).filename.isascii()
    listing = check_listing([entry], 20)
    path, found = listing.files["piszczałki/a.wav"]
    assert path.as_posix() == "Piszczałki/a.wav" and found is entry
