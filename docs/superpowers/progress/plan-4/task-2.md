# Task 2: SampleSource
Done. Cubic playback, baked loop crossfade, phase-aligned release (32 buckets x 2 slopes).
Perf (release, 2000 sample instances + mass release): p99 3.9-4.6 ms vs 10.67 ms period; cubic kept.
Ruling: dip tests compare 1 ms windows with the sustain's own windows (plan's 0.9 x rms is invalid for sub-cycle windows).
Ruling: mono release with stereo attack tested through the to_channels helper.
