"""Stop-name heuristics: voice type, footage, noise, perspective, division."""

import re
from fractions import Fraction

# Equals organizer's VoiceType values (pinned by a test).
VOICE_TYPES = ("flute", "string", "principal", "mixture", "reed")


def _keywords(pattern: str) -> re.Pattern:
    # Non-ASCII letters become ".", so a U+FFFD (or lost accent) still matches.
    return re.compile(re.sub(r"[^\x00-\x7f]", ".", pattern))


# First match wins; no match means principal.
_TYPES = (
    ("reed", _keywords(
        r"trompet|trumpet|tromba|posaun|bombard|contrebombard|clairon|cromorne|krummhorn|"
        r"cromhorn|basson|fagott|dulcian(?!a)|hautbois|oboe|clarinet|schalme|chalumeau|"
        r"regal|voix humaine|vox humana|cornopean|tuba|ophicleide|zink|kornett(?!.*fach)|"
        r"trąbka|puzon|fagot|obój|klarnet|regał|clarion|trombone|krumhorn|szałamaja|dulcjan|euphon|physharmonica|rankett|sordun|ranket|"
        r"cor anglais|english horn|clarinette")),
    ("mixture", _keywords(
        r"mixtur|mixture|fourniture|forniture|plein[\s-]*jeu|cymbale|cymbał|zymbel|cymbel|cimbale|zimbel|scharf|scharff|"
        r"sesquialt|rauschpfeife|rauschquint|terzian|cornet|kornett|cornett|progressio|"
        r"harmonia aeth|aliquot|carillon|akuta|mikstura|oberton|"
        r"\d+\s*(?:fach|f\.?|x|rks|chör)\b|"
        r"\b(?:xii|xi|x|ix|viii|vii|vi|iv|v|iii|ii)"
        r"(?:\s*-\s*(?:xii|xi|x|ix|viii|vii|vi|iv|v|iii|ii))?\s*$")),
    ("string", _keywords(
        r"gamb|viol|salicjonał|salcional|wiolonczela|skrzypce|salicional|salicet|salizional|aeolin|äolin|eoline|fugara|unda maris|"
        r"voix c(?:e|é)leste|vox c(?:o|oe)elestis|celeste|dolce|dulciana|geigen|cello|"
        r"violon|kontrabass|contrebasse|spitzgamba|harfenprincipal|keraulophon")),
    ("flute", _keywords(
        r"kwintaden|tercja|bordone|stopped diapason|fl(?:ö|o|ô|u|a)t|flaut|flet|bourdon|bordun|burdon|gedackt|gedeckt|gedakt|"
        r"subba(?:ss|ß)|soubasse|quintat|quintade|rohr|röhr|hohl|nachthorn|cor de nuit|"
        r"waldfl|spitzfl|koppel|pommer|nasard|nazard|nassat|tierce|terz|l[`'’]?arigot|"
        r"piccolo|octavin|sifflet|sifflöte|portunal|doppel|lieblich|echobass|"
        r"offenba(?:ss|ß)|zartfl|tibia|kryty|rurflet|kwinta(?!d)")),
)

# Digit counts are bounded so int() cannot fail on absurd input.
_FOOTAGE = re.compile(
    r"(?<![\d/])(\d{1,4}\s+\d{1,4}/\d{1,4}|\d{1,4}/\d{1,4}|\d{1,4})\s*"
    r"(?:('|’|′|fuß|fuss|fu\ufffd|ft\b)|\b(?=\s*$))")
# A bare trailing number after these is a rank count, not a footage.
_COUNT_BEFORE = re.compile(r"(?:\b[ivx]+|fach|\bf\.?|\bx|rks)\s*$")

_NOISE = re.compile(
    r"nois|special\s*:|tracker|blower|key\s*action|stop\s*action|key\s*o(n|ff)\b|keyoff|"
    r"keyon|drawstop|traktur|ambient|calcant|mechanism|shutter|motor|ger(ä|a|\ufffd)usch|"
    r"szum|ha(ł|l|\ufffd)as|bruit|wind\s*(noise|supply)|blank", re.IGNORECASE)

_PERSPECTIVES = "front|rear|close|middle|surround|direct|diffuse|far|near|distant|wet|dry"
_PREFIX = re.compile(rf"^\s*({_PERSPECTIVES})\s*:\s*", re.IGNORECASE)
_SUFFIX = re.compile(rf"\s*\(({_PERSPECTIVES})(?:\s*,\s*tremmed)?\)\s*$", re.IGNORECASE)

_ANCHES = re.compile(r"anch[e\ufffd]s", re.IGNORECASE)

# Division tag ("II.", "GO:", "012. Ped") or a bare number tag, only if text follows.
_TAG = re.compile(
    r"^\s*(?:(?:\d+\.\s*)?(?:(?:P|I{1,3}|IV|V)\.?|Ped|Pos|Rec|GO|Sw|Gt|Ch)\s*[:.]?\s+"
    r"|\d+\.\s+)(?=\S)")


