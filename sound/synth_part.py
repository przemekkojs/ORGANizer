"""The synthesizer's entry: the only way the engine reaches it, imported only
where `edition.SYNTH`."""
from sound.synth.params import live_block
from sound.voice import Voice

__all__ = ["live_block", "make_voice"]


def make_voice(*args, **kwargs) -> Voice:
    return Voice(*args, **kwargs)
