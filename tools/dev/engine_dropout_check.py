"""Count audio dropouts of the Rust engine on a real output device.

    python tools/dev/engine_dropout_check.py --buffer 512 --voices 2000
    python tools/dev/engine_dropout_check.py --driver wasapi-exclusive

Silent (master 0.0) unless ``--audible`` (master 0.2). Prints
``underruns=<n> p99_render_ms=<x> max_render_ms=<y> threads=<t>`` (render
times are measured around ``Engine.render`` inside the stream callback);
details go to stderr. Exit code 0 without underruns, 1 with them, 2 when the
stream cannot be opened or stops.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[2]))

import numpy as np  # noqa: E402

from sound.native import create_engine  # noqa: E402
from sound.process import SWITCH_INTERVAL, SoundDeviceBackend  # noqa: E402
from sound.settings import DRIVER_SHARED, DRIVERS  # noqa: E402

SOURCES = 200
TABLE_LEN = 65536  # 200 of them are 52 MB: reads miss the cache, like samples
BUSES = 6
GAIN = 0.0005
AUDIBLE_MASTER = 0.2


def start_load(engine, voices: int) -> None:
    """Upload the sources, start ``voices`` instances and drain the commands
    (rendering offline, so set the master volume before this)."""
    phase = 2.0 * np.pi * np.arange(TABLE_LEN) / TABLE_LEN
    table = sum(np.sin(k * phase) / k for k in range(1, 9))
    table = (0.9 * table / np.abs(table).max()).astype(np.float32)
    sources = [engine.add_table(table) for _ in range(SOURCES)]
    scratch = np.zeros((1024, 2), np.float32)
    engine.render(scratch)  # the master ramp ends before anything sounds
    for i in range(voices):
        engine.start(i + 1, sources[i % SOURCES], i % BUSES,
                     (0.5 + (i % 97) * 0.0155) / TABLE_LEN, GAIN,
                     ((i % 21) - 10) / 10)
    while True:
        engine.flush()
        engine.render(scratch)
        if engine.stats().backlog == 0:
            break
    engine.render(scratch)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--buffer", type=int, default=512)
    parser.add_argument("--voices", type=int, default=2000)
    parser.add_argument("--seconds", type=float, default=60.0)
    parser.add_argument("--device", default=None, help="'<name>, <host API>'")
    parser.add_argument("--driver", choices=DRIVERS, default=DRIVER_SHARED)
    parser.add_argument("--rate", type=int, default=48000)
    parser.add_argument("--audible", action="store_true",
                        help=f"master {AUDIBLE_MASTER} instead of silence")
    args = parser.parse_args(argv)

    sys.setswitchinterval(SWITCH_INTERVAL)  # as in the sound process
    engine = create_engine(args.rate, args.voices)
    backend = SoundDeviceBackend()
    # Preallocated: the callback only writes into them.
    capacity = int(args.seconds * args.rate / max(1, args.buffer) * 4) + 1000
    times = np.zeros(capacity)
    starts = np.zeros(capacity)
    count = 0

    def render(out):
        nonlocal count
        start = time.perf_counter()
        engine.render(out)
        if count < capacity:
            starts[count] = start
            times[count] = time.perf_counter() - start
            count += 1

    try:
        engine.set_master(AUDIBLE_MASTER if args.audible else 0.0)
        start_load(engine, args.voices)
        active = engine.stats().active  # also resets render_ns_max
        try:
            backend.open(args.device, args.rate, args.buffer, render,
                         exclusive=args.driver != DRIVER_SHARED)
        except Exception as exc:  # noqa: BLE001 - reported as the result
            print(f"error={type(exc).__name__}: {exc}")
            return 2
        opened = _describe(backend)
        end = time.monotonic() + args.seconds
        while time.monotonic() < end and backend.is_active():
            engine.flush()
            time.sleep(0.05)
        stopped = not backend.is_active()
        backend.close()
        stats = engine.stats()
        ms = times[:count] * 1000.0
        if stopped or not count or engine.poisoned:
            print(f"error=stream stopped or engine failed after {count} callbacks")
            return 2
        print(f"underruns={backend.underruns} p99_render_ms={np.percentile(ms, 99):.3f} "
              f"max_render_ms={ms.max():.3f} threads={stats.threads}")
        gaps = np.diff(starts[:count]) * 1000.0
        print(f"{opened}; active={active}->{stats.active} callbacks={count} "
              f"(expected {args.seconds * args.rate / args.buffer:.0f}) "
              f"period_ms={args.buffer / args.rate * 1000:.3f} "
              f"p50_render_ms={np.percentile(ms, 50):.3f} "
              f"max_gap_ms={gaps.max() if gaps.size else 0:.3f} "
              f"engine_max_ms={stats.render_ns_max / 1e6:.3f}", file=sys.stderr)
        return 0 if backend.underruns == 0 else 1
    finally:
        backend.close()  # the stream stops rendering first
        engine.close()


def _describe(backend: SoundDeviceBackend) -> str:
    import sounddevice as sd

    stream = backend._stream
    info = sd.query_devices(stream.device)
    api = sd.query_hostapis(info["hostapi"])["name"]
    return (f"device='{info['name']}, {api}' channels={stream.channels} "
            f"latency_ms={stream.latency * 1000:.1f}")


if __name__ == "__main__":
    sys.exit(main())
