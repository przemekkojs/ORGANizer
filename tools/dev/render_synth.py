"""Offline WAV renderer for voicing by ear.

Drives the real ``SoundEngineCore`` + ``NativeMixer`` + ``organ_engine.Engine``
(one thread, fixed seed), so a file sounds like the live engine. Levels are not
normalised: files are comparable. Example::

    python -m tools.dev.render_synth --type principal --notes 36,60,84
    python -m tools.dev.render_synth --type reed --vary brightness=0.2,0.8 --sequence chord
"""
from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
import wave
from datetime import datetime
from fractions import Fraction
from pathlib import Path

import numpy as np

from sound.core import SoundEngineCore, parse_footage
from sound.native import BUILD_COMMAND, NativeEngineUnavailable, load_native
from sound.native_mixer import NativeMixer
from sound.protocol import (
    DrawnState, FullSync, KeyboardModulation, KeyboardsChanged, ModulationChanged,
    NoteEvent, SettingsChanged, TuningChanged, VoiceAdded,
)
from sound.synth.params import PARAM_SPECS, clean_params, resolved
from sound.voice import Voice

TYPES = ("principal", "flute", "string", "reed", "mixture")
SEQUENCES = ("single", "chord", "scale", "repeat")
BLOCK = 512
PRE_ROLL_S = 0.5  # silent lead-in so the bus glides (swell, tremolo) settle before the first key
KEYBOARD = "K"
CHANNEL = 1
VOICE_ID = 1
VOICING_FILE = Path(__file__).resolve().parents[2] / "sound" / "synth" / "voicing.py"


class _Usage(Exception):
    """Bad arguments (exit code 2)."""


class LegacyVoice(Voice):
    """Plan 1's single-table pipes, for A/B listening."""

    def pipe(self, note: int):
        from sound.pipes import PIPE_CLASSES, FluePrincipalPipe
        pipe = self._cache.get(note)
        if pipe is None:
            cls = PIPE_CLASSES.get(self.voice_type, FluePrincipalPipe)
            pipe = self._cache[note] = cls(note, self.footage, self.sample_rate, None,
                                           self.tuning, voice_id=self.voice_id)
        return pipe


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # noqa: D401 - argparse hook
        raise _Usage(message)


def _parser() -> argparse.ArgumentParser:
    p = _Parser(prog="render_synth", description=__doc__.split("\n\n")[0])
    p.add_argument("--type", required=True, choices=TYPES)
    p.add_argument("--footage", default=None, help="default 8 (mixtures 2)")
    p.add_argument("--name", default=None)
    p.add_argument("--param", action="append", default=[], metavar="NAME=VALUE")
    p.add_argument("--vary", metavar="NAME=V1,V2,...")
    p.add_argument("--notes", default="36,48,60,72,84")
    p.add_argument("--sequence", choices=SEQUENCES, default="single")
    p.add_argument("--hold", type=float, default=2.0)
    p.add_argument("--tail", type=float, default=1.5)
    p.add_argument("--rate", type=int, default=48000)
    p.add_argument("--a4", type=float, default=440.0)
    p.add_argument("--temperament", default="equal")
    p.add_argument("--swell", type=int, default=None, help="0..127 (default open)")
    p.add_argument("--tremolo", action="store_true")
    p.add_argument("--legacy", action="store_true", help="old single-table pipes")
    p.add_argument("--out", default=None)
    p.add_argument("--play", action="store_true")
    return p


def _parse_pair(text: str) -> tuple[str, float]:
    name, sep, value = text.partition("=")
    if not sep or name not in PARAM_SPECS:
        raise _Usage(f"unknown parameter in {text!r}; known: {', '.join(PARAM_SPECS)}")
    try:
        return name, float(value)
    except ValueError:
        raise _Usage(f"not a number in {text!r}") from None


def _events(sequence: str, notes: list[int], hold: float, rate: int):
    """``(frame, NoteEvent)`` pairs and the length (frames) before the tail."""
    def on(note, t):
        return (round(t * rate), NoteEvent(CHANNEL, note, True))

    def off(note, t):
        return (round(t * rate), NoteEvent(CHANNEL, note, False))

    events = []
    if sequence == "chord":
        events = [on(n, 0.0) for n in notes] + [off(n, hold) for n in notes]
        return events, hold
    if sequence == "scale":
        low, high = notes[0], notes[-1]
        run = list(range(low, high + 1)) if high >= low else notes
        for i, n in enumerate(run):
            events += [on(n, i * 0.25), off(n, i * 0.25 + 0.25)]
        return events, len(run) * 0.25
    if sequence == "repeat":
        for i in range(6):
            events += [on(notes[0], i * 0.4), off(notes[0], i * 0.4 + 0.3)]
        return events, 6 * 0.4
    return [on(notes[0], 0.0), off(notes[0], hold)], hold


