"""Turn a bank id into an impulse (runs in the engine process)."""
from __future__ import annotations

from collections.abc import Callable

from pathlib import Path

from sound.reverb.bank import BUILTIN_PREFIX, LIBRARY_PREFIX
from sound.reverb.spec import BUILTIN_SPECS

# (reverb id, sample rate) -> (left, right) float32 arrays, or None if unknown
Resolver = Callable[[str, int], "tuple | None"]


def builtin_resolver(reverb_id: str, sample_rate: int):
    """The generated rooms; every other id is unknown (``None``)."""
    if not reverb_id.startswith(BUILTIN_PREFIX):
        return None
    spec = BUILTIN_SPECS.get(reverb_id[len(BUILTIN_PREFIX):])
    if spec is None:
        return None
    from sound.reverb.generate import generate_impulse  # numpy: engine process only
    return generate_impulse(spec, sample_rate)


def default_resolver(reverb_id: str, sample_rate: int, library_root=None):
    """Built-in rooms, then the library's (``library:<id>`` under ``library_root``)."""
    impulse = builtin_resolver(reverb_id, sample_rate)
    if impulse is not None or not reverb_id.startswith(LIBRARY_PREFIX) or not library_root:
        return impulse
    from sound.reverb.library_impulse import load_library_impulse  # numpy
    return load_library_impulse(Path(library_root), reverb_id[len(LIBRARY_PREFIX):],
                                sample_rate)
