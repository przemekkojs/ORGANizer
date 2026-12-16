"""Per-profile sound options (engine mode and tuning).

They are settings, not registrations: a change is persisted into the active
profile at once, like the Console keyboard order.
"""
from organizer.models.engine_options import (
    ENGINE_MODES,
    MAX_TUNING_A4,
    MIN_TUNING_A4,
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

    def _persist(self) -> None:
        self._ctx.host.save()
        if self._ctx.host.active_profile_id is not None:
            self._ctx.host._persist_active_profile()
