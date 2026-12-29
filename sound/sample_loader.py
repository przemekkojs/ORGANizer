"""Background loading of samples into the engine (engine process only).

One coordinator thread plus a small worker pool. The loader owns the sample
bank (``SampleSpec`` -> engine source); a job is always the full desired set
of sampler voices, diffed against the bank. See ``docs/archive/plans/
2026-12-15-engine-4-sampler.md`` (Decisions) for the rules.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from sound.protocol import LoadFinished, LoadProgress, SamplerConfig, VoiceSample
from sound.sampler_voice import LoadedLayer, LoadedVoice
from sound.samples import SampleSpec, VoicePlan, plan_voice
from sound.section_core import is_fixed
from voicelib.library import Library
from voicelib.voicefile import VoiceFormatError

LOAD_THREADS = 4
MAX_IN_FLIGHT = 8
PROGRESS_INTERVAL = 0.1
MEMORY_CHECK_INTERVAL = 0.05
FREE_WAIT_S = 3.0
_GIB = 1024 ** 3


class MemoryProbe(Protocol):
    def total(self) -> int: ...
    def available(self) -> int: ...


class PsutilProbe:
    def __init__(self) -> None:
        import psutil
        self._psutil = psutil

    def total(self) -> int:
        return int(self._psutil.virtual_memory().total)

    def available(self) -> int:
        return int(self._psutil.virtual_memory().available)


@dataclass(frozen=True)
class LoadJob:
    job_id: int
    voices: dict[int, VoiceSample]  # the full desired set
    config: SamplerConfig


@dataclass(frozen=True)
class SamplesLoaded:
    """Loader -> core (engine-internal event, not part of the protocol)."""
    job_id: int
    voices: dict[int, LoadedVoice]
    reasons: dict[int, str]
    loaded_bytes: int
    locked: bool
    lock_warning: str | None


@dataclass
class BankEntry:
    source_id: int
    bytes: int
    locked: bool
    voice: int  # the engine counts the source for this voice


class SampleLoader:
    def __init__(self, engine, events: Callable[[object], None], report: Callable[[object], None],
                 probe: MemoryProbe | None = None, threads: int = LOAD_THREADS,
                 library_factory: Callable[[Path], Library] = Library) -> None:
        self._engine = engine
        self._events = events
        self._report = report
        self._probe = probe
        self._factory = library_factory
        self._pool = ThreadPoolExecutor(max_workers=max(1, threads), thread_name_prefix="sample-load")
        self._cond = threading.Condition()
        self._pending: LoadJob | None = None
        self._running = False
        self._cancel = threading.Event()
        self._stop = False
        self._bank: dict[SampleSpec, BankEntry] = {}
        self._lock_warning: str | None = None
        self._thread = threading.Thread(target=self._run, name="sample-loader", daemon=True)
        self._thread.start()

    # --- control (any thread) -------------------------------------------------
    def submit(self, job: LoadJob) -> None:
        with self._cond:
            self._pending = job
            self._cond.notify_all()

    def cancel(self) -> None:
        with self._cond:
            if self._running:
                self._cancel.set()

    def stop(self, timeout: float = 2.0) -> None:
        with self._cond:
            self._stop = True
            self._cancel.set()
            self._pending = None
            self._cond.notify_all()
        self._thread.join(timeout)
        self._pool.shutdown(wait=False, cancel_futures=True)

    # --- coordinator ----------------------------------------------------------
    def _run(self) -> None:
        while True:
            with self._cond:
                while self._pending is None and not self._stop:
                    self._cond.wait()
                if self._stop:
                    return
                job, self._pending = self._pending, None
                self._cancel.clear()
                self._running = True
            try:
                self._execute(job)
            except Exception as exc:  # never let the thread die silently
                self._report(LoadFinished(job.job_id, "error", f"Loading failed: {exc}"))
            finally:
                with self._cond:
                    self._running = False

    def _superseded(self) -> bool:
        with self._cond:
            return self._pending is not None

    def _interrupted(self) -> bool:
        return self._cancel.is_set() or self._stop

    def _probe_obj(self) -> MemoryProbe:
        if self._probe is None:
            self._probe = PsutilProbe()
        return self._probe

    def _execute(self, job: LoadJob) -> None:
        config = job.config
        progress = _Progress(self._report, job.job_id)

        # 1. Resolve
        plans, reasons, ok = self._resolve(job, progress)
        if not ok:
            self._finish_aborted(job, plans, reasons, "cancelled", "")
            return
        # -> the voice it counts for: the lowest id, so a user's voice before a
        # fixed one (256+), which holds no place in the engine's voice limit.
        needed: dict[SampleSpec, int] = {}
        for voice_id, plan in sorted(plans.items()):
            for layers in plan.keys.values():
                for layer in layers:
                    needed.setdefault(layer.spec, voice_id)
                    for extra in (layer.tremmed, layer.off):
                        if extra is not None:
                            needed.setdefault(extra, voice_id)

        # 2. Free what no plan needs, then wait for the memory to come back.
        progress.send("free", 0, 0, 0, 0, force=True)
        for spec in [s for s in self._bank if s not in needed]:
            self._engine.remove_source(self._bank.pop(spec).source_id)
        if not self._bank:
            self._lock_warning = None
        # A source kept for another voice must not count for one that is gone.
        moved = [s for s, entry in self._bank.items()
                 if entry.voice != needed[s]
                 and (entry.voice not in job.voices or is_fixed(entry.voice))]
        if moved:
            self._engine.set_source_voices(
                [(self._bank[s].source_id, needed[s]) for s in moved])
            for spec in moved:
                self._bank[spec].voice = needed[spec]
        deadline = time.monotonic() + FREE_WAIT_S
        while (self._engine.stats().source_bytes > self._bank_bytes()
               and time.monotonic() < deadline and not self._interrupted()):
            self._engine.flush()
            time.sleep(0.02)

        # 3. Estimate
        new_specs = [s for s in needed if s not in self._bank]
        estimate = sum(s.estimated_bytes() for s in new_specs)
        probe = self._probe_obj()
        total = probe.total()
        limit = total * config.memory_limit_percent / 100
        if new_specs:
            used = total - probe.available()
            if used + estimate > limit:
                room = max(0.0, limit - used)
                message = (f"Not loaded: these samples need {estimate / _GIB:.1f} GB, but only "
                           f"{room / _GIB:.1f} GB fit under the {config.memory_limit_percent} % RAM limit.")
                self._finish_aborted(job, plans, reasons, "refused", message)
                return

        # 4. Load
        status, message, failed, job_new = self._load(job, new_specs, needed, estimate, limit, progress)

        # 5. Stop paths
        if status == "superseded":
            return
        if status != "ok":
            for spec in job_new:
                entry = self._bank.pop(spec, None)
                if entry is not None:
                    self._engine.remove_source(entry.source_id)
            if not self._bank:
                self._lock_warning = None
            self._finish_aborted(job, plans, reasons, status, message)
            return
        self._install(job, plans, reasons, failed)
        self._report(LoadFinished(job.job_id, "ok", ""))

    def _bank_bytes(self) -> int:
        return sum(e.bytes for e in self._bank.values())

    def _resolve(self, job: LoadJob, progress: "_Progress"):
        config = job.config
        plans: dict[int, VoicePlan] = {}
        reasons: dict[int, str] = {}
        by_id: dict = {}
        by_path: dict = {}
        broken: set[str] = set()
        library = None
        if config.library_root:
            library = self._factory(Path(config.library_root))
            refs, broken_list = library.voices()
            by_id = {r.voice_id: r for r in refs}
            by_path = {r.rel_path: r for r in refs}
            broken = {path for path, _ in broken_list}
        total = len(job.voices)
        progress.send("headers", 0, total, 0, 0, force=True)
        for done, (voice_id, sample) in enumerate(job.voices.items(), 1):
            if self._interrupted():
                return plans, reasons, False
            if self._superseded():
                pass  # finish resolving; the newer job replaces this one at the next stop point
            ref = by_id.get(sample.library_voice_id) or by_path.get(sample.rel_path)
            if library is None:
                reasons[voice_id] = "missing-voice"
            elif ref is None:
                reasons[voice_id] = "broken-voice" if sample.rel_path in broken else "missing-voice"
            else:
                try:
                    voice = library.load_voice(ref.rel_path)
                    plan = plan_voice(voice, ref.rel_path, library, config.sample_bits,
                                      noise_role=sample.noise_role)
                except (VoiceFormatError, OSError):
                    reasons[voice_id] = "broken-voice"
                else:
                    plans[voice_id] = plan
                    if plan.problem == "missing-audio":
                        reasons[voice_id] = "missing-audio"
                    elif plan.problem:
                        reasons[voice_id] = plan.problem
            progress.send("headers", done, total, 0, 0)
        return plans, reasons, True

    def _load(self, job, new_specs, voices, estimate, limit, progress):
        total = len(new_specs)
        status, message = "ok", ""
        failed: set[SampleSpec] = set()
        job_new: list[SampleSpec] = []
        in_flight: dict[Future, SampleSpec] = {}
        queue = list(new_specs)
        done = bytes_done = 0
        last_check = 0.0
        progress.send("samples", 0, total, 0, estimate, force=True)

        def collect(future: Future, spec: SampleSpec) -> None:
            nonlocal done, bytes_done, status, message
            try:
                source_id, size, locked, code = future.result()
            except MemoryError as exc:
                if status == "ok":
                    status, message = "error", f"Loading failed: {exc}"
                return
            except (OSError, ValueError):
                failed.add(spec)
                done += 1
                return
            except Exception as exc:
                if status == "ok":
                    status, message = "error", f"Loading failed: {exc}"
                return
            self._bank[spec] = BankEntry(source_id, size, locked, voices[spec])
            job_new.append(spec)
            done += 1
            bytes_done += size
            if not locked and code and self._lock_warning is None:
                self._lock_warning = (f"Samples are not locked in RAM (Windows error {code}); "
                                      "Windows may page them out, which can cause dropouts.")

        while (queue or in_flight) and status == "ok":
            if self._cancel.is_set() or self._stop:
                status = "cancelled"
                break
            if self._superseded():
                status = "superseded"
                break
            while queue and len(in_flight) < MAX_IN_FLIGHT:
                spec = queue.pop(0)
                in_flight[self._pool.submit(
                    self._engine.add_sample, spec.to_native(True), voices[spec])] = spec
            finished, _ = wait(list(in_flight), timeout=MEMORY_CHECK_INTERVAL, return_when=FIRST_COMPLETED)
            for future in finished:
                collect(future, in_flight.pop(future))
            progress.send("samples", done, total, bytes_done, estimate)
            now = time.monotonic()
            if status == "ok" and now - last_check >= MEMORY_CHECK_INTERVAL:
                last_check = now
                probe = self._probe_obj()
                if probe.total() - probe.available() > limit:
                    status = "aborted"
                    message = (f"Loading stopped: system RAM use passed the "
                               f"{job.config.memory_limit_percent} % limit. The samples loaded by this "
                               "attempt were freed.")
        # In-flight work finishes (and is kept or freed with the rest) unless we are stopping.
        while in_flight and not self._stop:
            finished, _ = wait(list(in_flight), timeout=0.05, return_when=FIRST_COMPLETED)
            for future in finished:
                collect(future, in_flight.pop(future))
        if status == "ok":
            progress.send("samples", done, total, bytes_done, estimate, force=True)
        return status, message, failed, job_new

    def _finish_aborted(self, job, plans, reasons, status: str, message: str) -> None:
        self._report(LoadFinished(job.job_id, status, message))
        self._install(job, plans, reasons, set(), unloaded="not-loaded")

    def _install(self, job, plans, reasons, failed, unloaded: str = "not-loaded") -> None:
        voices: dict[int, LoadedVoice] = {}
        out = dict(reasons)
        for voice_id, plan in plans.items():
            keys: dict[int, tuple[LoadedLayer, ...]] = {}
            unmet = dropped = False
            for key, layers in plan.keys.items():
                kept = []
                for layer in layers:
                    if layer.spec in failed:
                        dropped = True
                    elif layer.spec not in self._bank:
                        unmet = True
                    else:
                        tremmed = self._bank.get(layer.tremmed) if layer.tremmed else None
                        if layer.tremmed is not None and tremmed is None:
                            dropped = True  # the pipe plays, its recording does not
                        off = self._bank.get(layer.off) if layer.off else None
                        if layer.off is not None and off is None:
                            dropped = True
                        kept.append(LoadedLayer(self._bank[layer.spec].source_id, layer.file_rate,
                                                layer.sounding_note, layer.gain_db,
                                                layer.retune_cents,
                                                tremmed.source_id if tremmed else None,
                                                layer.tremmed_rate,
                                                off.source_id if off else None,
                                                layer.off_rate))
                if kept:
                    keys[key] = tuple(kept)
            if unmet:
                out[voice_id] = unloaded
                continue
            if not keys:
                out[voice_id] = "missing-audio"
                continue
            voices[voice_id] = LoadedVoice(keys, plan.source_tuning)
            if dropped:
                out[voice_id] = "partial"
        self._events(SamplesLoaded(
            job.job_id, voices, out, self._bank_bytes(),
            all(e.locked for e in self._bank.values()),
            self._lock_warning if self._bank else None))


class _Progress:
    def __init__(self, report: Callable[[object], None], job_id: int) -> None:
        self._report = report
        self._job = job_id
        self._last = 0.0

    def send(self, phase: str, done: int, total: int, bytes_done: int, bytes_total: int,
             force: bool = False) -> None:
        now = time.monotonic()
        if force or now - self._last >= PROGRESS_INTERVAL:
            self._last = now
            self._report(LoadProgress(self._job, phase, done, total, bytes_done, bytes_total))
