"""Which chord functions fit each note of a key. The data is in tables/*.json."""
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

_TABLES = Path(__file__).parent / "tables"


@dataclass(frozen=True)
class FunctionDef:
    name: str
    tones: tuple[int, ...]          # degrees: root, third, fifth, [seventh]
    resolves_to: tuple[str, ...]

    @property
    def root(self) -> int:
        return self.tones[0]

    @property
    def third(self) -> int:
        return self.tones[1]

    @property
    def seventh(self) -> int | None:
        return self.tones[3] if len(self.tones) > 3 else None


class Table:
    def __init__(self, functions: dict, notes: dict):
        self._functions = functions
        self._notes = notes

    @classmethod
    @lru_cache(maxsize=None)
    def load(cls, mode: str) -> "Table":
        data = json.loads((_TABLES / f"{mode}.json").read_text(encoding="utf-8"))
        functions = {
            name: FunctionDef(name, tuple(item["tones"]), tuple(item.get("resolves_to", ())))
            for name, item in data["functions"].items()
        }
        notes = {int(degree): tuple(functions[name] for name in names)
                 for degree, names in data["notes"].items()}
        return cls(functions, notes)

    def functions_for(self, degree: int) -> tuple[FunctionDef, ...]:
        return self._notes.get(degree, ())

    def get(self, name: str) -> FunctionDef:
        return self._functions[name]
