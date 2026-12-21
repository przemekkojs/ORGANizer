"""Fit report, a ``git apply``-able patch for voicing.py and A/B renders."""
from __future__ import annotations

import ast
import csv
import dataclasses
import difflib
import json
from pathlib import Path

import numpy as np

from sound.synth.voicing import LEVEL_KNOTS, VOICINGS, SpectrumParams, TypeVoicing, level_curve_gain
from tools.dev import render_synth
from tools.voice_fit.fit import FitResult, PerceptualSummary
from tools.voice_fit.render import a4_for, installed
from tools.voice_fit.samples import discover, load_sample

VOICING_REPO_PATH = "sound/synth/voicing.py"
ATTACK_FIELDS = ("tau_ms", "overshoot", "overshoot_ms", "chiff_gain", "chiff_ms")
# positional index of each field in a TypeVoicing(...) entry of VOICINGS
_POSITION = {"level": 1, "params": 2, "tau_ms": 3, "overshoot": 4, "overshoot_ms": 5, "chiff_gain": 7, "chiff_ms": 10}
NOISE_FIELDS = ("noise_gain", "noise_harmonic", "noise_q", "detune_cents", "drift_rate_hz", "drift_cents", "drift_amp")
_POSITION.update({"noise_gain": 11, "noise_harmonic": 12, "noise_q": 13, "detune_cents": 15, "drift_rate_hz": 16,
                  "drift_cents": 17, "drift_amp": 18})


def _num(v: float) -> str:
    return f"{v:.4g}"


def _tuple(values) -> str:
    inner = ", ".join(_num(v) for v in values)
    return f"({inner},)" if len(values) == 1 else f"({inner})"


def _params_source(p: SpectrumParams) -> str:
    default = SpectrumParams()
    parts = []
    for f in dataclasses.fields(p):
        v = getattr(p, f.name)
        if v == getattr(default, f.name) and f.name != "slope":
            continue
        parts.append(f"{f.name}={_tuple(v) if isinstance(v, tuple) else _num(v)}")
    return f"SpectrumParams({', '.join(parts)})"


def _field_source(name: str, v: TypeVoicing) -> str:
    value = getattr(v, name) if name != "params" else v.params
    if name == "params":
        return _params_source(value)
    if name == "level":
        return f"{value:.4g}"
    return _tuple(value) if isinstance(value, tuple) else _num(value)


def patched_source(src: str, voice_type: str, best: TypeVoicing, attack: TypeVoicing | None = None,
                   level: float | None = None, noise: bool = False) -> str:
    """``src`` (voicing.py) with the fitted constants of ``voice_type`` written into its VOICINGS entry.

    ``noise`` also writes the noise, detune and drift fields and the ``jitter_db`` keyword of ``best``.
    """
    tree = ast.parse(src)
    call = None
    for node in ast.walk(tree):
        if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", None) == "VOICINGS":
            for key, value in zip(node.value.keys, node.value.values):
                if isinstance(key, ast.Constant) and key.value == voice_type:
                    call = value
    if call is None:
        raise ValueError(f"no VOICINGS entry for {voice_type!r}")
    lines = src.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    # ast columns are UTF-8 byte offsets; voicing.py is ASCII in these entries but convert anyway
    data = src.encode("utf-8")

    def pos(line: int, col: int) -> int:
        return len(src[: offsets[line - 1]].encode("utf-8")) + col

    edits = [("params", best)] + [(n, attack) for n in ATTACK_FIELDS if attack is not None]
    if level is not None:
        edits.append(("level", dataclasses.replace(best, level=level)))
    if noise:
        edits += [(n, best) for n in NOISE_FIELDS]
    spans = []
    for name, source in edits:
        node = call.args[_POSITION[name]]
        spans.append((pos(node.lineno, node.col_offset), pos(node.end_lineno, node.end_col_offset),
                      _field_source(name, source)))
    if noise:
        text = f"{best.jitter_db:.4g}"
        keyword = next((k for k in call.keywords if k.arg == "jitter_db"), None)
        if keyword is not None:
            spans.append((pos(keyword.value.lineno, keyword.value.col_offset),
                          pos(keyword.value.end_lineno, keyword.value.end_col_offset), text))
        else:
            end = pos(call.end_lineno, call.end_col_offset) - 1  # before the closing parenthesis
            spans.append((end, end, f", jitter_db={text}"))
    for start, end, text in sorted(spans, reverse=True):
        data = data[:start] + text.encode("utf-8") + data[end:]
    return data.decode("utf-8")


