# Task 2: done
KeyboardModulation.tremolo_rate_hz; NativeMixer.set_modulation sends BUS_TREMOLO_RATE (given rate or default); core passes it through (rate-only change = modulation change, by dataclass equality); SoundService._modulation fills it from Tremolo.rate_hz.
Tests: test_native_mixer/test_core/test_sound_service 123 pass. Existing mixer test updated for the extra rate param.
Process note: the full suite takes ~10 min here, so per-task runs are targeted; one full run at the end.
