"""Automatic compass extension. This package and `targets` stay numpy-free."""
from voicelib.compass.targets import (
    EXTENSION_KEY, MANUAL_TOP, MAX_OCTAVES, MAX_PIPE_HZ, PEDAL_MAX_SPAN, PEDAL_TOP,
    ExtensionPlan, KeyPlan, LayerPlan, is_extended, missing_real_keys, missing_top_keys,
    plan_extension, real_keys, target_top)

__all__ = [
    "EXTENSION_KEY", "MANUAL_TOP", "MAX_OCTAVES", "MAX_PIPE_HZ", "PEDAL_MAX_SPAN",
    "PEDAL_TOP", "ExtensionPlan", "KeyPlan", "LayerPlan", "is_extended",
    "missing_real_keys", "missing_top_keys", "plan_extension", "real_keys", "target_top"]
