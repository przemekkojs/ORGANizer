"""Per-profile sound options and their defaults (Qt-free).

See docs/superpowers/specs/2026-12-15-organ-engine-design.md. The engine does
not use them yet."""

ENGINE_MODES = ("synth", "sampler", "off")
TEMPERAMENTS = (
    "equal", "original", "werckmeister3", "kirnberger3", "vallotti", "meantone4",
)
SELECTABLE_ENGINE_MODES = ("synth", "off")  # plan 4 adds "sampler"
# The synthesizer has no "original" tuning; only sample sets carry one.
SELECTABLE_TEMPERAMENTS: dict[str, tuple[str, ...]] = {
    "synth": tuple(t for t in TEMPERAMENTS if t != "original"),
    "sampler": TEMPERAMENTS,
    "off": TEMPERAMENTS,
}
DEFAULT_ENGINE_MODE = "synth"
DEFAULT_TEMPERAMENT = "equal"
DEFAULT_TUNING_A4 = 440.0
MIN_TUNING_A4 = 380.0
MAX_TUNING_A4 = 480.0


def read_engine_mode(value) -> str:
    return value if value in ENGINE_MODES else DEFAULT_ENGINE_MODE


def effective_engine_mode(mode: str) -> str:
    """The mode that can actually run: an unavailable one is silent."""
    return mode if mode in SELECTABLE_ENGINE_MODES else "off"


def read_temperament(value) -> str:
    return value if value in TEMPERAMENTS else DEFAULT_TEMPERAMENT


def read_tuning_a4(value) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return DEFAULT_TUNING_A4
    if not MIN_TUNING_A4 <= value <= MAX_TUNING_A4:
        return DEFAULT_TUNING_A4
    return float(value)
