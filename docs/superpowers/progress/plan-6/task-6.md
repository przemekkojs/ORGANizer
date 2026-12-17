Task 6: done (steps 1-3). tools/compass_listen.py + test, docs in CLAUDE.md, README.md, voicelib/README.md.
Step 4 (listening session with the user) not done: needs the user and a real import.
Final review: self-review (no reviewer subagent was started; the user did not ask for one).
Deferred minors: a cancelled CompassJob killed by the app leaves audio/generated/.tmp-* (harmless, removed by the next extension of that voice only if same name: not removed); progress detail says "files" for the extend phase.
Listening session (Caen Diapason 8, Cromorne 8, keys 88/92/96): s0 too sharp/synthetic, s0.5 sharp on 88/92, s1 muffled but most pleasant; user chose 0.6-0.9.
Ruling: ShiftParams.envelope_strength default 1.0 -> 0.75 -> 0.9 (second blind round 0.6/0.75/0.9: user picked 0.9). The synthetic ground-truth test pins strength 1.0 explicitly (it measures full correction). Existing extensions keep their paths until regenerated (the hash changes).
