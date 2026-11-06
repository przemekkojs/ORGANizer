# Task 7 report
Removed the four read-only voice indicators (Crescendo, General, Reed cancelled, Mixture cancelled) from `_voice_row`, their registries from MainWindow and `_panel_registries`, and reduced `_sync_voice_toggles` to the user toggle (name kept). `_sync_cancelers` iterates `_voice_toggles`. Tests: new tests/test_voices_panel.py; test_cancelers_ui.py and test_refresh_scopes.py updated. Console lamps untouched.
Tests: 125 passed (voices_panel, cancelers_ui, refresh_scopes, organ_service, dialogs) before removing an unused import; re-run of focused set after that pending.
Concern: the "Console shows lamp" half of the model/console test asserts the model only.
