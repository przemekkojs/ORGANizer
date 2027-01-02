"""Where the sections of the facade drawing stand (Qt-free).

The picture has the Floating Division on top, three rows of three cells
(left-right by height) and the balustrade with the Positiv at the bottom."""
from __future__ import annotations

from dataclasses import dataclass

from sound.spatial import HEIGHTS, LEFT_RIGHT

FLOATING = "floating"
PIPES = 13
_SCALE = {"near": 1.0, "middle": 0.85, "far": 0.7, "positiv": 1.0}
_DRAW_ORDER = ("far", "middle", "near", "positiv")  # later ones cover earlier
_FLOATING_END = 0.16  # shares of the height
_BALUSTRADE_START = 0.78
_OVERLAP = 0.5  # share of a section left free by the next one in its cell
_FILL = 0.9


@dataclass(frozen=True)
class FacadeItem:
    keyboard_id: str
    lr: str
    height: str
    depth: str


@dataclass(frozen=True)
class Section:
    keyboard_id: str  # or FLOATING
    depth: str
    x: float
    y: float
    w: float
    h: float

    def contains(self, x: float, y: float) -> bool:
        return self.x <= x < self.x + self.w and self.y <= y < self.y + self.h


def balustrade_top(height: float) -> float:
    return height * _BALUSTRADE_START


def _place(group: list[FacadeItem], left: float, top: float,
           width: float, height: float) -> list[Section]:
    """One cell: sections side by side, each overlapping the one before it but
    leaving its left part free."""
    group = sorted(group, key=lambda item: _DRAW_ORDER.index(item.depth))
    base = width * _FILL / (1 + _OVERLAP * (len(group) - 1))
    result = []
    for index, item in enumerate(group):
        scale = _SCALE[item.depth]
        w, h = base * scale, height * _FILL * scale
        if len(group) == 1:
            x = left + (width - w) / 2
        else:
            x = left + width * (1 - _FILL) / 2 + index * _OVERLAP * base
        # Sections stand on the floor of their cell.
        y = top + height * (1 + _FILL) / 2 - h
        result.append(Section(item.keyboard_id, item.depth, x, y, w, h))
    return result


def layout_sections(items, width: float, height: float,
                    floating: bool = False) -> list[Section]:
    """The sections in drawing order (the last one is on top)."""
    sections: list[Section] = []
    if floating:
        h = height * _FLOATING_END
        sections.append(Section(FLOATING, "far", width * 0.3, h * 0.1,
                                width * 0.4, h * 0.85))
    row_top = height * _FLOATING_END
    row_height = (balustrade_top(height) - row_top) / len(HEIGHTS)
    cell_width = width / len(LEFT_RIGHT)
    for row, level in enumerate(reversed(HEIGHTS)):  # top row first
        for column, side in enumerate(LEFT_RIGHT):
            group = [i for i in items if i.depth != "positiv"
                     and i.lr == side and i.height == level]
            if group:
                sections += _place(group, column * cell_width,
                                   row_top + row * row_height,
                                   cell_width, row_height)
    positiv = [i for i in items if i.depth == "positiv"]
    if positiv:
        sections += _place(positiv, cell_width, balustrade_top(height),
                           cell_width, height - balustrade_top(height))
    return sections


def section_at(sections: list[Section], x: float, y: float) -> Section | None:
    return next((s for s in reversed(sections) if s.contains(x, y)), None)


def drop_position(x: float, y: float, width: float, height: float,
                  depth: str) -> dict[str, str]:
    """The axes a keyboard of ``depth`` gets when dropped at ``x, y``."""
    if y >= balustrade_top(height):
        return {"depth": "positiv"}
    column = min(2, max(0, int(x / max(width, 1) * 3)))
    row_top = height * _FLOATING_END
    row_height = (balustrade_top(height) - row_top) / len(HEIGHTS)
    row = min(2, max(0, int((y - row_top) // max(row_height, 1e-9))))
    result = {"lr": LEFT_RIGHT[column], "height": tuple(reversed(HEIGHTS))[row]}
    if depth == "positiv":
        result["depth"] = "middle"
    return result


def lit_pipes(notes, low: int, high: int, drawn: int,
              count: int = PIPES) -> set[int]:
    """The pipes that flash, bass on the left: one cluster per held note, wider
    with more drawn voices, none without."""
    if drawn <= 0:
        return set()
    size = min(5, 1 + (drawn - 1) // 2)
    span = max(1, high - low)
    result: set[int] = set()
    for note in notes:
        position = min(1.0, max(0.0, (note - low) / span))
        first = round(position * (count - 1)) - (size - 1) // 2
        first = min(max(0, first), count - size)
        result.update(range(first, first + size))
    return result
