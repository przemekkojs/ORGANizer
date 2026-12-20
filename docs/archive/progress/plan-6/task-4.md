Task 4: done. voicelib/compass/extend.py, tests/voicelib/test_compass_extend.py (10 pass).
Ruling: extend_voice does not call remove_extension first; it strips generated layers in memory, renders into audio/generated/.tmp-<uuid>, moves the files, saves, deletes unreferenced files. A cancel or error therefore leaves the old extension intact (the plan's literal "remove first" would lose it).
Ruling: generated folder name = .voice file stem (see task 3).
