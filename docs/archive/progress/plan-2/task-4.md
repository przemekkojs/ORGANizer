# Task 4: engine mode, migration, profile v3
Status: done, review approved.
Commits: 823cc18
Files: engine_mode_migration.py, organ_components/sound_options.py, engine_options.py, organ_objects.py, controllers.py, organ_service.py, profile_store.py, sound/settings.py, tests
Decisions: golden snapshot changed in hashes only.
Tests: full suite 1573 passed, 4 skipped, 3 known failures.
Next (Task 5): migration skips version >= 3 profiles; settings save keeps a legacy "enabled" key. The developer's real sound-engine.json has "enabled": false, so first start writes "off" into real profiles (as designed).
