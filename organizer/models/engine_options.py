"""Per-profile sound options and their defaults (Qt-free).

See docs/archive/specs/2026-12-15-organ-engine-design.md. The engine does
not use them yet."""
import edition

ENGINE_MODES = ("synth", "sampler", "off")
TEMPERAMENTS = (
    "equal", "original", "werckmeister3", "kirnberger3", "vallotti", "meantone4",
)
SELECTABLE_ENGINE_MODES = ("synth", "sampler", "off")
# The synthesizer has no "original" tuning; only sample sets carry one.
SELECTABLE_TEMPERAMENTS: dict[str, tuple[str, ...]] = {
    "synth": tuple(t for t in TEMPERAMENTS if t != "original"),
    "sampler": TEMPERAMENTS,
    "off": TEMPERAMENTS,
}
DEFAULT_ENGINE_MODE = "synth"
DEFAULT_TEMPERAMENT = "equal"
DEFAULT_TUNING_A4 = 440.0
DEFAULT_REVERB_ID = "none"
DEFAULT_REVERB_DRY = 100
DEFAULT_REVERB_ROOM = 35
DEFAULT_REVERB_WIDTH = 140  # percent; 100 = the room as it is
MAX_REVERB_WIDTH = 200
MAX_LEVEL = 100
MIN_TUNING_A4 = 380.0
MAX_TUNING_A4 = 480.0


def read_engine_mode(value) -> str:
    return value if value in ENGINE_MODES else DEFAULT_ENGINE_MODE


def selectable_modes() -> tuple[str, ...]:
    """The modes this edition can run."""
    present = {"synth": edition.SYNTH, "sampler": edition.SAMPLER}
    return tuple(mode for mode in SELECTABLE_ENGINE_MODES if present.get(mode, True))


def default_new_mode() -> str:
    """The mode a new profile stores (`DEFAULT_ENGINE_MODE` is what a missing
    field means on disk)."""
    return selectable_modes()[0]


def effective_engine_mode(mode: str) -> str:
    """The mode that can actually run: an unavailable one is silent."""
    return mode if mode in selectable_modes() else "off"


def read_temperament(value) -> str:
    return value if value in TEMPERAMENTS else DEFAULT_TEMPERAMENT


def read_tuning_a4(value) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return DEFAULT_TUNING_A4
    if not MIN_TUNING_A4 <= value <= MAX_TUNING_A4:
        return DEFAULT_TUNING_A4
    return float(value)


def read_reverb_id(value) -> str:
    """A bank id (``none``, ``builtin:<size>``, ``library:<id>``)."""
    if isinstance(value, str) and value.strip():
        return value
    return DEFAULT_REVERB_ID


def valid_level(value) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and value == value  # not NaN
        and float(value).is_integer()
        and 0 <= value <= MAX_LEVEL
    )


def read_level(value, default: int) -> int:
    """A 0..100 whole-number level; anything else is ``default``."""
    return int(value) if valid_level(value) else default


def valid_width(value) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and value == value  # not NaN
        and float(value).is_integer()
        and 0 <= value <= MAX_REVERB_WIDTH
    )


def read_width(value) -> int:
    """A 0..200 whole-number reverb width; anything else is the default."""
    return int(value) if valid_width(value) else DEFAULT_REVERB_WIDTH


# How the interface names the temperaments, in the order it lists them.
TEMPERAMENT_LABELS = (
    ("Equal", "equal"),
    ("Original (from samples)", "original"),
    ("Werckmeister III", "werckmeister3"),
    ("Kirnberger III", "kirnberger3"),
    ("Vallotti", "vallotti"),
    ("Quarter-comma meantone", "meantone4"),
)
