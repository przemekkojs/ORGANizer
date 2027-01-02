"""Where the pipes stand: the pan of each pipe and the cues of a keyboard's
placement. Numpy-free (the app imports it). The numbers are tuned by ear."""
from __future__ import annotations

from dataclasses import dataclass

LEFT_RIGHT = ("left", "center", "right")
HEIGHTS = ("bottom", "middle", "top")
DEPTHS = ("near", "middle", "far", "positiv")

# Pan scale: -100 (left) .. 100 (right).
MAX_PAN = 100.0
TOP_NOTE = 96  # the pipes of this note pair stand closest to the centre
WIDTH_SPREAD = 70.0  # what width 100 adds on each side
MAX_WIDTH = 100

_LR_OFFSET = {"left": -35.0, "center": 0.0, "right": 35.0}
# (gain dB, low shelf dB, high shelf dB, delay ms)
_HEIGHT = {"bottom": (0.0, 1.0, -1.5, 0.0),
           "middle": (0.0, 0.0, 0.0, 1.5),
           "top": (-0.5, 0.0, 1.5, 3.0)}
# (gain dB, high shelf dB, delay ms, reverb send)
_DEPTH = {"near": (1.5, 1.5, 0.0, 0.7),
          "middle": (0.0, 0.0, 4.0, 1.0),
          "far": (-2.5, -4.0, 8.0, 1.5),
          # Rückpositiv: in front, low on the gallery rail; ignores height and lr.
          "positiv": (2.0, 3.0, 0.0, 0.45)}
PEDAL_GAIN_DB = 4.0
PEDAL_LOW_DB = 4.0
PEDAL_SYNTH_GAIN_DB = 3.0  # synth pipes only: recordings keep their own balance


def default_height(pedal: bool) -> str:
    return "bottom" if pedal else "middle"


@dataclass(frozen=True)
class Placement:
    lr: str = "center"
    height: str = "middle"
    depth: str = "middle"
    pedal: bool = False


@dataclass(frozen=True)
class BusCues:
    gain: float  # linear
    low_db: float
    high_db: float
    delay_ms: float
    send: float  # linear, into the reverb
    pan_offset: float  # on the pan scale


NEUTRAL_CUES = BusCues(1.0, 0.0, 0.0, 0.0, 1.0, 0.0)


def bus_cues(placement: Placement) -> BusCues:
    positiv = placement.depth == "positiv"
    h_gain, h_low, h_high, h_delay = (
        (0.0, 0.0, 0.0, 0.0) if positiv else _HEIGHT[placement.height])
    d_gain, d_high, d_delay, send = _DEPTH[placement.depth]
    gain_db = h_gain + d_gain + (PEDAL_GAIN_DB if placement.pedal else 0.0)
    low_db = h_low + (PEDAL_LOW_DB if placement.pedal else 0.0)
    return BusCues(10.0 ** (gain_db / 20.0), low_db, h_high + d_high,
                   h_delay + d_delay, send,
                   0.0 if positiv else _LR_OFFSET[placement.lr])


def pipe_pan(note: int, width: int, offset: float) -> float:
    """The pan (-1..1) of the pipe of MIDI ``note``: C side (even notes) left,
    C# side right, the lower the further out."""
    width = max(-MAX_WIDTH, min(MAX_WIDTH, width))
    spread = float(max(1, (TOP_NOTE - note) // 2 + 1))
    if width >= 0:
        spread += WIDTH_SPREAD * width / MAX_WIDTH
    else:
        spread *= 1.0 + width / MAX_WIDTH
    pan = (-spread if note % 2 == 0 else spread) + offset
    return max(-MAX_PAN, min(MAX_PAN, pan)) / MAX_PAN
