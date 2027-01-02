"""Golden test pinning the on-disk profile format byte-for-byte.

Ids are made deterministic by replacing ``uuid.uuid4`` with a counter.
Regenerate the snapshot with ``ORGANIZER_UPDATE_GOLDEN=1 python -m pytest
tests/test_profile_golden.py`` (only when a format change is intended).
"""

import hashlib
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from organizer.models.organ_objects import (
    MidiControlAssignment,
    OrganState,
    midi_control_id,
)
from organizer.services.organ_service import OrganService
from organizer.services.profile_store import ProfileStore

GOLDEN = Path(__file__).parent / "golden" / "profile_tree.json"


@pytest.fixture
def deterministic_uuid(monkeypatch):
    counter = iter(range(1, 1_000_000))
    monkeypatch.setattr(uuid, "uuid4", lambda: uuid.UUID(int=next(counter)))


def _snapshot(tmp_path: Path) -> dict[str, dict[str, str]]:
    service = _build(tmp_path)
    initial = _tree(tmp_path / "profiles")
    resaved = _reload_and_save(tmp_path, service.active_profile_id)
    # Existing behaviour: the first reload regenerates coupler routes in a
    # different order, so the resaved tree is pinned separately; after that
    # load/save is a fixed point.
    assert _reload_and_save(tmp_path, service.active_profile_id) == resaved
    return {"initial": initial, "resaved": resaved}


def _tree(root: Path) -> dict[str, str]:
    result = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            data = path.read_bytes()
            result[path.relative_to(root).as_posix()] = (
                hashlib.sha256(data).hexdigest() + f":{len(data)}"
            )
    return result


def _build(tmp_path: Path) -> OrganService:
    service = OrganService(tmp_path / "organizer.json")
    service.create_profile("Golden")
    great = service.add_keyboard("Great", "Manual", "great", 1)
    swell = service.add_keyboard("Swell", "Manual", "swell", 2)
    voices = [service.add_voice(great.object_id, name) for name in ("P8", "O4")]
    voices.append(service.add_voice(swell.object_id, "Gedackt"))
    service.set_voice_enabled(voices[0].voice_id, True)
    service.add_controller("Swell", "Box", "swell", 7)
    service.add_general_swell("Master", "great", 11)
    general = service.create_general("Tutti")
    service.set_general_voice_state(general.general_id, voices[1].voice_id, True)
    service.save_combination(1)
    service.set_voice_enabled(voices[2].voice_id, True)
    service.save_combination(42)
    stage = service.add_crescendo_stage()
    service.set_crescendo_route(stage.stage_id, "voice", voices[1].voice_id, True)
    service.set_midi_assignment(
        midi_control_id("voice", voices[0].voice_id),
        MidiControlAssignment(channel=3, note=60, device_ids=["great"]),
    )
    service.save_profile()
    return service


def test_profile_tree_matches_golden(tmp_path):
    # Crescendo route order follows set iteration over string tuples, which
    # depends on hash randomisation; run the build with a fixed hash seed in
    # a subprocess so the comparison stays byte-for-byte and not flaky.
    env = dict(os.environ, PYTHONHASHSEED="0")
    output = subprocess.run(
        [sys.executable, "-m", "tests.test_profile_golden", str(tmp_path)],
        cwd=Path(__file__).parent.parent,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    snapshot = json.loads(output)
    if os.environ.get("ORGANIZER_UPDATE_GOLDEN"):
        GOLDEN.parent.mkdir(exist_ok=True)
        GOLDEN.write_text(json.dumps(snapshot, indent=2, sort_keys=True) + "\n")
    assert snapshot == json.loads(GOLDEN.read_text())

def _reload_and_save(tmp_path: Path, profile_id: str) -> dict[str, str]:
    reloaded = OrganService(tmp_path / "organizer.json")
    reloaded.load_profile(profile_id)
    reloaded.save_profile()
    return _tree(tmp_path / "profiles")


def test_organ_state_round_trip(tmp_path, deterministic_uuid):
    state = _build(tmp_path).state
    data = state.to_dict()
    # from_dict normalises (e.g. route order), so pin a fixed point.
    once = OrganState.from_dict(data).to_dict()
    assert OrganState.from_dict(once).to_dict() == once
    assert json.dumps(once, sort_keys=True) == json.dumps(
        OrganState.from_dict(json.loads(json.dumps(data))).to_dict(),
        sort_keys=True,
    )


if __name__ == "__main__":
    counter = iter(range(1, 1_000_000))
    uuid.uuid4 = lambda: uuid.UUID(int=next(counter))
    ProfileStore._today = staticmethod(lambda: "2027-01-02")
    print(json.dumps(_snapshot(Path(sys.argv[1]))))
