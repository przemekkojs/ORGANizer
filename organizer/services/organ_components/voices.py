"""Voices: add/enable/assign/remove/update and lookup."""
from dataclasses import replace

import edition
from organizer.models.voice_types import clean_ranks
from organizer.services.auto_width import auto_widths
from organizer.models import SampleVoiceRef, Voice, VoiceType, midi_control_id, voice_sort_key
from organizer.models.sample_ref import NOISE_ROLES
from organizer.models.voice_types import UNSET, normalize_footage
from organizer.services.organ_components.context import OrganContext
from organizer.services.organ_components.helpers import required_name
from sound.spatial import MAX_WIDTH
from organizer.models.synth_data import clean_correction, clean_overrides
from organizer.models.synth_fit import NEUTRAL_PARAMS, VoiceFit, applied_overrides
from sound.section import fixed


class VoiceManager:
    def __init__(self, ctx: OrganContext) -> None:
        self._ctx = ctx

    def add_voice(
        self,
        keyboard_id: str,
        name: str,
        voice_type: VoiceType = VoiceType.PRINCIPAL,
        footage: str | None = None,
        anches: bool = False,
    ) -> Voice:
        with self._ctx.host._voice_lock:
            keyboard = self._ctx.host._keyboard(keyboard_id)
            if edition.MAX_VOICES < 256 and len(self._ctx.state.voices) >= edition.MAX_VOICES:
                raise ValueError(
                    f"This edition holds at most {edition.MAX_VOICES} voices.")
            voice_id = next(
                (value for value in range(256) if value not in self._ctx.state.voices),
                None,
            )
            if voice_id is None:
                raise ValueError("All 256 voice IDs are in use")
            voice = Voice(
                voice_id,
                required_name(name),
                voice_type=VoiceType(voice_type),
                footage=normalize_footage(footage),
                anches=bool(anches),
            )

            def attach() -> None:
                self._ctx.state.voices[voice_id] = voice
                if keyboard.voice_ids is None:
                    keyboard.voice_ids = []
                keyboard.voice_ids.append(voice_id)

            self._ctx.host._cancelers.transition(attach)
            self._ctx.host._sync_general_routes()
            self._ctx.host.save()
            return voice

    def enable_voices(self, keyboard_id: str) -> None:
        keyboard = self._ctx.host._keyboard(keyboard_id)
        if keyboard.voice_ids is None:
            keyboard.voice_ids = []
            self._ctx.host.save()

    def voices_for_keyboard(self, keyboard_id: str) -> list[Voice]:
        keyboard = self._ctx.host._keyboard(keyboard_id)
        return sorted(
            (
                self._ctx.state.voices[voice_id]
                for voice_id in keyboard.voice_ids or []
                if voice_id in self._ctx.state.voices
            ),
            key=voice_sort_key,
        )

    def assign_voice(self, keyboard_id: str, voice_id: int) -> None:
        keyboard = self._ctx.host._keyboard(keyboard_id)
        if voice_id not in self._ctx.state.voices:
            raise ValueError(f"Voice ID {voice_id} was not found")
        if keyboard.voice_ids is None:
            keyboard.voice_ids = []
        if voice_id not in keyboard.voice_ids:
            self._ctx.host._cancelers.transition(
                lambda: (keyboard.voice_ids.append(voice_id),
                         self._ctx.host._registrations.apply())
            )

    def remove_voice(self, keyboard_id: str, voice_id: int) -> None:
        keyboard = self._ctx.host._keyboard(keyboard_id)
        if keyboard.voice_ids is not None and voice_id in keyboard.voice_ids:
            def detach() -> None:
                keyboard.voice_ids.remove(voice_id)
                keyboard.voice_ranges.pop(voice_id, None)
                self._remove_unreferenced_voices([voice_id])

            self._ctx.host._cancelers.transition(detach)

    def remove_voices(self, keyboard_id: str) -> None:
        keyboard = self._ctx.host._keyboard(keyboard_id)
        removed = keyboard.voice_ids or []

        def detach() -> None:
            keyboard.voice_ids = None
            keyboard.voice_ranges.clear()
            self._remove_unreferenced_voices(removed)

        self._ctx.host._cancelers.transition(detach)

    def update_voice(
        self,
        voice_id: int,
        *,
        name: str | None = None,
        voice_type: VoiceType | None = None,
        footage: "str | None | object" = UNSET,
        anches: bool | None = None,
    ) -> None:
        voice = self._voice(voice_id)
        # Validate everything before mutating anything.
        new_name = required_name(name) if name is not None else None
        new_type = VoiceType(voice_type) if voice_type is not None else None
        new_footage = (
            normalize_footage(footage) if footage is not UNSET else UNSET
        )
        def apply() -> None:
            if new_name is not None:
                voice.name = new_name
            if new_type is not None and new_type != voice.voice_type and voice.fit is not None:
                # The correction is relative to the old type's model.
                voice.synth, voice.fit = dict(voice.fit.previous), None
                self._ctx.host.save_profile_deferred()
            if new_type is not None:
                voice.voice_type = new_type
            if new_footage is not UNSET:
                voice.footage = new_footage
            if anches is not None:
                voice.anches = bool(anches)

        self._ctx.host._cancelers.transition(apply)

    def set_voice_synth(self, voice_id: int, params) -> None:
        """Store the cleaned synth parameters; the write is deferred (slider edits)."""
        voice = self._voice(voice_id)
        cleaned = clean_overrides(params)
        if cleaned == applied_overrides(voice):
            return
        if voice.fit is not None and not edition.FIT:  # the fit stays as measured
            voice.fit = replace(voice.fit, previous=cleaned)
        else:
            voice.synth = cleaned
        self._ctx.host.save_deferred()

    def apply_voice_fit(self, voice_id: int, correction, measured, source: str) -> None:
        voice = self._voice(voice_id)
        cleaned = clean_correction(correction)
        if cleaned is None:
            raise ValueError("The correction is not valid.")
        previous = dict(voice.fit.previous if voice.fit else voice.synth)
        voice.synth = clean_overrides({**voice.synth, **NEUTRAL_PARAMS, **measured})
        voice.fit = VoiceFit(cleaned, previous, source)
        self._ctx.host.save_profile_deferred()

    def remove_voice_fit(self, voice_id: int) -> None:
        voice = self._voice(voice_id)
        if voice.fit is None:
            return
        voice.synth, voice.fit = dict(voice.fit.previous), None
        self._ctx.host.save_profile_deferred()

    def set_voice_width(self, voice_id: int, width: int) -> None:
        """Clamped to -100..100; the write is deferred (slider edits)."""
        voice = self._voice(voice_id)
        width = max(-MAX_WIDTH, min(MAX_WIDTH, int(width)))
        if voice.width == width:
            return
        voice.width = width
        self._ctx.host.save_profile_deferred()

    def auto_width(self) -> None:
        for voice_id, width in auto_widths(self._ctx.state).items():
            self.set_voice_width(voice_id, width)

    def set_voice_sample(self, voice_id: int, ref) -> None:
        """Model change only (no MIDI request, no save), like ``update_voice``."""
        voice = self._voice(voice_id)
        if ref is not None and not isinstance(ref, SampleVoiceRef):
            raise ValueError("sample must be a SampleVoiceRef or None")
        if voice.sample == ref:
            return
        voice.sample = ref

    def set_voice_noise_role(self, voice_id: int, role: str | None) -> None:
        voice = self._voice(voice_id)
        if role is not None and role not in NOISE_ROLES:
            raise ValueError(f"noise role must be one of {NOISE_ROLES} or None")
        if role is not None and fixed(voice_id) is not None:
            raise ValueError("A Floating Division voice cannot be a noise.")
        if voice.noise_role == role:
            return
        if role is not None and voice.synthesized:
            raise ValueError("A synthesized voice cannot be a noise.")
        voice.noise_role = role
        self._ctx.host.save_profile_deferred()

    def set_voice_ranks(self, voice_id: int, ranks, repeats: bool | None) -> None:
        """A mixture's ranks and breaks; ``()`` and ``None`` follow the name."""
        voice = self._voice(voice_id)
        ranks = clean_ranks(ranks)
        if (voice.ranks, voice.repeats) == (ranks, repeats):
            return
        voice.ranks, voice.repeats = ranks, repeats
        self._ctx.host.save_deferred()

    def set_voice_synthesized(self, voice_id: int, synthesized: bool) -> None:
        """Sampler mode: the synth plays the voice; its sample stays stored."""
        voice = self._voice(voice_id)
        synthesized = bool(synthesized)
        if voice.synthesized == synthesized:
            return
        if synthesized and voice.noise_role is not None:
            raise ValueError("A noise voice cannot be synthesized.")
        voice.synthesized = synthesized
        self._ctx.host.save_profile_deferred()

    def set_voice_enabled(self, voice_id: int, enabled: bool) -> bool:
        voice = self._voice(voice_id)
        enabled = bool(enabled)
        if voice.locked or voice.enabled == enabled:
            return False
        if voice.cancelled:
            # The hand register is recorded; the host hears nothing (silenced).
            voice.enabled = enabled
            self._ctx.host.save()
            return True
        if self._ctx.host._requests.is_suppressed("voices"):
            return self.set_voice_enabled_silently(voice_id, enabled)
        if (
            voice.general_enabled is None  # manual voice under a General: model-only
            and voice.registration_enabled is None
            and voice.is_enabled != enabled
            and self._ctx.host._request_change(
                midi_control_id("voice", voice_id), int(enabled), int(voice.is_enabled)
            )
        ):
            return False
        voice.enabled = enabled
        self._ctx.host.save()
        return True

    def set_voice_enabled_silently(self, voice_id: int, enabled: bool) -> bool:
        """Change the model only; ``flush_suppressed("voices")`` sends it later."""
        voice = self._voice(voice_id)
        enabled = bool(enabled)
        if voice.locked or voice.enabled == enabled:
            return False
        self._ctx.host._requests.note_silent(
            "voices",
            midi_control_id("voice", voice_id),
            int(voice.is_enabled),
            int(voice.enabled),
        )
        voice.enabled = enabled
        self._ctx.host.save()
        return True

    def _voice(self, voice_id: int) -> Voice:
        voice = self._ctx.state.voice(voice_id)
        if voice is None:
            raise ValueError(f"Voice ID {voice_id} was not found")
        return voice

    def _remove_unreferenced_voices(self, voice_ids: list[int]) -> None:
        referenced = {
            voice_id
            for keyboard in self._ctx.state.keyboards
            for voice_id in keyboard.voice_ids or []
        }
        for voice_id in voice_ids:
            if voice_id not in referenced:
                self._ctx.state.voices.pop(voice_id, None)
                for preset in self._ctx.state.combination_presets.values():
                    preset.voice_states.pop(voice_id, None)
                    for divisional in preset.divisionals.values():
                        divisional.voice_states.pop(voice_id, None)
        self._ctx.host._drop_removed_entries()
        self._ctx.host._registrations.prune()
        self._ctx.host._sync_general_routes()
