# Task 6: Context menu and Parameters dialog
Status: done.
Files: organizer/ui/dialogs/synth_params_dialog.py, panels/voices_panel.py (`_voice_menu_actions`, `voice-menu`, `_open_synth_params`, `_close_stale_synth_dialogs`), main_window.py (`_synth_dialogs`, stale check in `_refresh_non_ui`); tests/test_synth_params_dialog.py.
Decisions: plan 4 not merged, so this task created the C10 hook exactly as specified (right-click on the voice toggle; other assignable widgets unchanged). Stale-voice check runs in `_refresh_non_ui`, which every refresh and `_render_all` calls.
Tests: test_synth_params_dialog 9 passed; dialogs/voices_panel/refresh_scopes 113 passed.
Next: Task 7 renderer, perf, docs.
