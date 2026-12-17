Task 3: done. voicelib/compass/render.py, wav.write_wav24, tests/voicelib/{compass_lib,test_compass_render}.py (9 pass).
Ruling: `voice_id` argument of render_layer is the folder below audio/generated = the .voice file stem (real voice ids contain ':', illegal in Windows paths). Cost if wrong: Task 4 must pass the stem.
Ruling: write_wav24 loops are (start, end exclusive), stored inclusive (matches WavInfo.Loop).
Ruling: the attack is read up to loop end + 3 periods so the loop match has a tail; the output is cut at the new loop end.
Next: Task 4 (extend.py); compass_lib.make_voice_library builds the test library.
