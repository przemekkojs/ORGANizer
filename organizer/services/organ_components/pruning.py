"""Drop the voices and couplers that no longer exist from stored combination
slots and Crescendo stages (the raw records of every set and configuration)."""

from __future__ import annotations

from typing import Any

from organizer.models.serialization import _read_coupler_key


def _voices(records: list, voice_ids: set[int]) -> list:
    return [item for item in records if item["voice_id"] in voice_ids]


def _couplers(records: list, coupler_keys: set[tuple]) -> list:
    return [item for item in records if _read_coupler_key(item) in coupler_keys]


def prune_slots(
    slots: list[dict[str, Any]], voice_ids: set[int], coupler_keys: set[tuple]
) -> list[dict[str, Any]]:
    result = []
    for slot in slots:
        pruned = {
            **slot,
            "voice_states": _voices(slot["voice_states"], voice_ids),
            "coupler_states": _couplers(slot["coupler_states"], coupler_keys),
        }
        if "divisionals" in slot:
            pruned["divisionals"] = [
                {**item, "voice_states": _voices(item.get("voice_states", []), voice_ids)}
                for item in slot["divisionals"]
            ]
        result.append(pruned)
    return result


def prune_stages(
    stages: list[dict[str, Any]], voice_ids: set[int], coupler_keys: set[tuple]
) -> list[dict[str, Any]]:
    return [
        {
            **stage,
            "voice_actions": _voices(stage.get("voice_actions", []), voice_ids),
            "coupler_actions": _couplers(stage.get("coupler_actions", []), coupler_keys),
        }
        for stage in stages
    ]