def suggested_level(result: FitResult) -> float:
    """Type ``level`` that makes the median note as loud as the recordings (they are normalised alike in Hauptwerk)."""
    return VOICINGS[result.voice_type].level * 10.0 ** (result.gain_db / 20.0)


def write_patch(result: FitResult, out: Path, attack: TypeVoicing | None = None,
                voicing_file: Path = render_synth.VOICING_FILE, apply_level: bool = False, noise: bool = False) -> Path:
    """``<out>/<type>.patch``: unified diff of voicing.py, applicable with ``git apply`` from the repo root.

    A perceptual result also writes the noise, drift, detune and jitter fields; one that keeps the current voicing
    gives an empty patch.
    """
    if result.perceptual is not None and not result.perceptual.wins:
        out = Path(out)
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"{result.voice_type}.patch"
        path.write_text("", encoding="utf-8")
        return path
    noise = noise or result.perceptual is not None
    with open(voicing_file, newline="", encoding="utf-8") as f:
        old = f.read()
    new = patched_source(old, result.voice_type, result.best, attack, suggested_level(result) if apply_level else None,
                         noise)
    diff = difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True),
                                f"a/{VOICING_REPO_PATH}", f"b/{VOICING_REPO_PATH}")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{result.voice_type}.patch"
    with open(path, "w", newline="", encoding="utf-8") as f:
        f.write("".join(diff))
    return path


def _constants(v: TypeVoicing, attack: TypeVoicing | None) -> dict[str, object]:
    out = {k: getattr(v.params, k) for k in ("slope", "tilt", "formant_hz", "formant_width_hz",
                                              "formant_gain", "low_weights", "tail_slope", "harmonic_db",
                                              "level_curve_db", "cutoff_curve_hz") if getattr(v.params, k)}
    if attack is not None:
        out.update({k: getattr(attack, k) for k in ATTACK_FIELDS})
    return out


def _perceptual_lines(p: PerceptualSummary) -> list[str]:
    lines = ["", "## Perceptual metrics", "",
             "Lower is better; 1.0 is the typical distance between neighbouring recordings. `primary` (MFCC + modulation) "
             "is optimised, `secondary` (multi-scale STFT + modulation) only checks.", "",
             "| set | metric | current | fitted |", "|---|---|---|---|"]
    for split in sorted(p.current):
        for metric in ("primary", "secondary"):
            lines.append(f"| {split} | {metric} | {p.current[split][metric]:.3f} | {p.fitted[split][metric]:.3f} |")
    lines += ["", f"- static-copy guard: a recording is {p.real_vs_real:.2f} from its own other half and "
                  f"{p.real_vs_static:.2f} from its static periodic copy (the first must be smaller)",
              f"- noise between harmonics above the recordings': {p.noise_excess_db:.1f} dB (the fit is penalised above 1 dB)"]
    if not p.wins:
        lines += ["", "Keeps the current voicing: it does not win on both hold-out metrics."]
    return lines


