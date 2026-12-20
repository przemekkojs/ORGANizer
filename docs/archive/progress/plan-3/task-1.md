# Task 1: package skeleton, WAV header reader
Status: done, review approved.
Commit: 82626a0
Files: voicelib/{__init__,wav}.py, tests/voicelib/{__init__,conftest,builders,test_wav,test_imports}.py
Decisions: inconsistent/short extensible fmt also raises UnsupportedAudio.
Tests: tests/voicelib 16 passed.
Next tasks: loops are not checked against frames (validate where used); read_wav_info lets OSError through.
