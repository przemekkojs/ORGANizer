"""Preview editing rules, limits and totals text (Qt-free)."""
from __future__ import annotations

from dataclasses import dataclass

import edition
from organizer.models.voice_types import normalize_footage
from voicelib.compass.targets import missing_top_keys
from voicelib.importer import ImportChoices, VoiceOverride
from voicelib.worker_protocol import PreviewSummary, VoiceRow

MAX_KEYBOARDS = 6
_GIB = 2 ** 30
_DISK_MARGIN = 64 * 2 ** 20


@dataclass
class RowEdit:
    selected: bool
    name: str
    voice_type: str
    footage: str | None
    anches: bool
    extend: bool


def missing_keys(row: VoiceRow) -> tuple[int, ...]:
    """Keys the compass extension would add to this voice."""
    return missing_top_keys(row.keys, row.compass) if row.keys else ()


def initial_edits(summary: PreviewSummary) -> dict[int, RowEdit]:
    return {row.stop_id: RowEdit(row.selected, row.name, row.voice_type, row.footage,
                                 row.anches, not row.partial_compass and bool(missing_keys(row)))
            for row in summary.voices}


def extend_stops(summary: PreviewSummary, edits: dict[int, RowEdit]) -> frozenset[int]:
    """Selected voices whose extension is on (and that have something to add)."""
    return frozenset(row.stop_id for row in _selected_rows(summary, edits)
                     if edits[row.stop_id].extend and missing_keys(row))


def validate_footage(text: str) -> str | None:
    """None for an empty text; ValueError for text that is not a footage."""
    return normalize_footage(text)


def _selected_rows(summary: PreviewSummary, edits: dict[int, RowEdit]) -> list[VoiceRow]:
    return [row for row in summary.voices
            if (edit := edits.get(row.stop_id)) is not None and edit.selected]


def create_blockers(summary: PreviewSummary, edits: dict[int, RowEdit]) -> list[str]:
    rows = _selected_rows(summary, edits)
    blockers = []
    if len(rows) > edition.MAX_VOICES:
        blockers.append(f"{len(rows)} voices are selected; "
                        f"a profile holds at most {edition.MAX_VOICES}.")
    keyboards = {row.keyboard_id for row in rows if row.keyboard_id is not None}
    if len(keyboards) > MAX_KEYBOARDS:
        blockers.append(f"The selected voices sit on {len(keyboards)} keyboards; "
                        f"a profile holds at most {MAX_KEYBOARDS}.")
    return blockers


def library_only_rows(summary: PreviewSummary,
                      edits: dict[int, RowEdit]) -> list[VoiceRow]:
    return [row for row in _selected_rows(summary, edits) if row.keyboard_id is None]


def choices(summary: PreviewSummary, edits: dict[int, RowEdit], *, mode: str,
            replace_folder: str | None,
            multiple_releases: bool = True,
            tremmed: bool = True) -> tuple[ImportChoices, frozenset[int]]:
    selected = frozenset(row.stop_id for row in _selected_rows(summary, edits))
    overrides = {}
    for row in summary.voices:
        edit = edits.get(row.stop_id)
        if edit is None or row.stop_id not in selected:
            continue
        name = edit.name.strip()
        override = VoiceOverride(
            name=name if name and name != row.name else None,
            voice_type=edit.voice_type if edit.voice_type != row.voice_type else None,
            footage=(("" if edit.footage is None else edit.footage)
                     if edit.footage != row.footage else None),
            anches=edit.anches if edit.anches != row.anches else None)
        if override != VoiceOverride():
            overrides[row.stop_id] = override
    extend = extend_stops(summary, edits)
    return ImportChoices(selected, overrides, mode, replace_folder,
                         multiple_releases=multiple_releases, tremmed=tremmed), extend


def totals_text(disk: int, ram_16: int, ram_24: int, bits: int, ram_total: int,
                limit_percent: int, disk_free: int, extension_ram: int = 0) -> tuple[str, str]:
    ram = (ram_24 if bits == 24 else ram_16) + extension_ram
    limit = ram_total * limit_percent / 100
    text = (f"Disk: {disk / _GIB:.1f} GB (free {disk_free / _GIB:.1f} GB). "
            f"RAM at {bits} bit: {ram / _GIB:.1f} GB of {limit / _GIB:.1f} GB allowed.")
    if extension_ram:
        text += f" (+{extension_ram / _GIB:.2f} GB for extended compasses)"
    if disk * 1.05 + _DISK_MARGIN > disk_free:
        return text, "error"
    if ram > limit:
        return text, "warning"
    return text, ""
