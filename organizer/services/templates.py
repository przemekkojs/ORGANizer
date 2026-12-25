"""Ready synth instruments shipped as data (``assets/instruments``), Qt-free."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

import edition
from organizer.models.engine_options import default_new_mode
from organizer.models import KeyboardInput
from organizer.services.instrument_builder import (
    InstrumentPlan,
    PlannedKeyboard,
    PlannedVoice,
)

_DIRECTORY = Path(__file__).resolve().parent.parent / "assets" / "instruments"
_FILES = ("small", "medium", "large")  # the order they are offered in


@dataclass(frozen=True)
class Template:
    name: str
    keyboards: tuple[PlannedKeyboard, ...]

    @property
    def summary(self) -> str:
        manuals = sum(k.keyboard_type == "Manual" for k in self.keyboards)
        voices = sum(len(k.voices) for k in self.keyboards)
        return f"{self.name}: {manuals} manuals and pedal, {voices} stops"

    def plan(
        self, keyboard_inputs: Mapping[str, KeyboardInput] | None = None
    ) -> InstrumentPlan:
        """The instrument, each keyboard named in ``keyboard_inputs`` played
        from that input."""
        inputs = keyboard_inputs or {}
        keyboards = tuple(
            replace(keyboard, keyboard_input=inputs.get(keyboard.name))
            for keyboard in self.keyboards)
        return InstrumentPlan(keyboards, 440.0, "equal", (), engine_mode=default_new_mode())


def _template(data: dict) -> Template:
    keyboards = []
    for index, keyboard in enumerate(data["keyboards"]):
        voices = tuple(
            PlannedVoice(name, voice_type, footage, voice_type == "reed")
            for name, voice_type, footage in keyboard["voices"])
        keyboards.append(PlannedKeyboard(
            index, keyboard["name"], keyboard["type"], voices,
            keyboard.get("swell"), keyboard.get("tremolo_rate_hz")))
    return Template(data["name"], tuple(keyboards))


def load_templates() -> list[Template]:
    """The instruments this edition can hold."""
    every = [
        _template(json.loads(
            (_DIRECTORY / f"{stem}.json").read_text(encoding="utf-8")))
        for stem in _FILES
    ]
    return [template for template in every
            if sum(len(keyboard.voices) for keyboard in template.keyboards)
            <= edition.MAX_VOICES]


def free_name(name: str, existing: Iterable[str]) -> str:
    """``name``, or ``name 2``, ``name 3``... when profiles already use it."""
    taken = {item.casefold() for item in existing}
    candidate, number = name, 1
    while candidate.casefold() in taken:
        number += 1
        candidate = f"{name} {number}"
    return candidate
