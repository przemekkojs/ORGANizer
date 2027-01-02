"""Names of the Floating Division's and the accessories' switches."""
from __future__ import annotations

import edition
from organizer.models import voice_label
from organizer.models.aux_registers import (
    ALL_KEYBOARDS, FLOATING_BASS, FLOATING_MELODY, accessory_key, couple_key, stop_key)
from sound.section import ACCESSORIES, STOPS, FixedVoice

FLOATING_TITLE = "Floating Division"


def shown() -> bool:
    """Only the built-in engine plays them: a controller-only edition has none."""
    return edition.sound()


def stop_label(stop: FixedVoice) -> str:
    return voice_label(stop)


def accessory_label(accessory: FixedVoice) -> str:
    # The catalogue names Orage's pipes; the switch is called after the effect.
    return "Orage" if accessory.key == "orage" else accessory.name


def keyboard_accessories(keyboard) -> list[tuple[str, str]]:
    """(switch key, label) of the accessories that fit this keyboard."""
    pedal = keyboard.keyboard_type == "Pedal"
    return [
        (accessory_key(item.key, keyboard.object_id), accessory_label(item))
        for item in ACCESSORIES if (item.pedal if pedal else item.manuals)
    ]


def available_text(organ_service, key: str, label: str) -> str:
    return label if organ_service.aux_available(key) else f"{label} (Unavailable)"


ALL_LABEL = "All keyboards"
EDGE_SWITCHES = ((FLOATING_BASS, "B"), (FLOATING_MELODY, "M"))


def stops() -> tuple[FixedVoice, ...]:
    return STOPS


def matrix_sections(keyboards) -> list[tuple[str, list[tuple[str, str]]]]:
    """The switch rows of the Generals and Crescendo matrices: (section title,
    [(switch key, row label)])."""
    if not shown() or not keyboards:
        return []
    accessories = [
        (key, f"{keyboard.name}: {label}")
        for keyboard in keyboards
        for key, label in keyboard_accessories(keyboard)
    ]
    floating = [(stop_key(stop.voice_id), stop_label(stop)) for stop in STOPS]
    floating += [
        (couple_key(keyboard.object_id), f"Couple to {keyboard.name}")
        for keyboard in keyboards
    ]
    floating.append((couple_key(ALL_KEYBOARDS), f"Couple to {ALL_LABEL}"))
    floating += list(EDGE_SWITCHES)
    return [("Accessoires", accessories), (FLOATING_TITLE, floating)]
