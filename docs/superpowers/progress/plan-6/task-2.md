Task 2: done. voicelib/compass/dsp.py, tests/voicelib/{synth_pipes,test_compass_dsp}.py (11 tests pass).
Ruling: cepstral_envelope smooths a running maximum (one harmonic spacing) of the mean spectrum instead of the raw magnitude: the plain version followed leakage valleys (10.7 dB off the formants); the peak-following one passes the 3 dB test. Cost if wrong: on real noisy recordings the envelope tracks partial peaks only (what the gain curve wants).
Speed: 10 s stereo 48 kHz shift = 0.3 s.
