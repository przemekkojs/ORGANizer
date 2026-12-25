"""The sampler's entry: the only way the engine reaches it, imported only where
`edition.SAMPLER`."""
from sound.sample_loader import LoadJob, SampleLoader, SamplesLoaded
from sound.sampler_voice import SamplerVoice, SilentVoice

__all__ = ["LoadJob", "SampleLoader", "SamplerVoice", "SamplesLoaded", "SilentVoice",
           "make_voice"]


def make_voice(*args, **kwargs) -> SamplerVoice:
    return SamplerVoice(*args, **kwargs)
