"""Keyboard registrations 1-5: ticked voices that override one keyboard.

The hand registers stay as they are underneath; releasing the number (0) lets
them be heard again. ``keyboard.registration`` is runtime only.
"""
from organizer.models import REGISTRATION_CLEAR, REGISTRATION_NUMBERS
from organizer.services.organ_components.context import OrganContext


class RegistrationManager:
    def __init__(self, ctx: OrganContext) -> None:
        self._ctx = ctx

    def set_voice(self, keyboard_id: str, number: int, voice_id: int, on: bool) -> None:
        keyboard = self._ctx.host._keyboard(keyboard_id)
        if number not in REGISTRATION_NUMBERS:
            raise ValueError("A registration number is 1 to 5")
        if voice_id not in (keyboard.voice_ids or []):
            raise ValueError("The voice is not on this keyboard")

        def change() -> None:
            ticked = set(keyboard.registrations.get(number, ()))
            ticked.add(voice_id) if on else ticked.discard(voice_id)
            if ticked:
                keyboard.registrations[number] = sorted(ticked)
            else:
                keyboard.registrations.pop(number, None)

        self._change(change)
        self._ctx.host.save_profile_deferred()

    def press(self, keyboard_id: str, index: int) -> None:
        """0 = the hand, 1-5 (the active one again releases), 6 = clear."""
        keyboard = self._ctx.host._keyboard(keyboard_id)
        if index == REGISTRATION_CLEAR:
            self.clear(keyboard_id)
            return
        if index not in (0, *REGISTRATION_NUMBERS):
            raise ValueError("Unknown registration button")
        number = None if index == 0 or keyboard.registration == index else index
        self._change(lambda: setattr(keyboard, "registration", number))

    def clear(self, keyboard_id: str) -> None:
        """Back to the hand, then its voices go off; Crescendo's stay."""
        host = self._ctx.host
        keyboard = host._keyboard(keyboard_id)
        self._change(lambda: setattr(keyboard, "registration", None))
        for voice_id in keyboard.voice_ids or []:
            voice = self._ctx.state.voices.get(voice_id)
            if voice is None or voice.locked or not voice.enabled:
                continue
            if voice.crescendo_enabled:
                voice.enabled = False  # what sounds does not change
                host.save_deferred()
            else:
                host.set_voice_enabled(voice_id, False)

    def release_all(self) -> None:
        self._change(self.forget)

    def forget(self) -> None:
        """Drop every active number without telling anyone (General, Panic)."""
        for keyboard in self._ctx.state.keyboards:
            keyboard.registration = None

    def prune(self) -> None:
        voices = self._ctx.state.voices
        for keyboard in self._ctx.state.keyboards:
            carried = set(keyboard.voice_ids or []) & set(voices)
            keyboard.registrations = {
                number: kept for number, ids in keyboard.registrations.items()
                if (kept := [i for i in ids if i in carried])
            }

    def apply(self) -> None:
        """Set each voice's override from the active numbers."""
        state = self._ctx.state
        ticked: dict[int, bool] = {}
        for keyboard in state.keyboards:
            if keyboard.registration is None:
                continue
            on = set(keyboard.registrations.get(keyboard.registration, ()))
            for voice_id in keyboard.voice_ids or []:
                ticked[voice_id] = ticked.get(voice_id, False) or voice_id in on
        for voice_id, voice in state.voices.items():
            voice.registration_enabled = ticked.get(voice_id)

    def _change(self, mutate) -> None:
        previous = self._ctx.host.effective_state_snapshot()
        mutate()
        self.apply()
        self._ctx.host._flush_effective_changes(previous)
