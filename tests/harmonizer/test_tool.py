import pytest

from midi.recorder import load
from tools.dev.harmonize import main, parse_note


@pytest.mark.parametrize("text,note", [("C4", 60), ("E5", 76), ("F#4", 66), ("Bb3", 58)])
def test_note_names(text, note):
    assert parse_note(text) == note


def test_prints_a_line_per_note_and_writes_midi(tmp_path, capsys):
    target = tmp_path / "out.mid"
    main(["--key", "C", "--mode", "major", "--notes", "E5 D5 . C5", "--midi", str(target)])
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 3
    assert lines[0].startswith("T") and lines[2].startswith("T")
    assert lines[0].endswith("E5")
    assert any(message[1] == 76 for _, message in load(target))
