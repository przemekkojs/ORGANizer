import math
import subprocess
import sys

import pytest

from sound.synth.layout import (BANDS, L_ATTACK, L_BAND0, L_CHIFF, L_NOISE, L_OVERSHOOT,
                                LIVE_LEN, STATIC_LEN, TABLE_LEN)
from sound.synth.params import PARAM_SPECS, clean_params, live_block, resolved
from sound.synth.voicing import VOICINGS, band_energy

TYPES = list(VOICINGS)


def test_clean_params():
    raw = {"aggression": 2, "brightness": "x", "foo": 1, "width": 0.5, "choruses": 3.6,
           "noise": True}
    assert clean_params(raw) == {"aggression": 1.0, "choruses": 4}
    assert clean_params("nope") == {}
    assert clean_params({"choruses": 1}) == {"choruses": 2}
    assert clean_params({"volume_db": float("nan"), "attack": float("inf")}) == {}


def test_resolved_fills_defaults():
    r = resolved({"brightness": 0.8})
    assert set(r) == set(PARAM_SPECS) and r["brightness"] == 0.8 and r["width"] == 0.5


@pytest.mark.parametrize("voice_type", TYPES)
def test_neutral_live_block(voice_type):
    block = live_block(voice_type, {})
    want = (1.0, 1, 1, 1, 1, 0.0, 1, 1, 1, 1, 1, 1)
    assert len(block) == LIVE_LEN
    assert block == pytest.approx(want, abs=1e-9)


def test_brightness_tilts_upper_bands_monotonically():
    prev = None
    for value in (0.0, 0.25, 0.5, 0.75, 1.0):
        b = live_block("principal", {"brightness": value})
        ratio = b[L_BAND0 + 3] / b[L_BAND0]
        if prev is not None:
            assert ratio > prev
        prev = ratio


@pytest.mark.parametrize("voice_type", TYPES)
@pytest.mark.parametrize("brightness", [0.0, 0.25, 1.0])
def test_brightness_keeps_loudness(voice_type, brightness):
    energy = band_energy(voice_type)
    b = live_block(voice_type, {"brightness": brightness})
    total = sum(e * b[L_BAND0 + i] ** 2 for i, e in enumerate(energy))
    assert total == pytest.approx(sum(energy), rel=1e-6)


def test_aggression_shortens_attack_and_raises_chiff():
    hi = live_block("principal", {"aggression": 1.0})
    lo = live_block("principal", {"aggression": 0.0})
    assert (hi[L_ATTACK], hi[L_CHIFF], hi[L_OVERSHOOT]) == pytest.approx((0.5, 4.0, 1.8))
    assert (lo[L_ATTACK], lo[L_CHIFF], lo[L_OVERSHOOT]) == pytest.approx((2.0, 0.0, 0.2))


def test_noise_zero_is_silent_and_default_is_one():
    assert live_block("flute", {"noise": 0.0})[L_NOISE] == 0.0
    assert live_block("flute", {})[L_NOISE] == 1.0


def test_synth_modules_are_numpy_free():
    code = ("import sys, sound.synth.params, sound.synth.voicing, sound.synth.mixture, "
            "sound.synth.layout, sound.synth.variation; "
            "sys.exit(1 if 'numpy' in sys.modules else 0)")
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0


def test_layout_matches_the_native_module(native):
    assert native.SYNTH_STATIC_LEN == STATIC_LEN
    assert native.SYNTH_LIVE_LEN == LIVE_LEN
    assert native.SYNTH_TABLE_LEN == TABLE_LEN
    assert native.SYNTH_BANDS == len(BANDS)
    assert math.isclose(sum(len(b) for b in BANDS), 32)
