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
    f = sub.add_parser("fit", help="fit the steady-state spectrum (writes <out>/<type>-result.json)")
    f.add_argument("--type", required=True, choices=(*TYPES, "all"))
    f.add_argument("--samples", default="fit_samples")
    f.add_argument("--out", default="renders/fit")
    f.add_argument("--trials", type=int, default=300)
    f.add_argument("--jobs", type=int, default=4)
    f.add_argument("--seed", type=int, default=1)
    f.add_argument("--cutoff", action="store_true", help="with --metric sc: also fit a per-register low-pass curve")
    f.add_argument("--metric", choices=("perceptual", "sc"), default="perceptual",
                   help="perceptual (default): MFCC + modulation, also tunes noise, drift, detune, jitter; sc: spectral convergence")
    a = sub.add_parser("attack", help="fit the attack on top of a steady fit (updates the result file)")
    a.add_argument("--type", required=True, choices=(*TYPES, "all"))
    a.add_argument("--samples", default="fit_samples")
    a.add_argument("--out", default="renders/fit")
    a.add_argument("--trials", type=int, default=300)
    a.add_argument("--jobs", type=int, default=4)
    x = sub.add_parser("mixture", help="optional: fit MIX_TOP_HZ / RANK_FALL_DB (needs fit_samples/mixture/ladder.txt)")
    x.add_argument("--samples", default="fit_samples")
    x.add_argument("--out", default="renders/fit")
    x.add_argument("--trials", type=int, default=300)
    x.add_argument("--jobs", type=int, default=4)
    x.add_argument("--metric", choices=("perceptual", "sc"), default="perceptual")
    b = sub.add_parser("mixture-breaks", help="find a mixture's break notes and ranks per segment from its recordings")
    b.add_argument("--samples", default="fit_samples")
    b.add_argument("--out", default="renders/fit")
    b.add_argument("--min-len", type=int, default=6)
    b.add_argument("--ranks", type=int, default=None, help="ranks per segment (default: from ladder.txt)")
    q = sub.add_parser("irregularity", help="listening test: smooth fit vs measured vs shuffled per-pipe irregularity")
    q.add_argument("--type", required=True, choices=TYPES)
    q.add_argument("--samples", default="fit_samples")
    q.add_argument("--out", default="renders/fit/irregularity")
    q.add_argument("--count", type=int, default=10)
    r = sub.add_parser("report", help="report, patch and A/B renders of a finished fit")
    r.add_argument("--type", required=True, choices=(*TYPES, "all"))
    r.add_argument("--samples", default="fit_samples")
    r.add_argument("--out", default="renders/fit")
    r.add_argument("--apply-level", action="store_true", help="also set the type's level from the fitted gain")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "measure":
        from tools.voice_fit.measure import measure_type
        for t in _types(args.type):
            print(measure_type(Path(args.samples), t, Path(args.out)))
    elif args.command == "fit":
        from tools.voice_fit.fit import fit_perceptual, fit_type
        from tools.voice_fit.report import save_result
        for t in _types(args.type):
            if args.metric == "perceptual":
                result = fit_perceptual(Path(args.samples), t, args.trials, args.jobs, Path(args.out), args.seed)
            else:
                result = fit_type(Path(args.samples), t, args.trials, args.jobs, Path(args.out), args.seed, cutoff=args.cutoff)
            print(save_result(result, Path(args.out) / f"{t}-result.json"))
            print(f"{t}: {result.trials} trials, plateau={result.plateau}")
    elif args.command == "attack":
        from tools.voice_fit.fit import fit_attack
        from tools.voice_fit.report import load_result, save_result
        for t in _types(args.type):
            path = Path(args.out) / f"{t}-result.json"
            result, _ = load_result(path)
            attack = fit_attack(Path(args.samples), t, result.best, args.trials, args.jobs, Path(args.out))
            print(save_result(result, path, attack))
    elif args.command == "irregularity":
        from tools.voice_fit.irregularity import render_pack
        print(render_pack(Path(args.samples), args.type, Path(args.out), args.count))
    elif args.command == "mixture-breaks":
        from tools.voice_fit import breaks
        from tools.voice_fit.samples import discover, load_sample
        samples = [load_sample(p, "mixture") for p in discover(Path(args.samples), "mixture")]
        from tools.voice_fit.mixture_fit import read_layout
        layout = read_layout(Path(args.samples) / "mixture")
        count = args.ranks or (layout[1] if layout else None)
        segments = breaks.detect(samples, args.min_len, count=count)
        from sound.core import parse_footage
        footage = parse_footage(layout[0]) if layout else None  # no ladder.txt: the default 2'
        key = breaks.layout_key(footage, len(segments[0].ranks))
        print(f"layout key {key} (lowest-rank footage {layout[0] if layout else '2 (default)'}, {key[1]} ranks)")
        print("\n".join(breaks.compare_with_formula(segments, footage)))
        print(breaks.write_breaks(segments, Path(args.out)))
        print(breaks.write_breaks_patch(segments, Path(args.out), key))
    elif args.command == "mixture":
        from tools.voice_fit.mixture_fit import fit_mixture
        fit = fit_mixture(Path(args.samples), args.trials, args.jobs, Path(args.out), metric=args.metric)
        from tools.voice_fit.report import save_result
        print(save_result(fit.result, Path(args.out) / "mixture-result.json"))
        print(f"mixture: MIX_TOP_HZ={fit.mix_top_hz:.0f} RANK_FALL_DB={fit.rank_fall_db:.2f} plateau={fit.result.plateau}\n"
              "set those two in sound/synth/mixture.py by hand; `report --type mixture` covers the spectrum only. "
              "ladder.txt only gates the stage: rendering always uses mixture.LADDER.")
    elif args.command == "report":
        from tools.voice_fit.report import load_result, render_ab, write_patch, write_report
        from sound.synth.voicing import VOICINGS
        for t in _types(args.type):
            result, attack = load_result(Path(args.out) / f"{t}-result.json")
            out = Path(args.out)
            print(write_report(result, VOICINGS[t], out, attack))
            print(write_patch(result, out, attack, apply_level=args.apply_level))
            print(render_ab(result, Path(args.samples), out / f"{t}-ab", attack))
    return 0


if __name__ == "__main__":
    sys.exit(main())
