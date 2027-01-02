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
            ranks: list[tuple[int, str]] = []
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
                    if voice.key_range != "all":
                        organ.set_voice_range(
                            keyboard.object_id, created.voice_id, voice.key_range)
                if planned.swell_name:
                    swell = organ.add_controller(
                        "Swell", planned.swell_name, UNASSIGNED_DEVICE, 11 + index)
                    organ.set_keyboard_swell(keyboard.object_id, swell.object_id)
                    if planned.swell_depth_db is not None:
                        organ.set_swell_shape(
                            swell.object_id, depth_db=planned.swell_depth_db)
                if planned.tremolo_rate_hz is not None:
                    organ.set_tremolo_rate(keyboard.object_id, planned.tremolo_rate_hz)
                self._set_keyboard_up(keyboard.object_id, planned)
                if planned.manual_rank is not None:
                    ranks.append((planned.manual_rank, keyboard.object_id))
            # Lowest first: each call swaps a manual into its place.
            for rank, keyboard_id in sorted(ranks):
                organ.set_manual_rank(keyboard_id, rank)
            organ.set_engine_mode(plan.engine_mode)
            organ.set_tuning(plan.tuning_a4, plan.temperament)
            if plan.reverb is not None:
                organ.set_reverb(*plan.reverb)
            organ.set_floating_enabled(plan.floating_enabled)
            if plan.auto_width:
                organ.auto_width()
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

    def _set_keyboard_up(self, keyboard_id: str, planned) -> None:
        """Where it stands, its compass and its split (after its voices)."""
        organ = self._organ
        for axis, value in planned.position:
            organ.set_keyboard_position(keyboard_id, axis, value)
        options = {name: value for name, value in (
            ("key_low", planned.key_low), ("key_high", planned.key_high),
            ("short_octave", planned.short_octave or None),
            ("no_cis", planned.no_cis or None)) if value is not None}
        if options:
            organ.set_keyboard_options(keyboard_id, **options)
        if planned.split_key is not None:
            organ.set_keyboard_split(
                keyboard_id, enabled=True, key=planned.split_key)