def guess_voice_type(name: str) -> str:
    text = _SUFFIX.sub("", name.casefold())
    return next((kind for kind, pattern in _TYPES if pattern.search(text)), "principal")


def parse_footage(name: str) -> Fraction | None:
    text = _SUFFIX.sub("", name.casefold())
    for match in _FOOTAGE.finditer(text):
        if not match[2] and _COUNT_BEFORE.search(text, 0, match.start()):
            continue
        try:
            value = sum((Fraction(part) for part in match[1].split()), Fraction(0))
        except ZeroDivisionError:
            continue
        if value:
            return value
    return None


def format_footage(value: Fraction) -> str:
    whole, rest = divmod(value.numerator, value.denominator)
    if not rest:
        return str(whole)
    fraction = f"{rest}/{value.denominator}"
    return f"{whole} {fraction}" if whole else fraction


def footage_from_harmonic(harmonic: float) -> Fraction:
    try:
        ratio = Fraction(harmonic).limit_denominator(64)
    except OverflowError:  # infinity; NaN already raises ValueError
        ratio = 0
    if ratio <= 0:
        raise ValueError(f"bad harmonic number: {harmonic!r}")
    return Fraction(64) / ratio


def is_noise(name: str) -> bool:
    return _NOISE.search(name) is not None


def rank_perspective(name: str) -> tuple[str | None, bool]:
    match = _PREFIX.search(name) or _SUFFIX.search(name)
    return match[1].lower() if match else None, "tremmed" in name.casefold()


_NUMBER_PREFIX = re.compile(r"^\s*\d+\s*\.?\s+")
_BLOWER = re.compile(r"blower|\bmotor\b|wind\s*(noise|supply)", re.IGNORECASE)
_STOP_ACTION = re.compile(r"stop\s*action|draw\s*stop", re.IGNORECASE)
_KEY_ACTION = re.compile(r"key\s*action|key[\s-]*o(n|ff)|tracker", re.IGNORECASE)
_MIXED = re.compile(r"\bnoises\b", re.IGNORECASE)
_RELEASED = re.compile(r"\brelease\b|(key|stop)[\s-]*off", re.IGNORECASE)
_PRESS_OR_RELEASE = re.compile(r"\b(attack|release)\b|(?<=key)[\s-]*(on|off)\b"
                               r"|(?<=stop)[\s-]*(on|off)\b", re.IGNORECASE)
_ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5}
_MANUAL_NUMBER = re.compile(r"man(?:ual)?[\s_]*(\d)|(\d)\s*\.\s*man|"
                            r"(?<![\w.])(iv|v|i{1,3})(?![\w.])", re.IGNORECASE)
# abbreviation in a rank name -> what the keyboard's name holds
_DIVISION_WORDS = (("hw", ("haupt",)), ("sw", ("schwell", "swell")), ("po", ("positiv",)),
                   ("go", ("grand", "great", "go")), ("gt", ("great",)),
                   ("rec", ("recit", "récit")), ("pos", ("positi",)))


def noise_kind(name: str) -> tuple[str | None, bool]:
    """("blower" | "stop" | "key" | "mixed" | None, True for the release rank)."""
    released = _RELEASED.search(name) is not None
    for kind, pattern in (("blower", _BLOWER), ("stop", _STOP_ACTION), ("key", _KEY_ACTION),
                          ("mixed", _MIXED)):
        if pattern.search(name):
            return kind, released and kind in ("stop", "key")
    return None, False


def noise_pair_name(name: str) -> str:
    """The same for the press rank and the release rank of one noise."""
    text = _PRESS_OR_RELEASE.sub("", _SUFFIX.sub("", _NUMBER_PREFIX.sub("", name)))
    return " ".join(text.casefold().split())


def noise_keyboard(name: str, keyboards: tuple[tuple[int, str], ...]) -> int | None:
    """The keyboard (id, name) a noise rank's name points at, or None."""
    text = _SUFFIX.sub("", _NUMBER_PREFIX.sub("", name)).casefold()
    pedals = [i for i, board in keyboards if "ped" in board.casefold()]
    manuals = [i for i, board in keyboards if i not in pedals]
    if "ped" in text or re.search(r"(?<![\w])p(?=\s)", text):
        return pedals[0] if pedals else None
    for word, parts in _DIVISION_WORDS:
        if re.search(rf"(?<![\w]){word}(?![\w])", text):
            found = next((i for i, board in keyboards
                          if any(part in board.casefold() for part in parts)), None)
            if found is not None:
                return found
    match = _MANUAL_NUMBER.search(text)
    if match:
        roman = match[3]
        number = _ROMAN[roman] if roman else int(match[1] or match[2])
        if 1 <= number <= len(manuals):
            return manuals[number - 1]
    return None


def is_anches_division(name: str) -> bool:
    return _ANCHES.search(name) is not None


def clean_stop_name(name: str) -> str:
    text = _SUFFIX.sub("", _PREFIX.sub("", name))
    return " ".join(_TAG.sub("", text).split())
