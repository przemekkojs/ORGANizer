"""Per-profile sound options (engine mode and tuning).

They are settings, not registrations: a change is persisted into the active
profile at once, like the Console keyboard order.
"""
from organizer.models.engine_options import (
    ENGINE_MODES,
    MAX_TUNING_A4,
    MIN_TUNING_A4,
    valid_level, valid_width,
    TEMPERAMENTS,
)
from organizer.services.organ_components.context import OrganContext


class SoundOptionsManager:
    def __init__(self, ctx: OrganContext) -> None:
        self._ctx = ctx

    def set_engine_mode(self, mode: str) -> None:
        if mode not in ENGINE_MODES:
            raise ValueError(f"Unknown engine mode: {mode}")
        if mode == self._ctx.state.engine_mode:
            return
        self._ctx.state.engine_mode = mode
        self._persist()

    def set_tuning(self, a4: float, temperament: str) -> None:
        if (
            not isinstance(a4, (int, float))
            or isinstance(a4, bool)
            or not MIN_TUNING_A4 <= a4 <= MAX_TUNING_A4
        ):
            raise ValueError(
                f"A4 must be between {MIN_TUNING_A4:g} and {MAX_TUNING_A4:g} Hz"
            )
        if temperament not in TEMPERAMENTS:
            raise ValueError(f"Unknown temperament: {temperament}")
        state = self._ctx.state
        if (float(a4), temperament) == (state.tuning_a4, state.temperament):
            return
        state.tuning_a4 = float(a4)
        state.temperament = temperament
        self._persist()

    def set_reverb(self, reverb_id: str, dry: int, room: int,
                   width: int | None = None) -> None:
        if not isinstance(reverb_id, str) or not reverb_id.strip():
            raise ValueError("Reverb id must be a non-empty string")
        if not valid_level(dry) or not valid_level(room):
            raise ValueError("Dry and Room must be whole numbers from 0 to 100")
        if width is not None and not valid_width(width):
            raise ValueError("Width must be a whole number from 0 to 200")
        state = self._ctx.state
        new = (reverb_id, int(dry), int(room),
               state.reverb_width if width is None else int(width))
        if new == (state.reverb_id, state.reverb_dry, state.reverb_room, state.reverb_width):
            return
        state.reverb_id, state.reverb_dry, state.reverb_room, state.reverb_width = new
        self._persist()

    def set_floating_enabled(self, enabled: bool) -> None:
        if bool(enabled) == self._ctx.state.floating_enabled:
            return
        self._ctx.state.floating_enabled = bool(enabled)
        self._persist()

    def _persist(self) -> None:
        self._ctx.host.save()
        if self._ctx.host.active_profile_id is not None:
            self._ctx.host._persist_active_profile()
