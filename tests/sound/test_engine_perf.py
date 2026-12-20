"""Render-time budget of the Rust engine (``ORGANIZER_PERF=1``)."""
import os
import time

import numpy as np
import pytest

from tools.dev.engine_dropout_check import start_load

pytestmark = pytest.mark.skipif(
    os.environ.get("ORGANIZER_PERF") != "1", reason="set ORGANIZER_PERF=1")


def test_2000_stereo_interpolated_pipes_fit_half_a_512_buffer(native):
    engine = native.Engine(48000, 2000, seed=1)
    try:
        start_load(engine, 2000)
        out = np.zeros((512, 2), np.float32)
        times = []
        for _ in range(2020):
            start = time.perf_counter()
            engine.render(out)
            times.append((time.perf_counter() - start) * 1000)
        times = np.array(times[20:])
        p50_ms, p99_ms = np.percentile(times, [50, 99])
        max_ms = times.max()
        stats = engine.stats()
        print(f"p50={p50_ms:.3f} p99={p99_ms:.3f} max={max_ms:.3f} ms "
              f"threads={stats.threads}")
        period_ms = 512 / 48000 * 1000   # 10.667
        assert p99_ms < 0.5 * period_ms and max_ms < period_ms
        assert stats.active == 2000
    finally:
        engine.close()
