"""Which keys get generated, from which keys, and how (numpy-free)."""
from collections.abc import Iterable
from dataclasses import dataclass

from voicelib.voicefile import VoiceFile

MANUAL_TOP = 96
PEDAL_TOP = 65
PEDAL_MAX_SPAN = 32
MAX_OCTAVES = 2
MAX_PIPE_HZ = 8372.0
EXTENSION_KEY = "compass_extension"  # VoiceFile.extra key of the extension record


def target_top(compass: tuple[int, int]) -> int:
    low, high = compass
    if high - low + 1 <= PEDAL_MAX_SPAN and high <= PEDAL_TOP + 2:
        return PEDAL_TOP
    return MANUAL_TOP


def missing_top_keys(keys: Iterable[int], compass: tuple[int, int]) -> tuple[int, ...]:
    real = list(keys)
    if not real:
        return ()
    return tuple(range(max(real) + 1, target_top(compass) + 1))


@dataclass(frozen=True)
class LayerPlan:
    layer_index: int
    mode: str  # "transpose" | "reuse" | "break"
    octaves: int


@dataclass(frozen=True)
class KeyPlan:
    target: int
    source: int
    octaves: int
    layers: tuple[LayerPlan, ...]


@dataclass(frozen=True)
class ExtensionPlan:
    keys: tuple[KeyPlan, ...]
    skipped: tuple[int, ...]


def _layer_plan(index: int, layer, octaves: int) -> LayerPlan:
    if layer.sounding_note is None:
        return LayerPlan(index, "reuse", 0)
    hz = layer.pitch_hz if layer.pitch_hz is not None else layer.nominal_hz
    if hz is not None and hz * 2 ** octaves > MAX_PIPE_HZ:
        return LayerPlan(index, "break", 0)
    return LayerPlan(index, "transpose", octaves)


def plan_extension(voice: VoiceFile) -> ExtensionPlan:
    if voice.noise_role:
        return ExtensionPlan((), ())
    real = {k.key: k for k in voice.keys if any(not l.generated for l in k.layers)}
    plans, skipped = [], []
    present = [k.key for k in voice.keys]  # generated keys count as present
    for target in missing_top_keys(present, voice.compass):
        for octaves in range(1, MAX_OCTAVES + 1):
            source = target - 12 * octaves
            if source in real:
                layers = tuple(_layer_plan(i, layer, octaves)
                               for i, layer in enumerate(real[source].layers)
                               if not layer.generated)
                plans.append(KeyPlan(target, source, octaves, layers))
                break
        else:
            skipped.append(target)
    return ExtensionPlan(tuple(plans), tuple(skipped))


def real_keys(voice: VoiceFile) -> tuple[int, ...]:
    return tuple(k.key for k in voice.keys if any(not l.generated for l in k.layers))


def missing_real_keys(voice: VoiceFile) -> tuple[int, ...]:
    """Keys an extension would add to the voice as imported (generated ones ignored)."""
    return missing_top_keys(real_keys(voice), voice.compass)


def is_extended(voice: VoiceFile) -> bool:
    return EXTENSION_KEY in voice.extra or any(
        l.generated for k in voice.keys for l in k.layers)
