import dataclasses
import threading
import time
from pathlib import Path

import pytest

from sound.protocol import LoadFinished, LoadProgress, SamplerConfig, VoiceSample
from sound.sample_loader import LoadJob, SampleLoader, SamplesLoaded
from tests.sound.fakes import FakeNativeEngine, FakeProbe, wait_for

GB = 1 << 30


@pytest.fixture(autouse=True)
def no_leaked_threads():
    before = threading.active_count()
    yield
    assert wait_for(lambda: threading.active_count() <= before, 3.0), threading.enumerate()


class Rig:
    def __init__(self, mini, probe=None, engine=None):
        self.mini = mini
        self.engine = engine or FakeNativeEngine()
        self.events: list = []
        self.reports: list = []
        self.probe = probe or FakeProbe()
        self.loader = SampleLoader(self.engine, self.events.append, self.reports.append,
                                   probe=self.probe, threads=2)
        self.job_id = 0

    def job(self, names=("Principal 8",), bits=16, percent=75, extra=None):
        self.job_id += 1
        voices = {}
        for index, name in enumerate(names, 1):
            ref = self.mini.refs[name]
            voices[index] = VoiceSample(ref.voice_id, ref.rel_path)
        voices.update(extra or {})
        config = SamplerConfig(str(self.mini.library.root), bits, percent)
        return LoadJob(self.job_id, voices, config)

    def run(self, job, timeout=10.0):
        self.loader.submit(job)
        assert wait_for(lambda: self.finished(job.job_id) is not None
                        and any(isinstance(e, SamplesLoaded) and e.job_id == job.job_id
                                for e in self.events), timeout), self.reports
        return self.loaded(job.job_id)

    def finished(self, job_id):
        return next((r for r in self.reports if isinstance(r, LoadFinished) and r.job == job_id), None)

    def loaded(self, job_id):
        return next(e for e in self.events if isinstance(e, SamplesLoaded) and e.job_id == job_id)

    def adds(self):
        return self.engine.named("add_sample")

    def close(self):
        self.loader.stop()


@pytest.fixture
def rig(mini_library):
    made = []

    def make(**kwargs):
        r = Rig(mini_library, **kwargs)
        made.append(r)
        return r

    yield make
    for r in made:
        r.close()


def test_loads_every_voice_reports_progress_then_ok(rig, mini_library):
    r = rig()
    names = tuple(mini_library.refs)
    loaded = r.run(r.job(names))
    assert set(loaded.voices) == set(range(1, len(names) + 1))
    assert r.finished(1) == LoadFinished(1, "ok", "")
    phases = [p.phase for p in r.reports if isinstance(p, LoadProgress)]
    assert phases.index("headers") < phases.index("samples")
    assert loaded.loaded_bytes > 0 and loaded.locked


def test_shared_ranges_load_once(rig, mini_library):
    r = rig()
    r.run(r.job(("Principal 8", "Octave 4")))
    paths = [(a[0]["attack_path"], a[0]["attack_start"], a[0]["attack_end"]) for a in r.adds()]
    assert len(paths) == len(set(paths))


def test_unchanged_set_loads_nothing(rig):
    r = rig()
    r.run(r.job())
    count = len(r.adds())
    r.run(r.job())
    assert len(r.adds()) == count and count > 0


def test_frees_unneeded_before_estimating(rig):
    r = rig()
    r.run(r.job(("Principal 8",)))
    log = r.probe.log
    r.engine.calls.append(("marker", ()))
    reads_before = len(log)
    r.run(r.job(("Trompette 8",)))
    names = [name for name, _ in r.engine.calls]
    mark = names.index("marker")
    after = names[mark:]
    assert "remove_source" in after
    assert after.index("remove_source") < after.index("add_sample")
    assert len(log) > reads_before
    # the engine's source bytes shrank to the new bank before loading
    assert "flush" in after[:after.index("add_sample")]


def test_refuses_when_the_estimate_exceeds_the_limit(rig):
    r = rig(probe=FakeProbe(total=1 << 20, available=1 << 19))
    job = r.job()
    r.loader.submit(job)
    assert wait_for(lambda: r.finished(job.job_id) is not None
                    and any(isinstance(e, SamplesLoaded) for e in r.events))
    finished = r.finished(job.job_id)
    assert finished.status == "refused" and "GB" in finished.message
    assert r.adds() == []
    loaded = r.loaded(job.job_id)
    assert loaded.voices == {} and set(loaded.reasons.values()) == {"not-loaded"}


