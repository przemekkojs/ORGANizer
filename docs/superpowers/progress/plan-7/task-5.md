# Task 5: Model, persistence, app-side sync
Status: done.
Files: organizer/models/organ_objects.py (Voice.synth, "synth" written only when non-empty, read via clean_params), organizer/services/organ_components/voices.py + organ_service.py (set_voice_synth, save_deferred), organizer/services/sound_service.py (synth in voice messages); tests/test_synth_params_model.py.
Tests: model/profile/golden files 80 passed; full suite at the end.
Next: Task 6 dialog.
