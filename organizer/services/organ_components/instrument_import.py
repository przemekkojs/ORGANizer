"""Build a profile from an ``InstrumentPlan`` (all or nothing)."""
from __future__ import annotations

from organizer.models import UNASSIGNED_DEVICE, OrganState, VoiceType
from organizer.models.sample_ref import SampleVoiceRef


class InstrumentImporter:
    def __init__(self, organ) -> None:
        self._organ = organ

    def create(self, name: str, plan) -> str:
        organ = self._organ
        previous = organ.active_profile_id
        snapshot = organ.state.to_dict()
        device_infos = list(organ.device_infos.values())
        new_id = None
        try:
            new_id = organ.create_empty_profile(name)
            for index, planned in enumerate(plan.keyboards):
                keyboard = organ.add_keyboard(
                    planned.name, planned.keyboard_type, UNASSIGNED_DEVICE)
                if planned.keyboard_input is not None:
                    organ.set_keyboard_inputs(
                        keyboard.object_id, [planned.keyboard_input])
                for voice in planned.voices:
                    created = organ.add_voice(
                        keyboard.object_id, voice.name, VoiceType(voice.voice_type),
                        voice.footage, voice.anches)
                    if voice.library_voice_id:
                        organ.set_voice_sample(
                            created.voice_id,
                            SampleVoiceRef(voice.library_voice_id, voice.rel_path))
                        organ.set_voice_noise_role(created.voice_id, voice.noise_role)
                if planned.swell_name:
                    swell = organ.add_controller(
                        "Swell", planned.swell_name, UNASSIGNED_DEVICE, 11 + index)
                    organ.set_keyboard_swell(keyboard.object_id, swell.object_id)
                if planned.tremolo_rate_hz is not None:
                    organ.set_tremolo_rate(keyboard.object_id, planned.tremolo_rate_hz)
            organ.set_engine_mode(plan.engine_mode)
            organ.set_tuning(plan.tuning_a4, plan.temperament)
            organ.state.locked = plan.locked  # last: the calls above edit it
            organ.save_profile()
            return new_id
        except BaseException:
            if new_id is not None:
                try:
                    organ.delete_profile(new_id)
                except Exception:  # noqa: BLE001 - keep the original error
                    pass
            if previous is not None:
                try:
                    organ.load_profile(previous)
                except Exception:  # noqa: BLE001
                    pass
            else:  # no profile to go back to: put the old in-memory state back
                try:
                    organ.state = OrganState.from_dict(snapshot)
                    organ.set_device_infos(device_infos)
                    organ.save()
                except Exception:  # noqa: BLE001
                    pass
            raise
