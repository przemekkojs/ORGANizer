"""The synthesizer's entry: the only way the engine reaches it, imported only
where `edition.SYNTH`."""
from sound.percussion import is_percussion, make_percussion
from sound.synth.params import live_block
from sound.tuning import EQUAL_440
from sound.voice import Voice

__all__ = ["live_block", "make_voice"]


def make_voice(voice_id, name, voice_type, footage, sample_rate, *, tuning=EQUAL_440, **kwargs):
    """A synth voice, or the percussion of an accessory without pipes."""
    if is_percussion(voice_id):
        return make_percussion(voice_id, sample_rate, tuning, name)
    return Voice(voice_id, name, voice_type, footage, sample_rate, tuning=tuning, **kwargs)
