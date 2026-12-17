# Task 4: Engine integration
Status: done.
Files: sound/{sources,native_mixer,voice,core,protocol,process}.py; tests/sound/{fakes,test_core,test_voice,test_native_mixer,test_process,test_native_engine}.py; tests/test_sound_end_to_end.py.
Decisions: SynthData lives in sound/sources.py (pipe.py imports it; avoids a cycle); core takes `clock` and `voice_factory` kwargs (for tests and the renderer's --legacy); process poll interval 0.05, IDLE_BUDGET_S 0.004; plan 4 not merged, so no loader events / flush_pending in the control loop (plan 4 adds its own steps).
End-to-end rig: voices use the flute type, spectrum() settles 2 s (synth release tail ~1 s); the L==R test became a placement test (synth pipes are panned by design).
Tests: tests/sound 292 passed; full suite only known failures.
Next: Task 5 adds Voice.synth to the app model and sends it in SoundService._voice_message.