def write_report(result: FitResult, current: TypeVoicing, out: Path, attack: TypeVoicing | None = None) -> Path:
    """Markdown summary: SC per note, constants before/after, plateau, worst notes, energy above h32."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    mean = lambda d: float(np.mean(list(d.values()))) if d else float("nan")  # noqa: E731
    lines = [f"# Voice fit: {result.voice_type}", "",
             f"- trials: {result.trials}, gain: {result.gain_db:+.2f} dB",
             f"- mean SC train {mean(result.train_sc):.3f}, hold-out {mean(result.holdout_sc):.3f}"]
    if result.fixed_gain_sc:
        lines.append(f"- mean SC with ONE gain for the whole type (level differences between notes count as error): "
                     f"{float(np.mean(list(result.fixed_gain_sc.values()))):.3f}")
    if result.plateau:
        lines.append("- **PLATEAU**: the model cannot express this recording well (hold-out SC high or far above "
                     "training SC); do not trust the constants blindly.")
    if result.perceptual is not None:
        lines += _perceptual_lines(result.perceptual)
    if result.skipped:
        lines.append("- skipped: " + "; ".join(f"{m}: {why}" for m, why in sorted(result.skipped.items())))
    worst = sorted([(sc, m, "train") for m, sc in result.train_sc.items()]
                   + [(sc, m, "hold-out") for m, sc in result.holdout_sc.items()], reverse=True)[:5]
    lines += ["", f"- loudness: the fitted gain is {result.gain_db:+.2f} dB, so `level` {current.level:g} -> "
              f"{suggested_level(result):.3g} would match the recordings' median note "
              "(`report --apply-level` puts it in the patch; leave it if the types are balanced by ear)."]
    lines += ["", "## Worst notes", "", "| MIDI | set | SC |", "|---|---|---|"]
    lines += [f"| {m} | {kind} | {sc:.3f} |" for sc, m, kind in worst]
    lines += ["", "## Constants (current -> fitted)", "", "| name | current | fitted |", "|---|---|---|"]
    before, after = _constants(current, None), _constants(result.best, attack)
    def show(v):
        if isinstance(v, tuple):
            return "(" + ", ".join(f"{x:.3g}" for x in v) + ")"
        return f"{v:.4g}" if isinstance(v, float) else str(v)

    for name in sorted(set(before) | set(after)):
        lines.append(f"| {name} | {show(before[name]) if name in before else '-'} | "
                     f"{show(after[name]) if name in after else '-'} |")
    lines += ["", "## SC per note", "", "| MIDI | set | SC |", "|---|---|---|"]
    rows = [(m, "train", sc) for m, sc in result.train_sc.items()] + [(m, "hold-out", sc) for m, sc in result.holdout_sc.items()]
    lines += [f"| {m} | {kind} | {sc:.3f} |" for m, kind, sc in sorted(rows)]
    if result.level_db:
        lines += ["", "## Level of each recording vs the type gain (dB)", "",
                  "The fit scores spectral shape with a gain per note; this is what the synth would still need as a "
                  "level-versus-pitch curve (the synth gives every note the same power).", "",
                  "| MIDI | dB |", "|---|---|"]
        if result.best.params.level_curve_db:
            def residual(notes):
                r = [result.level_db[m] - 20.0 * np.log10(level_curve_gain(result.best.params, m)) for m in notes if m in result.level_db]
                return float(np.sqrt(np.mean(np.square(r)))) if r else float("nan")
            lines.insert(len(lines) - 3, f"Fitted `level_curve_db` at MIDI {LEVEL_KNOTS[:len(result.best.params.level_curve_db)]}: "
                         f"{result.best.params.level_curve_db}; RMS residual train {residual(result.train_sc):.1f} dB, "
                         f"hold-out {residual(result.holdout_sc):.1f} dB.")
        lines += [f"| {m} | {v:+.1f} |" for m, v in sorted(result.level_db.items())]
    csv_path = out / f"{result.voice_type}-harmonics.csv"
    if csv_path.exists():
        above = [float(r["above_h32_db"]) for r in csv.DictReader(open(csv_path, newline="")) if r["above_h32_db"]]
        if above:
            lines += ["", f"Energy above harmonic 32 (from the measure step): max {max(above):.1f} dB re harmonics 1-32."]
    path = out / f"{result.voice_type}-report.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def render_ab(result: FitResult, root: Path, out: Path, attack: TypeVoicing | None = None, limit: int = 10) -> Path:
    """Write ``A-current/`` and ``B-fitted/`` WAVs (live engine sound, A4 440) for up to ``limit`` sample notes."""
    from sound.native import load_native
    import argparse
    out = Path(out)
    paths = discover(Path(root), result.voice_type)
    if len(paths) > limit:
        paths = [paths[i] for i in np.linspace(0, len(paths) - 1, limit).round().astype(int)]
    fitted = dataclasses.replace(result.best, **{k: getattr(attack, k) for k in ATTACK_FIELDS}) if attack else result.best
    footage = "2" if result.voice_type == "mixture" else "8"
    for label, candidate in (("A-current", VOICINGS[result.voice_type]), ("B-fitted", fitted)):
        folder = out / label
        folder.mkdir(parents=True, exist_ok=True)
        for path in paths:
            midi = int(path.name[:3])
            args = argparse.Namespace(rate=48000, a4=440.0, temperament="equal", tail=1.0, swell=None,
                                      tremolo=False, legacy=False, name=result.voice_type, type=result.voice_type)
            events = [(0, render_synth.NoteEvent(render_synth.CHANNEL, midi, True)),
                      (round(2.0 * 48000), render_synth.NoteEvent(render_synth.CHANNEL, midi, False))]
            with installed(candidate, result.voice_type, clean=False):
                audio = render_synth.render(load_native(), args, {}, footage, events, 2.0)
            render_synth.write_wav(folder / f"{result.voice_type}-{midi:03d}.wav", audio, 48000)
    return out


def save_result(result: FitResult, path: Path, attack: TypeVoicing | None = None) -> Path:
    data = {"voice_type": result.voice_type, "trials": result.trials, "gain_db": result.gain_db,
            "plateau": result.plateau, "train_sc": result.train_sc, "holdout_sc": result.holdout_sc,
            "skipped": result.skipped, "level_db": result.level_db, "fixed_gain_sc": result.fixed_gain_sc, "params": dataclasses.asdict(result.best.params),
            "attack": {k: getattr(attack, k) for k in ATTACK_FIELDS} if attack else None,
            "perceptual": dataclasses.asdict(result.perceptual) if result.perceptual else None,
            "noise": {k: getattr(result.best, k) for k in (*NOISE_FIELDS, "jitter_db")} if result.perceptual else None}
    Path(path).write_text(json.dumps(data, indent=1), encoding="utf-8")
    return Path(path)


def load_result(path: Path) -> tuple[FitResult, TypeVoicing | None]:
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    p = d["params"]
    p["low_weights"] = tuple(p["low_weights"])
    p["harmonic_db"] = tuple(p.get("harmonic_db", ()))
    p["level_curve_db"] = tuple(p.get("level_curve_db", ()))
    p["cutoff_curve_hz"] = tuple(p.get("cutoff_curve_hz", ()))
    best = dataclasses.replace(VOICINGS[d["voice_type"]], params=SpectrumParams(**p))
    if d.get("noise"):
        best = dataclasses.replace(best, **{k: tuple(v) if isinstance(v, list) else v for k, v in d["noise"].items()})
    attack = None
    if d["attack"]:
        attack = dataclasses.replace(best, **{k: tuple(v) if isinstance(v, list) else v for k, v in d["attack"].items()})
    result = FitResult({int(k): v for k, v in d["train_sc"].items()}, {int(k): v for k, v in d["holdout_sc"].items()},
                       best, d["gain_db"], d["plateau"], d["voice_type"], d["trials"],
                       {int(k): v for k, v in d["skipped"].items()},
                       {int(k): v for k, v in d.get("fixed_gain_sc", {}).items()},
                       {int(k): v for k, v in d.get("level_db", {}).items()},
                       PerceptualSummary(**d["perceptual"]) if d.get("perceptual") else None)
    return result, attack
