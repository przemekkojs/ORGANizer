from fractions import Fraction

import pytest

from voicelib.names import (
    VOICE_TYPES, clean_stop_name, footage_from_harmonic, format_footage,
    guess_voice_type, is_anches_division, is_noise, parse_footage, rank_perspective)

GUESS = [  # name, type, footage
    ("GO: Montre 8", "principal", "8"), ("Rec: Voix celeste 8", "string", "8"),
    ("Pos: Nasard 2 2/3", "flute", "2 2/3"), ("Ped: Contrebombarde 32", "reed", "32"),
    ("GO: Cornet V", "mixture", None), ("GO: Plein Jeu VII", "mixture", None),
    ("Rec: Cornet II-IV", "mixture", None), ("Rec: Basson-hautbois", "reed", None),
    ("I  Cornet 5x", "mixture", None), ("III  Harmonia Aethera 4x", "mixture", None),
    ("Bassaliquote 4f.", "mixture", None), ("Klein-Mixtur 4f", "mixture", None),
    ("Gro\ufffd-Mixtur 6f.", "mixture", None), ("Subba\ufffd 16'", "flute", "16"),
    ("I  Rauschquinte 2 2/3' u. 2'", "mixture", "2 2/3"), ("I. L`Arigot 1 1/3", "flute", "1 1/3"),
    ("P  Principalbaß 16 Fuß", "principal", "16"), ("II  Schalmeÿ 8'", "reed", "8"),
    ("Quinte 10 2/3'", "principal", "10 2/3"), ("Spillregal 16'", "reed", "16"),
    ("II  Vox coelestis 8'", "string", "8"), ("II. Voix Humaine", "reed", None),
    ("Pryncypał 8'", "principal", "8"), ("Fl\ufffdte harmonique 8'", "flute", "8"),
    ("Sifflöte 1'", "flute", "1"), ("Oberton 2f.", "mixture", None),
    ("Dulciana 8'", "string", "8"), ("Dulcian 16'", "reed", "16"),
    ("Montre 8 (front)", "principal", "8"), ("Larigot 1/2'", "flute", "1/2"),
    ("Mixtur IV 2", "mixture", None),
]


@pytest.mark.parametrize("name,vtype,footage", GUESS)
def test_guess_table(name, vtype, footage):
    assert guess_voice_type(name) == vtype
    f = parse_footage(name)
    assert (format_footage(f) if f is not None else None) == footage


@pytest.mark.parametrize("name,vtype", [
    ("Fagot 16'", "reed"),
    ("Obój 8'", "reed"),
    ("Klarnet 8'", "reed"),
    ("Regał 8'", "reed"),
    ("Rega\ufffd 8'", "reed"),
    ("Clarion 4'", "reed"),
    ("Trombone 16'", "reed"),
    ("Krumhorn 8'", "reed"),
    ("Salicjonał 8'", "string"),
    ("Salcional 8'", "string"),
    ("Wiolonczela 8'", "string"),
    ("Skrzypce 8'", "string"),
    ("Kwintadena 16'", "flute"),
    ("Tercja 1 3/5'", "flute"),
    ("Bordone 8'", "flute"),
    ("Stopped Diapason 8'", "flute"),
    ("Cymbale 3f", "mixture"),
    ("Cymbał", "mixture"),
    ("Zymbel", "mixture"),
    ("Plein-jeu", "mixture"),
    ("Forniture", "mixture"),
])
def test_more_keywords(name, vtype):
    assert guess_voice_type(name) == vtype


@pytest.mark.parametrize("harmonic", [0, 1e-9, -8, float("nan"), float("inf")])
def test_bad_harmonic(harmonic):
    with pytest.raises(ValueError):
        footage_from_harmonic(harmonic)


def test_voice_types_match_organizer_enum():
    from organizer.models.voice_types import VoiceType, normalize_footage
    assert VOICE_TYPES == tuple(v.value for v in VoiceType)
    for h in (2, 4, 8, 16, 24, 40, 112, 6):
        text = format_footage(footage_from_harmonic(h))
        assert normalize_footage(text) == text


def test_footage_from_harmonic():
    assert format_footage(footage_from_harmonic(8)) == "8"
    assert format_footage(footage_from_harmonic(24)) == "2 2/3"
    assert format_footage(footage_from_harmonic(112)) == "4/7"


@pytest.mark.parametrize("name,expected", [
    ("Front: GO: Montre 8", ("front", False)), ("Rear: Pos: Bourdon 16", ("rear", False)),
    ("011. Principal 8' (close)", ("close", False)),
    ("140. Gamba 8' (front, tremmed)", ("front", True)),
    ("Special: Blower noise", (None, False)), ("Principal 8'", (None, False))])
def test_rank_perspective(name, expected):
    assert rank_perspective(name) == expected


@pytest.mark.parametrize("name", [
    "Special: DrawStop-On noise", "43.  I Key Action Attack",
    "087. Stop action noises Attack", "29 Noise: Stop Action", "Blower",
    "Ger\ufffdusch", "Szum", "Bruit de soufflerie"])
def test_noise_names(name):
    assert is_noise(name)


@pytest.mark.parametrize("name", ["Principal 8'", "Bourdon 16", "Voix celeste 8", "Trompette 8"])
def test_not_noise(name):
    assert not is_noise(name)


@pytest.mark.parametrize("name,expected", [
    ("II. Montre 8", "Montre 8"), ("P  Bombarde 16'", "Bombarde 16'"),
    ("GO: Montre 8", "Montre 8"), ("Front: GO: Montre  8", "Montre 8"),
    ("011. Principal 8' (close)", "Principal 8'"), ("Principal 8'", "Principal 8'"),
    ("Ped", "Ped"), ("Posaune 16'", "Posaune 16'")])
def test_clean_stop_name(name, expected):
    assert clean_stop_name(name) == expected


def test_anches_division():
    assert is_anches_division("GrandOrgueAnches") and not is_anches_division("Recit")
    assert is_anches_division("Recit anch\ufffds")


@pytest.mark.parametrize("name", [
    "", " ", "\ufffd", "'", "0'", "1/0'", "8 1/0", "9" * 5000 + "'", "((", "Front:", "١/٠"])
def test_never_raises(name):
    for func in (guess_voice_type, is_noise, rank_perspective, is_anches_division,
                 clean_stop_name):
        func(name)
    f = parse_footage(name)
    assert f is None or (isinstance(f, Fraction) and f > 0)
