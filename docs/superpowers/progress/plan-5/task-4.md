# Task 4: done
voicelib/worker_repair.py; organizer/services/import_session.py (ImportSession, _SpawnedWorker). A kill reports cancelled(id) when the user had cancelled, else failed('crash'), once. Tests: tests/test_import_session.py + tests/voicelib/test_worker_repair.py, 13 pass incl. the slow real-worker numpy-free test.
