"""Automatic compass extension. This package and `targets` stay numpy-free."""
from voicelib.compass.targets import (MANUAL_TOP, MAX_OCTAVES, MAX_PIPE_HZ, PEDAL_MAX_SPAN,
                                      PEDAL_TOP, ExtensionPlan, KeyPlan, LayerPlan,
                                      missing_top_keys, plan_extension, target_top)

__all__ = ["MANUAL_TOP", "MAX_OCTAVES", "MAX_PIPE_HZ", "PEDAL_MAX_SPAN", "PEDAL_TOP",
           "ExtensionPlan", "KeyPlan", "LayerPlan", "missing_top_keys", "plan_extension",
           "target_top"]
