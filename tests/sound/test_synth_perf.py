"""Render-time budget of 1000 synth pipes (``ORGANIZER_PERF=1``)."""
import os
import time

import numpy as np
import pytest

from sound.synth.params import live_block
from sound.synth.pipe import build_pipe_data
from sound.synth.voicing import VOICINGS

pytestmark = pytest.mark.skipif(os.environ.get("ORGANIZER_PERF") != "1",
                                reason="set ORGANIZER_PERF=1")

RATE = 48000
FRAMES = 512


def test_1000_synth_instances_fit_half_a_512_buffer(native):
    engine = native.Engine(RATE, 2048, threads=0, seed=1)
    try:
        types = list(VOICINGS)
        for voice_id, voice_type in enumerate(types):
            engine.set_param_block(voice_id, np.asarray(live_block(voice_type, {}), np.float32), False)
        sources = {}
        handle = 0
        for i in range(1000):
            voice_id = i % len(types)
            note = 36 + (i * 7) % 61
            if (voice_id, note) not in sources:
                f0 = 440.0 * 2 ** ((note - 69) / 12)
                data = build_pipe_data(voice_id, types[voice_id], note, f0, 0, 1.0, RATE)
                sources[(voice_id, note)] = engine.add_synth(data.tables, data.statics, voice_id, RATE)
            handle += 1
            engine.start(handle, sources[(voice_id, note)], i % 4, f0 / RATE, 0.001)
        out = np.zeros((FRAMES, 2), dtype=np.float32)
        times = []
        for block in range(2020):
            t = time.perf_counter()
            engine.render(out)
            if block >= 20:
                times.append(time.perf_counter() - t)
        period = FRAMES / RATE
        p50, p99, worst = (float(np.percentile(times, q)) for q in (50, 99, 100))
        print(f"\nsynth 1000 instances: p50 {p50 * 1e6:.0f} us, p99 {p99 * 1e6:.0f} us "
              f"({100 * p99 / period:.1f} % of period), max {worst * 1e6:.0f} us")
        assert engine.stats().active == 1000
        assert p99 < 0.5 * period
        assert worst < period
    finally:
        engine.close()
