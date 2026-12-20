# Task 5: SoundService follows the profile
Status: done, review approved.
Commits: f8ef49d
Files: sound_service.py, sound/settings.py, engine_mode_migration.py, engine_panel.py, tests
Decisions: migration skips version >= 3 profiles; settings save keeps a legacy "enabled" key.
Tests: full suite 1584 passed, 4 skipped, 3 known failures.
Next (Task 6): mode combo calls set_engine_mode, then sync_registry(), then refreshes Generals (refresh was removed with the checkbox).
