# Task 3: done
voicelib/features.py, worker_protocol.py (messages, PreviewSummary, ReportSummary, summarize), worker_session.py (reader thread + request loop; Cancel for running or queued request; a queued request is Cancelled when a later request of the same type is queued), worker.py.
Test-only hook: WorkerSession.progress_hook (called before rate limiting).
Tests: tests/voicelib (without test_real_sets, which scans the real Hauptwerk install) 401 pass.
