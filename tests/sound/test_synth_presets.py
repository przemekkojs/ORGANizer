from fractions import Fraction

import pytest

from sound.synth.presets import effective_params, suggest


@pytest.mark.parametrize("name,family", [
    ("Prinzipal 8'", "Principal"), ("Pryncypał", "Principal"), ("Principalbass", "Principal"),
    ("Open Diapason", "Diapason"), ("Montre", "Montre"), ("Oktav", "Octav"), ("Choralbass", "Choral"),
    ("Quintbass", "Quint"), ("Quintadena", "Quintade"), ("Traversflöte", "Traversflöte"),
    ("Hohlgedackt", "Holzflöte"), ("Flûte Harmonique", "Flute harmonique"), ("Doppelgedackt", "Doppelgedackt"),
    ("Floete", "Flöte"), ("Flotenbass", "Flöte"), ("Lieblich Gedact", "Gedackt"), ("Untersatz", "Untersatz"),
    ("Subbass", "Subbass"), ("Zartbass", "Echobass"), ("Gemshorn", "Gemshorn"), ("Viola da Gamba", "Gamba"),
    ("Salicetbass", "Salicional"), ("Aeoline", "Aeoline"), ("Voix Céleste", "Vox Celeste"),
    ("Vox Coelestis", "Vox Celeste"), ("Contrabass", "Contrabass"), ("Violonbass", "Violon"),
    ("Violoncello", "Cello"), ("Mixtur", "Mixtur"), ("Scharff", "Scharf"), ("Cymbel", "Cymbel"),
    ("Cornet", "Cornett"), ("Posaune", "Bombarde"), ("Trompette harmonique", "Trompette harmonique"),
    ("Trompete", "Trompette"), ("Clairon", "Clairon"), ("Cromorne", "Krummhorn"), ("Hautbois", "Oboe"),
    ("Clarinette", "Clarinet"), ("Fagot", "Fagott"), ("Rankett", "Dulzian"), ("Regał", "Regal"),
    ("Vox Humana", "Vox Humana"),
    ("Unda Maris", "Vox Celeste"), ("Sesquialtera 2 x", "Sesquialtera"), ("Rausch Pfeife", "Rauschpfeife"),
    ("Fourniture", "Fourniture"), ("Harmonika 4 x", "Harmonia"), ("Harmonia aethera", "Harmonia"),
])
def test_family(name, family):
    assert suggest(name, "principal", None).family == family


@pytest.mark.parametrize("name", ["Stopped Diapason", "Rohrflöte", "Waldflöte", "Rauschquint", "Octavin",
                                  "Głos 1", ""])
def test_unknown(name):
    assert suggest(name, "flute", None) is None


def test_schalmey_follows_the_voice_type():
    assert suggest("Schalmei", "string", None).params == pytest.approx(
        {"volume_db": -1, "brightness": 0.65, "aggression": 0.35, "width": 0.5})
    assert suggest("Schalmei", "reed", None).params["nasal"] == 0.2


def test_values_and_one_suffix():
    assert suggest("Montre", "principal", None).params["brightness"] == pytest.approx(0.42)
    solo = suggest("Principal solo major", "principal", None)
    assert solo.suffix == "solo" and solo.params["volume_db"] == 5.0
    assert suggest("Regal klein", "reed", None).params["volume_db"] == -16.0


@pytest.mark.parametrize("name,count", [("Mixtur", 4), ("Mixtur 5x", 5), ("Mixtur 6 fach", 6),
                                        ("Scharf 4 f", 4), ("Cymbel", 3), ("Cornett", 3)])
def test_rank_count(name, count):
    assert suggest(name, "mixture", Fraction(2)).params["choruses"] == count


def test_hand_values_win_even_at_the_default():
    got = effective_params("Dulzian", "reed", None, {"brightness": 0.5, "volume_db": 2.0})
    assert "brightness" not in got and got["volume_db"] == 2.0 and got["nasal"] == 0.7
    assert effective_params("Głos", "reed", None, {}) == {}


@pytest.mark.parametrize("name", ["Stopped Diapason", "Stop'd Diapason", "Stopt Diapason", "Stop Diapason",
                                  "Diapason Stopped", "Diapason Bouché", "Stopped-Diapason"])
def test_stopped_diapason_spellings_are_not_principals(name):
    assert suggest(name, "flute", None) is None


@pytest.mark.parametrize("name,count", [
    ("Cornet V", 5), ("Scharf IV", 4), ("Mixtur VI", 6), ("II. Mixtur IV 2'", 4), ("Mixtur 5-fach", 5),
    ("Mixtur 12 fach", 6), ("Mixtur 10x", 6), ("Mixtur", 4)])
def test_rank_count_notations(name, count):
    assert suggest(name, "mixture", Fraction(2)).params["choruses"] == count


@pytest.mark.parametrize("name,family", [
    ("Trompette harm.", "Trompette harmonique"), ("Flute harm.", "Flute harmonique"),
    ("Flûte Traversière", "Traversflöte"), ("Flute trav.", "Traversflöte"), ("Travers-Flöte", "Traversflöte"),
    ("Holz-Flöte", "Holzflöte"), ("Doppel-Gedackt", "Doppelgedackt"), ("Sub-Bass", "Subbass"),
    ("Echo-Bass", "Echobass"), ("Äoline", "Aeoline"), ("Æoline", "Aeoline"), ("Vox Cœlestis", "Vox Celeste"),
    ("Vox caelestis", "Vox Celeste")])
def test_abbreviations_hyphens_and_ligatures(name, family):
    assert suggest(name, "flute", None).family == family
