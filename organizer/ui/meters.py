"""Resource meters: Qt-free logic (sampler, colour state, layout)."""
from __future__ import annotations

from dataclasses import dataclass

FALLBACK_RAM_BYTES = 32 * 1024**3
FALLBACK_CORES = 8
WARN_AT = 0.60
HIGH_AT = 0.85
_GB = 1024**3


def level_state(fraction: float) -> str:
    fraction = min(1.0, max(0.0, fraction))
    if fraction >= HIGH_AT:
        return "high"
    if fraction >= WARN_AT:
        return "warn"
    return "ok"


@dataclass(frozen=True)
class Reading:
    fraction: float
    text: str


def _ram_reading(used: float, total: float) -> Reading:
    fraction = min(1.0, max(0.0, used / total)) if total > 0 else 0.0
    return Reading(fraction, f"RAM {used / _GB:.1f} / {total / _GB:.1f} GB")


class ResourceSampler:
    def __init__(self, psutil_module=None):
        if psutil_module is None:
            try:
                import psutil as psutil_module
            except Exception:
                psutil_module = None
        self._psutil = psutil_module

    def ram(self) -> Reading:
        try:
            mem = self._psutil.virtual_memory()
            total = float(mem.total)
            if total <= 0:
                raise ValueError("total")
            return _ram_reading(float(mem.used), total)
        except Exception:
            return _ram_reading(0.0, float(FALLBACK_RAM_BYTES))

    def cores(self) -> int:
        try:
            count = self._psutil.cpu_count()
            if count is not None and int(count) > 0:
                return int(count)
        except Exception:
            pass
        return FALLBACK_CORES

    def cpu(self) -> Reading:
        cores = self.cores()
        try:
            percent = float(self._psutil.cpu_percent(interval=None))
        except Exception:
            percent = 0.0
        fraction = min(1.0, max(0.0, percent / 100.0))
        return Reading(fraction, f"CPU {percent:.0f}% of {cores} cores")


def poly_reading(active_pipes: int, max_polyphony: int) -> Reading:
    fraction = 0.0
    if max_polyphony > 0:
        fraction = min(1.0, max(0.0, active_pipes / max_polyphony))
    return Reading(fraction, f"Polyphony {active_pipes} / {max_polyphony}")


@dataclass(frozen=True)
class MeterLayout:
    x: int
    bar_width: int


def meter_layout(menubar_width: int, left_limit: int, right_limit: int,
                 preferred_bar_width: int = 90, min_bar_width: int = 40,
                 spacing: int = 10, bars: int = 3) -> MeterLayout | None:
    available = right_limit - left_limit
    gaps = spacing * (bars - 1)
    bar = min(preferred_bar_width, (available - gaps) // bars)
    if bar < min_bar_width:
        return None
    width = bars * bar + gaps
    x = (menubar_width - width) // 2
    x = max(left_limit, min(x, right_limit - width))
    return MeterLayout(x, bar)