def render(native, args, params: dict[str, float], footage: str | None, events,
           length_s: float) -> np.ndarray:
    rate = args.rate
    engine = native.Engine(rate, 2048, threads=1, seed=1)
    try:
        core = SoundEngineCore(lambda r, p: NativeMixer(engine, r, p),
                               voice_factory=LegacyVoice if args.legacy else Voice)
        core.handle(SettingsChanged(rate, 2048, 1.0))
        voice = VoiceAdded(VOICE_ID, args.name or args.type, args.type, footage,
                           synth=tuple(sorted(params.items())))
        core.handle(FullSync(
            voices=(voice,),
            keyboards=KeyboardsChanged(((KEYBOARD, CHANNEL, (VOICE_ID,)),)),
            drawn=DrawnState(frozenset({VOICE_ID})),
            tuning=TuningChanged(args.a4, args.temperament),
            modulation=ModulationChanged(
                (KeyboardModulation(KEYBOARD, args.swell, args.tremolo),)),
        ))
        total = round((length_s + args.tail) * rate)
        lead = -(-round(PRE_ROLL_S * rate) // BLOCK) * BLOCK
        out = np.zeros((lead + -(-total // BLOCK) * BLOCK, 2), dtype=np.float32)
        pending = sorted(((frame + lead, event) for frame, event in events),
                         key=lambda e: e[0])
        index = 0
        for start in range(0, len(out), BLOCK):
            while index < len(pending) and pending[index][0] <= start:
                core.handle(pending[index][1])
                index += 1
            engine.render(out[start:start + BLOCK])
            engine.flush()
        return out[lead:lead + total]
    finally:
        engine.close()


def write_wav(path: Path, audio: np.ndarray, rate: int) -> float:
    """24-bit stereo PCM; returns the peak."""
    peak = float(np.abs(audio).max()) if audio.size else 0.0
    ints = np.round(np.clip(audio, -1.0, 1.0) * 8388607.0).astype("<i4")
    raw = ints.reshape(-1).view(np.uint8).reshape(-1, 4)[:, :3].tobytes()
    with wave.open(str(path), "wb") as f:
        f.setnchannels(2)
        f.setsampwidth(3)
        f.setframerate(rate)
        f.writeframes(raw)
    return peak


def _commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True,
                              text=True, cwd=Path(__file__).parent, timeout=10).stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _fmt(value: float) -> str:
    return f"{value:g}"


def main(argv: list[str] | None = None) -> int:
    try:
        return _main(argv)
    except _Usage as exc:
        print(f"render_synth: {exc}", file=sys.stderr)
        return 2


def _main(argv) -> int:
    parser = _parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # --help
        return int(exc.code or 0)
    base = dict(_parse_pair(item) for item in args.param)
    try:
        notes = [int(n) for n in args.notes.split(",") if n.strip()]
    except ValueError:
        raise _Usage(f"bad --notes {args.notes!r}") from None
    if not notes or any(not 0 <= n <= 127 for n in notes):
        raise _Usage("--notes must be MIDI numbers 0..127")
    if args.swell is not None and not 0 <= args.swell <= 127:
        raise _Usage("--swell must be 0..127")
    footage = args.footage or ("2" if args.type == "mixture" else "8")
    if parse_footage(footage) is None and footage not in ("", None):
        raise _Usage(f"bad --footage {footage!r}")
    variants: list[tuple[str, dict[str, float]]] = [("", base)]
    if args.vary:
        name, sep, values = args.vary.partition("=")
        if not sep or name not in PARAM_SPECS:
            raise _Usage(f"bad --vary {args.vary!r}")
        try:
            numbers = [float(v) for v in values.split(",")]
        except ValueError:
            raise _Usage(f"bad --vary values in {args.vary!r}") from None
        variants = [(f"-{name}={_fmt(v)}", {**base, name: v}) for v in numbers]
    try:
        native = load_native()
    except NativeEngineUnavailable as exc:
        print(f"render_synth: {exc} (build: {BUILD_COMMAND})", file=sys.stderr)
        return 3

    out_dir = Path(args.out) if args.out else Path("renders") / datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)
    jobs = ([(f"{n}", [n]) for n in notes] if args.sequence == "single"
            else [(f"{notes[0]}-{notes[-1]}" if len(notes) > 1 else f"{notes[0]}", notes)])
    voicing_hash = hashlib.sha256(VOICING_FILE.read_bytes()).hexdigest()
    index = [f"commit {_commit()}", f"voicing.py sha256 {voicing_hash}",
             f"type {args.type} footage {footage} rate {args.rate} a4 {args.a4} "
             f"temperament {args.temperament} swell {args.swell} tremolo {args.tremolo} "
             f"legacy {args.legacy}", ""]
    written: list[Path] = []
    for suffix, variant in variants:
        params = clean_params(variant)
        for label, job_notes in jobs:
            events, length = _events(args.sequence, job_notes, args.hold, args.rate)
            audio = render(native, args, params, footage, events, length)
            name = f"{args.type}-{footage.replace(' ', '_').replace('/', '-')}-{args.sequence}-{label}{suffix}.wav"
            peak = write_wav(out_dir / name, audio, args.rate)
            if peak > 0.99:
                print(f"warning: {name} peaks at {peak:.3f}", file=sys.stderr)
            shown = ", ".join(f"{k}={_fmt(v)}" for k, v in resolved(params).items())
            index.append(f"{name}  peak {peak:.3f}  {shown}")
            written.append(out_dir / name)
            print(name)
    (out_dir / "index.txt").write_text("\n".join(index) + "\n", encoding="utf-8")
    if args.play:
        import sounddevice as sd
        for path in written:
            with wave.open(str(path), "rb") as f:
                raw = np.frombuffer(f.readframes(f.getnframes()), dtype=np.uint8).reshape(-1, 3)
            ints = (raw[:, 0].astype(np.int32) | raw[:, 1].astype(np.int32) << 8
                    | raw[:, 2].astype(np.int32) << 16)
            ints = (ints ^ 0x800000) - 0x800000
            sd.play((ints / 8388607.0).reshape(-1, 2).astype(np.float32), args.rate, blocking=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
