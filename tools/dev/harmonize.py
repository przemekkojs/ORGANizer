"""Harmonize a typed melody: print the chords and optionally write a MIDI file.

python -m tools.dev.harmonize --key C --mode major --notes "E5 D5 C5 . G4" --midi out.mid
A "." ends the phrase on the note after it.
"""
import argparse

from harmonizer.session import Harmonizer
from harmonizer.types import MODES, Key
from midi.recorder import Recorder

NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
_LETTERS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_SIGNS = {"": 0, "#": 1, "b": -1}
NOTE_SECONDS = 0.5


def pitch_class(text: str) -> int:
    try:
        return (_LETTERS[text[0].upper()] + _SIGNS[text[1:]]) % 12
    except (KeyError, IndexError):
        raise ValueError(f"unknown note name: {text!r}") from None


def parse_note(text: str) -> int:
    """"C4" is middle C (MIDI 60)."""
    name, octave = text[:-1], int(text[-1])
    return 12 * (octave + 1) + _LETTERS[name[0].upper()] + _SIGNS[name[1:]]


def note_name(note: int) -> str:
    return f"{NAMES[note % 12]}{note // 12 - 1}"


def write_midi(chords, path: str) -> None:
    now = [0.0]
    recorder = Recorder(clock=lambda: now[0])
    recorder.start()
    for chord in chords:
        for note in chord.voices:
            recorder.feed([0x90, note, 80])
        now[0] += NOTE_SECONDS
        for note in chord.voices:
            recorder.feed([0x80, note, 0])
    recorder.save(path)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--key", default="C")
    parser.add_argument("--mode", choices=MODES, default="major")
    parser.add_argument("--notes", required=True)
    parser.add_argument("--midi")
    args = parser.parse_args(argv)
    session = Harmonizer(Key(pitch_class(args.key), args.mode))
    chords = []
    for token in args.notes.split():
        if token == ".":
            session.end_phrase()
            continue
        chord = session.press(parse_note(token))
        chords.append(chord)
        voices = " ".join(note_name(n) for n in chord.voices)
        print(f"{chord.function or '-':6} {voices}")
    if args.midi:
        write_midi(chords, args.midi)


if __name__ == "__main__":
    main()
