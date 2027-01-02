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
_FILES = (  # the order they are offered in
    "positiv", "chapel", "german-baroque-2p", "symphonic-2p",
    "german-baroque-3p", "symphonic-3p")


@dataclass(frozen=True)
class Template:
    name: str
    keyboards: tuple[PlannedKeyboard, ...]
    locked: bool = False
    temperament: str = "equal"
    reverb: tuple[str, int, int] | None = None
    floating_enabled: bool = True
    auto_width: bool = False

    @property
    def voice_count(self) -> int:
        return sum(len(keyboard.voices) for keyboard in self.keyboards)

    @property
    def unavailable_reason(self) -> str | None:
        """Why this edition cannot hold the instrument, else ``None``."""
        if self.voice_count <= edition.MAX_VOICES:
            return None
        return (f"needs {self.voice_count} stops; "
                f"this edition holds {edition.MAX_VOICES}")

    @property
    def label(self) -> str:
        """The text to offer it with."""
        reason = self.unavailable_reason
        return self.summary if reason is None else f"{self.summary} ({reason})"

    @property
    def summary(self) -> str:
        manuals = sum(k.keyboard_type == "Manual" for k in self.keyboards)
        keyboards = f"{manuals} manual" if manuals == 1 else f"{manuals} manuals"
        if manuals < len(self.keyboards):
            keyboards += " and pedal"
        return f"{self.name}: {keyboards}, {self.voice_count} stops"

    def plan(
        self, keyboard_inputs: Mapping[str, KeyboardInput] | None = None
    ) -> InstrumentPlan:
        """The instrument, each keyboard named in ``keyboard_inputs`` played
        from that input."""
        inputs = keyboard_inputs or {}
        keyboards = tuple(
            replace(keyboard, keyboard_input=inputs.get(keyboard.name))
            for keyboard in self.keyboards)
        return InstrumentPlan(
            keyboards, 440.0, self.temperament, (),
            engine_mode=default_new_mode(), locked=self.locked,
            reverb=self.reverb, floating_enabled=self.floating_enabled,
            auto_width=self.auto_width)


def _voice(row: list) -> PlannedVoice:
    """``[name, type, footage]``, then ``"bass"``/``"discant"`` if split."""
    name, voice_type, footage, *key_range = row
    return PlannedVoice(name, voice_type, footage, voice_type == "reed",
                        key_range=key_range[0] if key_range else "all")


def _template(data: dict) -> Template:
    keyboards = tuple(
        PlannedKeyboard(
            index, keyboard["name"], keyboard["type"],
            tuple(_voice(row) for row in keyboard["voices"]),
            keyboard.get("swell"), keyboard.get("tremolo_rate_hz"),
            manual_rank=keyboard.get("manual_rank"),
            position=tuple(keyboard.get("position", {}).items()),
            key_low=keyboard.get("key_low"),
            key_high=keyboard.get("key_high"),
            short_octave=keyboard.get("short_octave") is True,
            no_cis=keyboard.get("no_cis") is True,
            split_key=keyboard.get("split_key"),
            swell_depth_db=keyboard.get("swell_depth_db"))
        for index, keyboard in enumerate(data["keyboards"]))
    reverb = data.get("reverb")
    return Template(
        data["name"], keyboards, data.get("locked") is True,
        data.get("temperament", "equal"),
        None if reverb is None else (reverb["id"], reverb["dry"], reverb["room"]),
        data.get("floating_enabled") is not False,
        data.get("auto_width") is True)


def load_templates(include_unavailable: bool = False) -> list[Template]:
    """The instruments this edition can hold, or all of them for a list that
    shows the others as unavailable."""
    every = [
        _template(json.loads(
            (_DIRECTORY / f"{stem}.json").read_text(encoding="utf-8")))
        for stem in _FILES
    ]
    return [template for template in every
            if include_unavailable or template.unavailable_reason is None]


def free_name(name: str, existing: Iterable[str]) -> str:
    """``name``, or ``name 2``, ``name 3``... when profiles already use it."""
    taken = {item.casefold() for item in existing}
    candidate, number = name, 1
    while candidate.casefold() in taken:
        number += 1
        candidate = f"{name} {number}"
    return candidate
