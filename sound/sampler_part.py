"""The sampler's entry: the only way the engine reaches it, imported only where
`edition.SAMPLER`."""
from sound.sample_loader import LoadJob, SampleLoader, SamplesLoaded
from sound.sampler_voice import SamplerVoice, SilentVoice
from sound.section_samples import PercussionSetError, SampledPercussion

__all__ = ["LoadJob", "SampleLoader", "SamplerVoice", "SamplesLoaded", "SilentVoice",
           "make_percussion", "make_voice"]


def make_voice(*args, **kwargs) -> SamplerVoice:
    return SamplerVoice(*args, **kwargs)


def make_percussion(voice_id: int, name: str, set_id: str, library_root: str):
    """An accessory's WAV set, or a silent voice when none of it can be read."""
    try:
        return SampledPercussion(voice_id, name, set_id, library_root)
    except PercussionSetError:
        return SilentVoice(voice_id, name)
