"""The sound a stop name suggests, as synth parameter values (no numpy).

Values are offsets from the defaults, chosen by hand (see the design of 2026-12-22).
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction

from sound.synth.params import PARAM_SPECS, clean_params


@dataclass(frozen=True)
class Suggestion:
    family: str
    suffix: str | None
    params: dict[str, float]


def _family(family: str, pattern: str, vol: float = 0.0, br: float = 0.0, ag: float = 0.0, wd: float = 0.0,
            **other: float):
    offsets = {"volume_db": vol, "brightness": br, "aggression": ag, "width": wd, **other}
    return family, re.compile(pattern), offsets


_FLOTE = r"fl(?:o|oe|u)t"   # flote, floete, flute (accents are folded first)

# Specific names before the general ones they contain; patterns start at a word.
_FAMILIES = (
    _family("Mixtur", r"\bmixtur", choruses=4),
    _family("Sesquialtera", r"\bsesquialt", choruses=2),
    _family("Rauschpfeife", r"\brausch ?pfeife", br=0.06, choruses=2),
    _family("Fourniture", r"\bfourniture", choruses=3),
    _family("Harmonia", r"\bharmoni(?:ka\b|a ae?th)", choruses=4),
    _family("Scharf", r"\bscharff?\b", br=0.08, choruses=3),
    _family("Cymbel", r"\b(?:cymbel|zimbel)", vol=-1, br=0.12, choruses=3),
    _family("Cornett", r"\bcornett?\b", choruses=3),
    _family("Vox Celeste", r"\b(?:celeste|c(?:o|oe|a|ae)?elestis|unda maris)\b", vol=-9, br=-0.12, ag=-0.15, detune_cents=7),
    _family("Vox Humana", r"\bvo(?:x|ix) huma(?:na|ine)\b", vol=-7, nasal=1.0, detune_cents=7),
    # High-pressure reeds (the Floating Division): their loudness is the stop's
    # gain (sound.section_core); here only the character.
    _family("Chamade", r"\bchamade", br=0.35, ag=0.40, wd=0.05),
    _family("Tuba", r"\btuba", br=-0.22, ag=-0.20, wd=0.35),
    _family("Trompette harmonique", r"\btromp\w* harm(?:oni|\b)|\bharmonic trumpet\b", vol=-1, br=-0.08, ag=-0.05),
    _family("Trompette", r"\b(?:trompet|trumpet)", vol=1, br=0.12, ag=0.10),
    _family("Clairon", r"\bclairon\b", vol=1, br=0.20, ag=0.10),
    _family("Bombarde", r"\b(?:bombard|posaun)", vol=4, br=-0.18, ag=0.15, wd=0.10),
    _family("Krummhorn", r"\b(?:krumm?horn|cromorne)", vol=-3, br=0.02, ag=0.10, nasal=0.5),
    _family("Oboe", r"\b(?:oboe|hautbois)", vol=-2, nasal=0.25),
    _family("Clarinet", r"\b(?:clarinet|klarnet)", vol=-1, br=-0.06, ag=-0.05, wd=0.15),
    _family("Fagott", r"\bfagott?\b", vol=-1, br=-0.20),
    _family("Dulzian", r"\b(?:dulzian|dulcian\b|rankett)", vol=-5, br=-0.30, nasal=0.7),
    _family("Regal", r"\bregal", vol=-7, nasal=1.0),
    _family("Flute harmonique", rf"\b{_FLOTE}e? harm(?:oni|\b)|\bharmonic flute\b", vol=1, br=0.05, ag=0.20, wd=0.10),
    _family("Traversflöte", rf"\btravers ?{_FLOTE}|\b{_FLOTE}e? trav(?:ers|\b)", br=0.12, ag=0.20),
    _family("Holzflöte", rf"\b(?:holz|hohl) ?(?:{_FLOTE}|gedackt)", br=-0.05, wd=0.10),
    _family("Doppelgedackt", r"\bdoppel ?ged", vol=2, br=-0.20),
    _family("Gedackt", r"\bged(?:ackt|akt|act)"),
    _family("Flöte", rf"\b{_FLOTE}(?:e|en)?(?:bass)?\b", vol=1, br=0.05, ag=0.05),
    _family("Quintade", r"\bquintat|\bquintade", vol=-3, quint=0.6),
    _family("Quint", r"\bquint(?:a|e|bass)?\b", br=-0.08),
    _family("Untersatz", r"\buntersatz", vol=3),
    _family("Subbass", r"\bsub ?bass?\b|\bsubbass", vol=2),
    _family("Echobass", r"\b(?:echo|zart) ?bass", vol=-6, br=-0.08, ag=-0.10),
    _family("Gemshorn", r"\bgemshorn", vol=-3, br=-0.10),
    _family("Gamba", r"\bgamb[ae]", vol=2, br=0.05, ag=0.20),
    _family("Salicional", r"\b(?:salicional|salicet)", vol=-1),
    _family("Aeoline", r"\b(?:aeoline|aoline|eoline)", vol=-9, br=-0.12, ag=-0.15),
    _family("Contrabass", r"\b(?:contra|kontra) ?bass", vol=2),
    _family("Cello", r"\b(?:violon)?cell?o\b"),
    _family("Violon", r"\bviolon(?:bass)?\b", vol=1),
    _family("Montre", r"\bmontre\b", vol=2, br=-0.08, wd=0.25),
    _family("Diapason", r"\bdiapason\b", vol=2, wd=0.15),
    _family("Principal", r"\b(?:principal|prinzipal|pryncypal)", vol=2),
    _family("Octav", r"\bo[ck]tav(?:e|bass)?\b"),
    _family("Choral", r"\bchoral(?:bass)?\b"),
)
# Schalmey is both a string and a reed: the voice type decides.
_SCHALMEY = re.compile(r"\bschalm(?:ey|ei|ay|ai)\b")
_SCHALMEY_STRING = _family("Schalmey", "", vol=-1, br=0.15, ag=-0.15)[2]
_SCHALMEY_REED = _family("Schalmey", "", vol=-1, br=0.02, nasal=0.2)[2]

_SUFFIXES = {"solo": {"volume_db": 3.0, "aggression": 0.15},
             "major": {"brightness": 0.06, "aggression": 0.08},
             "minor": {"brightness": -0.06, "aggression": -0.08},
             "klein": {"volume_db": -9.0}}
_SUFFIX = re.compile(r"\b(solo|major|minor|klein)\b")
# Rank count: "5x", "5 fach", "5 f", or a Roman numeral that is not a division tag ("II. Mixtur IV").
_RANKS = re.compile(r"(?<![\d/])(\d{1,2}) ?(?:x|fach|f\.?)(?![a-z])")
_ROMAN = re.compile(r"\b(xii|xi|x|ix|viii|vii|vi|iv|v|iii|ii)\b(?!\.)")
_ROMAN_VALUES = {r: i for i, r in enumerate("ii iii iv v vi vii viii ix x xi xii".split(), start=2)}
# A stopped flute, not a principal.
_NONE = re.compile(r"\bstop(?:ped|t|'d|’d)? diapason\b|\bdiapason (?:stopped|bouche)\b")


def _fold(name: str) -> str:
    text = name.casefold().replace("ł", "l").replace("æ", "ae").replace("œ", "oe").replace("-", " ")
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c))


def _rank_count(text: str) -> int | None:
    digits = _RANKS.search(text)
    if digits:
        return int(digits.group(1))
    roman = _ROMAN.findall(text)
    return _ROMAN_VALUES[roman[-1]] if roman else None


def suggest(name: str, voice_type: str, footage: Fraction | None) -> Suggestion | None:
    """The preset of ``name``, as parameter values; ``None`` for a name that suggests nothing."""
    text = _fold(name)
    if _NONE.search(text):
        return None
    if _SCHALMEY.search(text):
        family, offsets = "Schalmey", _SCHALMEY_STRING if voice_type == "string" else _SCHALMEY_REED
    else:
        found = next(((f, o) for f, pattern, o in _FAMILIES if pattern.search(text)), None)
        if found is None:
            return None
        family, offsets = found
    offsets = dict(offsets)
    chorus = offsets.pop("choruses", None)
    suffix = _SUFFIX.search(text)
    suffix = suffix.group(1) if suffix else None
    for key, value in _SUFFIXES.get(suffix, {}).items():
        offsets[key] = offsets.get(key, 0.0) + value
    params = {}
    for key, value in offsets.items():
        spec = PARAM_SPECS[key]
        params[key] = round(min(spec.maximum, max(spec.minimum, spec.default + value)), 4)
    if voice_type == "mixture":
        chorus = _rank_count(text) or chorus
        if chorus:
            params["choruses"] = float(min(6, max(2, chorus)))
    return Suggestion(family, suffix, params)


def effective_params(name: str, voice_type: str, footage: Fraction | None,
                     overrides: Mapping[str, float]) -> dict[str, float]:
    """The name's preset with the hand settings on top, in the form the engine takes."""
    found = suggest(name, voice_type, footage)
    return clean_params({**(found.params if found else {}), **overrides})
