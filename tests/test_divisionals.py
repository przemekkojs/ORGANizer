"""Stored divisionals (replaced by registrations 1-5) stay in the files."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

from organizer.models import (  # noqa: E402
    CombinationPreset, Divisional, OrganState, midi_control_id,
)
from organizer.services.organ_service import OrganService  # noqa: E402


def populate(organ):
    great = organ.add_keyboard("Great", "Manual", "great")
    swell = organ.add_keyboard("Swell", "Manual", "swell")
    organ.add_voice(great.object_id, "Principal 8")
    organ.add_voice(great.object_id, "Octave 4")
    organ.add_voice(swell.object_id, "Flute 8")


@pytest.fixture
def organ(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    populate(service)
    return service


def test_a_save_keeps_stored_divisionals_and_they_round_trip(tmp_path, organ):
    great = organ.state.keyboards[0]
    divisional = Divisional({great.voice_ids[0]: True}, False, {})
    organ.state.combination_presets[7] = CombinationPreset(
        divisionals={(great.object_id, 7): divisional})
    organ.save_combination(7)
    organ.flush()

    restored = OrganService(tmp_path / "organizer.json")
    again = OrganState.from_dict(restored.state.to_dict())
    assert again.combination_presets[7].divisionals == {
        (great.object_id, 7): divisional}


def test_an_assignment_of_a_divisional_is_still_accepted(organ):
    great = organ.state.keyboards[0]
    assert organ.has_midi_control(midi_control_id("divisional", great.object_id, 4))
