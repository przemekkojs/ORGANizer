"""Floating Division and accessory switches: model-only, like the Tremolo."""
from __future__ import annotations

from collections.abc import Callable

import edition
from organizer.models.aux_registers import is_set_id
from organizer.models.engine_options import effective_engine_mode
from organizer.models.sample_ref import SampleVoiceRef
from organizer.services.organ_components.context import OrganContext
from sound.section import ACCESSORIES

_ACCESSORY_IDS = {item.key: item.voice_id for item in ACCESSORIES}


class SectionSwitchManager:
    def __init__(self, ctx: OrganContext) -> None:
        self._ctx = ctx
        self._listeners: list[Callable[[str], None]] = []
        # Runtime: accessories whose sample the engine could not read.
        self._silent: set[int] = set()

    def _register(self, key: str):
        state = self._ctx.state
        register = state.aux.get(key)
        if register is None:  # a keyboard added without ensure_aux
            state.ensure_aux()
            register = state.aux.get(key)
        if register is None:
            raise ValueError(f"Switch {key} was not found")
        return register

    def enabled(self, key: str) -> bool:
        return self._register(key).enabled

    def effective(self, key: str) -> bool:
        return self._register(key).is_enabled

    def available(self, key: str) -> bool:
        """Only the built-in engine plays these: false when the profile's mode
        is off or the edition has no engine."""
        self._register(key)
        mode = effective_engine_mode(self._ctx.state.engine_mode)
        if not edition.sound() or mode == "off":
            return False
        kind, _, rest = key.partition(":")
        if kind != "acc" or mode != "sampler":
            return True
        voice_id = _ACCESSORY_IDS[rest.partition(":")[0]]
        voice = self._ctx.state.fixed_voices[voice_id]
        chosen = voice.sample is not None or voice.percussion is not None
        return chosen and voice_id not in self._silent

    def set_sample(self, name: str, ref: SampleVoiceRef | str | None) -> None:
        """What an accessory plays in Sampler mode: a library voice, a set of
        WAV files (``voicelib.percussion``) or nothing."""
        voice_id = _ACCESSORY_IDS.get(name)
        if voice_id is None:
            raise ValueError(f"{name} is not an accessory")
        if not (ref is None or isinstance(ref, SampleVoiceRef) or is_set_id(ref)):
            raise ValueError("sample must be a library voice, a file set or None")
        voice = self._ctx.state.fixed_voices[voice_id]
        sample = ref if isinstance(ref, SampleVoiceRef) else None
        percussion = ref if isinstance(ref, str) else None
        if (voice.sample, voice.percussion) == (sample, percussion):
            return
        voice.sample, voice.percussion = sample, percussion
        self._silent.discard(voice_id)
        self._ctx.host.save_profile_deferred()

    def set_silent(self, voice_ids) -> None:
        self._silent = set(voice_ids)

    def set_enabled(self, key: str, enabled: bool) -> bool:
        register = self._register(key)
        enabled = bool(enabled)
        if register.enabled == enabled:
            return False
        before = register.is_enabled
        register.enabled = enabled
        self._ctx.host.save()
        self._announce(register, before)
        return True

    def effective_snapshot(self) -> dict[str, bool]:
        return {
            key: register.is_enabled
            for key, register in self._ctx.state.aux.items()
        }

    def announce_effective(self, previous: dict[str, bool]) -> None:
        """Tell listeners about switches whose effective state differs from
        what was last announced; one never announced and missing from
        ``previous`` counts as off."""
        for key, register in list(self._ctx.state.aux.items()):
            self._announce(register, bool(previous.get(key, False)))

    def _announce(self, register, before: bool) -> None:
        """Tell listeners about an effective change, once."""
        baseline = register.announced if register.announced is not None else before
        now = register.is_enabled
        if now == baseline:
            return
        register.announced = now
        for listener in tuple(self._listeners):
            try:
                listener(register.key)
            except Exception:
                pass  # LOG: placeholder

    def add_listener(self, listener: Callable[[str], None]) -> Callable[[], None]:
        """``listener(key)`` after a switch changed; returns an idempotent remover."""
        self._listeners.append(listener)

        def remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove
