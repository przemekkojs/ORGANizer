"""Index layout of the static and live vectors; mirrors native/organ_engine/src/synth.rs."""

BANDS = ((1,), (2, 3, 4), tuple(range(5, 11)), tuple(range(11, 33)))
TABLE_LEN = 2048
MAX_HARMONIC = 32
UPPER_HARMONIC = 128  # with `SpectrumParams.upper_db` the fourth band table goes up to here

STATIC_LEN = 23
S_TAU0 = 0          # 0..3 attack time constant per band
S_OVER0 = 4         # 4..7 attack overshoot per band
S_OVER_TAU = 8
S_REL_TAU = 9
S_CHIFF_GAIN = 10
S_CHIFF_FREQ = 11
S_CHIFF_Q = 12
S_CHIFF_TAU = 13
S_NOISE_GAIN = 14
S_NOISE_FREQ = 15
S_NOISE_Q = 16
S_PAN = 17
S_DETUNE = 18
S_DRIFT_RATE = 19
S_DRIFT_PITCH = 20
S_DRIFT_AMP = 21
S_OCTAVE_POS = 22

LIVE_LEN = 12
L_VOLUME = 0
L_BAND0 = 1         # 1..4
L_TREBLE_DB = 5
L_ATTACK = 6
L_OVERSHOOT = 7
L_CHIFF = 8
L_NOISE = 9
L_RELEASE = 10
L_WIDTH = 11