def test_limit_crossed_during_load_aborts_and_frees(rig, mini_library):
    low = 1 << 30
    state = {"drop": False}
    probe = FakeProbe(total=100 * GB, available=lambda n: low if state["drop"] else 90 * GB)
    r = rig(probe=probe)
    first = r.run(r.job(("Trompette 8",)))
    assert first.voices
    bank_ids = {a for a in r.engine._sources}

    class Gate(FakeNativeEngine):
        pass

    count = {"n": 0}
    original = r.engine.add_sample

    def counting(*args):
        result = original(*args)
        count["n"] += 1
        if count["n"] == 2:
            state["drop"] = True
        return result

    r.engine.add_sample = counting
    job = r.job(("Trompette 8", "Principal 8"))
    r.loader.submit(job)
    assert wait_for(lambda: r.finished(job.job_id) is not None
                    and any(isinstance(e, SamplesLoaded) and e.job_id == job.job_id for e in r.events))
    assert r.finished(job.job_id).status == "aborted"
    loaded = r.loaded(job.job_id)
    assert 1 in loaded.voices  # the previous job's voice keeps playing
    assert loaded.reasons[2] == "not-loaded"
    assert r.engine._sources == bank_ids
    r.engine.flush()
    assert r.engine.source_bytes == loaded.loaded_bytes


def test_user_cancel_frees_new_sources_and_keeps_old(rig):
    r = rig()
    r.run(r.job(("Trompette 8",)))
    kept = set(r.engine._sources)
    gate = threading.Event()
    original = r.engine.add_sample

    def gated(*args):
        gate.wait(5)
        return original(*args)

    r.engine.add_sample = gated
    job = r.job(("Trompette 8", "Principal 8"))
    r.loader.submit(job)
    assert wait_for(lambda: any(isinstance(p, LoadProgress) and p.phase == "samples"
                                and p.job == job.job_id for p in r.reports))
    r.loader.cancel()
    time.sleep(0.3)  # the coordinator polls every 50 ms and sees the flag while work is in flight
    gate.set()
    assert wait_for(lambda: r.finished(job.job_id) is not None)
    assert r.finished(job.job_id).status == "cancelled"
    assert wait_for(lambda: any(isinstance(e, SamplesLoaded) and e.job_id == job.job_id for e in r.events))
    assert r.engine._sources == kept


def test_new_job_supersedes_running_job_without_freeing_shared(rig):
    r = rig()
    gate = threading.Event()
    original = r.engine.add_sample

    def gated(*args):
        gate.wait(5)
        return original(*args)

    r.engine.add_sample = gated
    a = r.job(("Principal 8",))
    r.loader.submit(a)
    assert wait_for(lambda: any(isinstance(p, LoadProgress) and p.phase == "samples" for p in r.reports))
    b = r.job(("Principal 8", "Octave 4"))
    r.loader.submit(b)
    time.sleep(0.3)
    gate.set()
    assert wait_for(lambda: r.finished(b.job_id) is not None
                    and any(isinstance(e, SamplesLoaded) and e.job_id == b.job_id for e in r.events))
    assert r.finished(a.job_id) is None
    assert r.engine.named("remove_source") == []
    paths = [(x[0]["attack_path"], x[0]["attack_start"], x[0]["attack_end"]) for x in r.adds()]
    assert len(paths) == len(set(paths))


def test_missing_and_broken_library_voices_are_reported(rig, mini_library):
    lib = mini_library.library
    celeste = mini_library.refs["Voix celeste 8"]
    path = lib.root / celeste.rel_path
    data = __import__("json").loads(path.read_text("utf-8"))
    data["version"] = 99
    path.write_text(__import__("json").dumps(data), "utf-8")
    partial = mini_library.refs["Bourdon 16"]
    pv = lib.load_voice(partial.rel_path)
    first_attack = lib.audio_path(partial.rel_path, pv.keys[0].layers[0].attack.file)
    first_attack.unlink()
    gone = mini_library.refs["Trompette 8"]
    tv = lib.load_voice(gone.rel_path)
    for key in tv.keys:
        for layer in key.layers:
            lib.audio_path(gone.rel_path, layer.attack.file).unlink(missing_ok=True)
    r = rig()
    extra = {
        10: VoiceSample("unknown-id", "mini-front/nothing.voice"),
        11: VoiceSample(celeste.voice_id, celeste.rel_path),
        12: VoiceSample(partial.voice_id, partial.rel_path),
        13: VoiceSample(gone.voice_id, gone.rel_path),
    }
    loaded = r.run(r.job((), extra=extra))
    assert loaded.reasons[10] == "missing-voice"
    assert loaded.reasons[11] == "broken-voice"
    assert loaded.reasons[12] == "partial" and 12 in loaded.voices
    assert loaded.reasons[13] == "missing-audio" and 13 not in loaded.voices


def test_resolves_by_id_first_then_by_path(rig, mini_library):
    ref = mini_library.refs["Principal 8"]
    r = rig()
    extra = {1: VoiceSample(ref.voice_id, "mini-front/stale.voice"),
             2: VoiceSample("unknown", ref.rel_path)}
    loaded = r.run(r.job((), extra=extra))
    assert set(loaded.voices) == {1, 2}


