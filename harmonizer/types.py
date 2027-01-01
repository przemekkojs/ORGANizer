"""Values passed between the parts of the harmonizer. Notes are MIDI numbers."""
from dataclasses import dataclass

MODES = ("major", "minor")


@dataclass(frozen=True)
class Key:
    tonic: int      # 0..11, C = 0
    mode: str

    def __post_init__(self):
        if self.tonic not in range(12) or self.mode not in MODES:
            raise ValueError(f"unknown key: {self.tonic} {self.mode}")

    def degree(self, note: int) -> int:
        """Semitones above the tonic, 0..11."""
        return (note - self.tonic) % 12


@dataclass(frozen=True)
class Chord:
    function: str | None        # None: the melody alone
    bass: int | None
    inner: tuple[int, ...]      # ascending
    melody: int

    @property
    def voices(self) -> tuple[int, ...]:
        """All pitches, bass first and melody last."""
        low = () if self.bass is None else (self.bass,)
        return low + self.inner + (self.melody,)


@dataclass(frozen=True)
class Context:
    """What a rule may look at besides the candidate chord."""
    key: Key
    melody: int
    history: tuple[Chord, ...]
    end_of_phrase: bool

    @property
    def previous(self) -> Chord | None:
        return self.history[-1] if self.history else None

    @property
    def previous_melody(self) -> int | None:
        return self.history[-1].melody if self.history else None
