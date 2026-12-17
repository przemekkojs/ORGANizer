# Task 11: end to end, tool, docs
Done. tests/sound/test_sampler_end_to_end.py (4, real engine), test_sampler_real_sets.py (passes here), tools/sampler_import.py, docs.
Ruling: the mini set's recorded tone is quantised to its loop length, so pitch is checked within 7 % of 220 Hz and exactly through the 415/440 ratio.
Ruling: abort test slows add_sample (SlowAdd) so the loader's 50 ms memory check runs on a tiny set.