def test_lock_failure_is_a_warning(rig):
    engine = FakeNativeEngine()
    engine.lock_code = 1453
    r = rig(engine=engine)
    loaded = r.run(r.job())
    assert not loaded.locked and "1453" in loaded.lock_warning
    assert r.finished(1).status == "ok"


def test_storage_bits_change_reloads_everything(rig):
    r = rig()
    r.run(r.job(bits=16))
    old = set(r.engine._sources)
    count = len(r.adds())
    r.run(r.job(bits=24))
    removed = {a[0] for a in r.engine.named("remove_source")}
    assert old <= removed
    assert len(r.adds()) == 2 * count
    assert all(a[0]["storage_bits"] == 24 for a in r.adds()[count:])


def test_add_sample_os_error_drops_the_layer_and_continues(rig, mini_library):
    r = rig()
    ref = mini_library.refs["Principal 8"]
    voice = mini_library.library.load_voice(ref.rel_path)
    bad = str(mini_library.library.audio_path(ref.rel_path, voice.keys[0].layers[0].attack.file))
    r.engine.fail_paths.add(bad)
    loaded = r.run(r.job())
    assert loaded.reasons[1] == "partial" and 1 in loaded.voices
    assert 36 not in loaded.voices[1].keys
    assert r.finished(1).status == "ok"


def test_memory_error_aborts_with_error(rig):
    r = rig()

    def boom(*args):
        raise MemoryError("no memory")

    r.engine.add_sample = boom
    job = r.job()
    r.loader.submit(job)
    assert wait_for(lambda: r.finished(job.job_id) is not None)
    assert r.finished(job.job_id).status == "error" and "no memory" in r.finished(job.job_id).message


def test_stop_joins_threads_quickly(rig):
    r = rig()
    gate = threading.Event()
    original = r.engine.add_sample
    r.engine.add_sample = lambda *args: (gate.wait(5), original(*args))[1]
    r.loader.submit(r.job())
    assert wait_for(lambda: any(isinstance(p, LoadProgress) and p.phase == "samples" for p in r.reports))
    start = time.monotonic()
    r.loader.stop()
    assert time.monotonic() - start < 2.0
    gate.set()


def test_loaded_layer_carries_retune_cents(rig, mini_library):
    import dataclasses

    ref = mini_library.refs["Principal 8"]
    voice = mini_library.library.load_voice(ref.rel_path)
    tuning = dataclasses.replace(voice.source_tuning, a4_hz=440.0, offsets_cents=(0.0,) * 12,
                                 source="measured")
    keys = []
    for entry in voice.keys:
        layers = entry.layers
        if entry.key == 37:
            layers = tuple(dataclasses.replace(l, pitch_hz=l.nominal_hz * 2 ** (-1.8 / 12))
                           for l in layers)
        keys.append(dataclasses.replace(entry, layers=layers))
    mini_library.library.save_voice(
        ref.rel_path, dataclasses.replace(voice, keys=tuple(keys), source_tuning=tuning))
    r = rig()
    loaded = r.run(r.job(("Principal 8",)))
    voice_loaded = next(iter(loaded.voices.values()))
    assert voice_loaded.keys[37][0].retune_cents == pytest.approx(180.0, abs=1e-6)
    assert voice_loaded.keys[36][0].retune_cents == 0.0


def test_each_source_is_counted_for_a_voice_that_uses_it(rig, mini_library):
    """The engine limits voices by the voice number of each source; a source
    shared with a removed voice moves to one that stays."""
    r = rig()
    ref = mini_library.refs["Principal 8"]
    shared = VoiceSample(ref.voice_id, ref.rel_path)
    r.run(r.job((), extra={5: shared, 9: shared}))
    assert {args[1] for args in r.adds()} == {5}
    r.run(r.job((), extra={9: shared}))
    (moves,) = r.engine.named("set_source_voices")[0]
    assert len(moves) == len(r.adds()) and {voice for _source, voice in moves} == {9}


def test_a_sample_shared_with_a_fixed_voice_counts_for_the_users_voice(rig, mini_library):
    """A fixed voice (256+) holds no place in the voice limit, so a sample a
    user's voice plays too must be that voice's, whatever the job's order."""
    ref = mini_library.refs["Principal 8"]
    shared = VoiceSample(ref.voice_id, ref.rel_path)
    r = rig()
    r.run(r.job((), extra={267: shared, 1: shared}))
    assert {args[1] for args in r.adds()} == {1}

    other = rig()
    other.run(other.job((), extra={267: shared}))
    assert {args[1] for args in other.adds()} == {267}
    other.run(other.job((), extra={267: shared, 1: shared}))
    (moves,) = other.engine.named("set_source_voices")[-1]
    assert moves and {voice for _source, voice in moves} == {1}
    other.run(other.job((), extra={267: shared}))
    (moves,) = other.engine.named("set_source_voices")[-1]
    assert moves and {voice for _source, voice in moves} == {267}
