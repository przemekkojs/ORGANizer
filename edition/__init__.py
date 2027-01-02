"""What this build of ORGANizer includes.

The repository describes "full": everything is on. `tools/stage.py` writes its
own copy of this file into a cut-down build (`packaging/editions.toml`). Ask for
a capability, never for a name, and read it at call time (`import edition`), so
a test can change it. No imports here: every package may import this one.
"""

NAME = "full"
SYNTH = True
SAMPLER = True
VOICE_PARAMS = True
FIT = True
HARMONIZER = True
MAX_VOICES = 256
MAX_POLYPHONY = 16384
# The modules a package of this edition must not be able to import (its self-test).
EXCLUDED = ()


def sound() -> bool:
    """The edition has a sound engine."""
    return SYNTH or SAMPLER


def library() -> bool:
    """The edition has the voice library (imported sample sets)."""
    return SAMPLER or FIT
