"""Voices: add/enable/assign/remove/update and lookup."""
from organizer.models import Voice, midi_control_id
from organizer.services.organ_components.context import OrganContext
from organizer.services.organ_components.helpers import required_name


class VoiceManager:
    def __init__(self, ctx: OrganContext) -> None:
        self._ctx = ctx

    def add_voice(self, keyboard_id: str, name: str) -> Voice:
        with self._ctx.host._voice_lock:
            keyboard = self._ctx.host._keyboard(keyboard_id)
            voice_id = next(
                (value for value in range(256) if value not in self._ctx.state.voices),
                None,
            )
            if voice_id is None:
                raise ValueError("All 256 voice IDs are in use")
            voice = Voice(voice_id, required_name(name))
            self._ctx.state.voices[voice_id] = voice
            if keyboard.voice_ids is None:
                keyboard.voice_ids = []
            keyboard.voice_ids.append(voice_id)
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
        return [
            self._ctx.state.voices[voice_id]
            for voice_id in keyboard.voice_ids or []
            if voice_id in self._ctx.state.voices
        ]

    def assign_voice(self, keyboard_id: str, voice_id: int) -> None:
        keyboard = self._ctx.host._keyboard(keyboard_id)
        if voice_id not in self._ctx.state.voices:
            raise ValueError(f"Voice ID {voice_id} was not found")
        if keyboard.voice_ids is None:
            keyboard.voice_ids = []
        if voice_id not in keyboard.voice_ids:
            keyboard.voice_ids.append(voice_id)
            self._ctx.host.save()

    def remove_voice(self, keyboard_id: str, voice_id: int) -> None:
        keyboard = self._ctx.host._keyboard(keyboard_id)
        if keyboard.voice_ids is not None and voice_id in keyboard.voice_ids:
            keyboard.voice_ids.remove(voice_id)
            self._remove_unreferenced_voices([voice_id])
            self._ctx.host.save()

    def remove_voices(self, keyboard_id: str) -> None:
        keyboard = self._ctx.host._keyboard(keyboard_id)
        removed = keyboard.voice_ids or []
        keyboard.voice_ids = None
        self._remove_unreferenced_voices(removed)
        self._ctx.host.save()

    def update_voice(
        self,
        voice_id: int,
        *,
        name: str | None = None,
    ) -> None:
        voice = self._voice(voice_id)
        if name is not None:
            voice.name = required_name(name)
        self._ctx.host.save()

    def set_voice_enabled(self, voice_id: int, enabled: bool) -> bool:
        voice = self._voice(voice_id)
        enabled = bool(enabled)
        if voice.enabled == enabled:
            return False
        if self._ctx.host._requests.is_suppressed("voices"):
            return self.set_voice_enabled_silently(voice_id, enabled)
        if (
            voice.general_enabled is None  # manual voice under a General: model-only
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
        if voice.enabled == enabled:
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
        try:
            return self._ctx.state.voices[voice_id]
        except KeyError as exc:
            raise ValueError(f"Voice ID {voice_id} was not found") from exc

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
        self._ctx.host._sync_general_routes()
