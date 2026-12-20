"""``python -m tools.voice_fit measure|fit|attack|report`` (see sound/README.md "Voice fitting")."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

TYPES = ("principal", "flute", "string", "reed", "mixture")


def _types(value: str) -> tuple[str, ...]:
    return TYPES if value == "all" else (value,)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m tools.voice_fit")
    sub = p.add_subparsers(dest="command", required=True)
    m = sub.add_parser("measure", help="harmonic CSV and plot of the recordings")
    m.add_argument("--type", required=True, choices=(*TYPES, "all"))
    m.add_argument("--samples", default="fit_samples")
    m.add_argument("--out", default="renders/fit")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "measure":
        from tools.voice_fit.measure import measure_type
        for t in _types(args.type):
            print(measure_type(Path(args.samples), t, Path(args.out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
