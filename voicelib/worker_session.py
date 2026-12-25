"""The import worker's request loop (runs in the spawned process; also testable in a thread).

A reader thread receives every message: Cancel cancels the running job at once,
Shutdown / EOF cancels it and stops. The main thread runs requests one at a time and is
the only writer to the outbox. Every request gets exactly one final reply.
"""
import threading
import time
import zipfile
from collections import deque
from collections.abc import Callable
from pathlib import Path

from voicelib.archives.extract import sweep_extraction_roots
from voicelib.archives.safety import ArchiveError
from voicelib.archives.source import ArchiveSource
from voicelib.importer import InsufficientSpace, run_import
from voicelib.library import Library
from voicelib.odf.reader import DefinitionError
from voicelib.preview import ImportPreview, build_preview
from voicelib.progress import CancelToken, ImportCancelled, Progress, ProgressFn
from voicelib.source import SampleSetSource, scan_installation
from voicelib.worker_protocol import (
    BuildPreview, Cancel, Cancelled, CompassDone, CompassJob, Failed, ImportDone, ImportedVoice, OpenSource,
    PreviewReady, ProgressReport, Recompute, ReportSummary, RunImport, Shutdown,
    SourceOpened, TotalsReady, summarize)

CompassHook = Callable[[Library, ReportSummary, frozenset, ProgressFn, CancelToken],
                       ReportSummary]
_PROGRESS_INTERVAL_S = 0.1
_GIB = 2 ** 30


def _extension_ram(preview: ImportPreview, extend: frozenset) -> tuple[int, int]:
    """RAM of the generated pipes: the voice's mean cost per key times its missing keys.

    The preview keeps no per-key ranges, so this is an estimate; a shifted pipe lasts
    as long as its source.
    """
    from voicelib.compass.targets import missing_top_keys

    total16 = total24 = 0
    for voice in preview.voices:
        if (not voice.selected or voice.stop_id not in extend or not voice.keys
                or voice.noise_role):
            continue
        missing = len(missing_top_keys(voice.keys, (voice.keys[0], voice.keys[-1])))
        total16 += voice.bytes_16 * missing // len(voice.keys)
        total24 += voice.bytes_24 * missing // len(voice.keys)
    return total16, total24


class WorkerSession:
    def __init__(self, inbox, outbox, *, compass_hook: CompassHook | None = None) -> None:
        self._inbox = inbox
        self._outbox = outbox
        self._compass_hook = compass_hook
        self._cond = threading.Condition()
        self._queue: deque = deque()
        self._stopping = False
        self._current: tuple[int, CancelToken] | None = None
        self._cancelled_ids: set[int] = set()
        self._source: SampleSetSource | None = None
        self._archive_source: ArchiveSource | None = None
        self._preview: ImportPreview | None = None
        self._last_progress = (None, 0.0)
        # test-only: called with every progress report before rate limiting
        self.progress_hook: Callable[[Progress], None] | None = None

    # -- reader thread -------------------------------------------------

    def _read_loop(self) -> None:
        while True:
            try:
                message = self._inbox.recv()
            except (EOFError, OSError):
                message = Shutdown()
            with self._cond:
                if isinstance(message, Cancel):
                    self._cancel(message.request_id)
                elif isinstance(message, Shutdown):
                    self._stopping = True
                    if self._current is not None:
                        self._current[1].cancel()
                    self._cond.notify_all()
                    return
                else:
                    self._queue.append(message)
                    self._cond.notify_all()

    def _cancel(self, request_id: int) -> None:
        if self._current is not None and self._current[0] == request_id:
            self._current[1].cancel()
        elif any(getattr(m, "request_id", None) == request_id for m in self._queue):
            self._cancelled_ids.add(request_id)

    # -- main thread ---------------------------------------------------

    def serve(self) -> None:
        try:
            sweep_extraction_roots()  # leftovers of a worker that crashed or was killed
        except OSError:
            pass
        try:
            self._serve()
        finally:
            self._close_archive_source()

    def _close_archive_source(self) -> None:
        source, self._archive_source = self._archive_source, None
        if source is not None:
            source.close()

    def _serve(self) -> None:
        threading.Thread(target=self._read_loop, name="import-reader", daemon=True).start()
        while True:
            with self._cond:
                while not self._queue and not self._stopping:
                    self._cond.wait()
                if self._stopping:
                    return
                request = self._queue.popleft()
                rid = request.request_id
                superseded = rid in self._cancelled_ids or any(
                    type(m) is type(request) and m.request_id > rid for m in self._queue)
                self._cancelled_ids.discard(rid)
                token = CancelToken()
                self._current = (rid, token)
            try:
                if superseded or token.cancelled:
                    reply = Cancelled(rid)
                else:
                    reply = self._handle(request, token)
            except ImportCancelled:
                reply = Cancelled(rid)
            except InsufficientSpace as exc:
                reply = Failed(rid, "space",
                               f"Not enough disk space: {exc.needed / _GIB:.1f} GB needed, "
                               f"{exc.free / _GIB:.1f} GB free.")
            except (ArchiveError, zipfile.BadZipFile) as exc:
                reply = Failed(rid, "source", str(exc) or type(exc).__name__)
            except DefinitionError as exc:
                reply = Failed(rid, "source", str(exc))
            except Exception as exc:  # noqa: BLE001 - every request gets one reply
                reply = Failed(rid, "error", f"{type(exc).__name__}: {exc}")
            finally:
                with self._cond:
                    self._current = None
            if not self._send(reply):
                return

    def _send(self, message) -> bool:
        try:
            self._outbox.send(message)
            return True
        except (OSError, EOFError, ValueError):
            return False  # the app is gone

    def _progress_fn(self, rid: int) -> ProgressFn:
        def report(progress: Progress) -> None:
            if self.progress_hook is not None:
                self.progress_hook(progress)
            phase, last = self._last_progress
            now = time.monotonic()
            step = (progress.phase, progress.item)
            if step == phase and now - last < _PROGRESS_INTERVAL_S:
                return
            self._last_progress = (step, now)
            self._send(ProgressReport(rid, progress))
        return report

    def _handle(self, request, token: CancelToken):
        rid = request.request_id
        if isinstance(request, OpenSource):
            return self._open(request, token)
        if isinstance(request, BuildPreview):
            if self._source is None:
                return Failed(rid, "source", "No source is open.")
            self._last_progress = (None, 0.0)
            archive_problems = []
            if self._archive_source is not None:
                archive_problems = self._archive_source.prepare(
                    Path(request.definition), request.perspective, self._progress_fn(rid),
                    token)
            preview = build_preview(
                self._source, Path(request.definition), perspective=request.perspective,
                progress=self._progress_fn(rid), cancel=token)
            preview.problems.extend(archive_problems)
            self._preview = preview
            existing = Library(Path(request.library_root)).imports_of(
                preview.organ_id, preview.perspective)
            return PreviewReady(rid, summarize(preview, existing))
        if isinstance(request, Recompute):
            if self._preview is None:
                return Failed(rid, "error", "No preview")
            for voice in self._preview.voices:
                voice.selected = voice.stop_id in request.selected
            self._preview.recompute_totals(request.multiple_releases, request.tremmed)
            p = self._preview
            ext16, ext24 = _extension_ram(p, request.extend)
            return TotalsReady(rid, p.disk_bytes_selected, p.ram_16_selected,
                               p.ram_24_selected, ext16, ext24)
        if isinstance(request, CompassJob):
            return self._compass_job(request, token)
        if isinstance(request, RunImport):
            return self._import(request, token)
        return Failed(rid, "error", f"Unknown request: {type(request).__name__}")

    def _compass_job(self, request: CompassJob, token: CancelToken):
        from voicelib.compass.extend import extend_voice, numbered, remove_extension

        rid = request.request_id
        library = Library(Path(request.library_root))
        self._last_progress = (None, 0.0)
        progress = self._progress_fn(rid)
        notes, changed = [], []
        extensions = sum(extend for _rel_path, extend in request.items)
        index = 0
        for rel_path, extend in request.items:
            token.check()
            try:
                if extend:
                    index += 1
                    result = extend_voice(library, rel_path, cancel=token,
                                          progress=numbered(progress, index, extensions))
                    done = True
                    if result.notes:
                        notes.append(f"{rel_path}: " + "; ".join(result.notes))
                else:
                    done = remove_extension(library, rel_path)
                if done:
                    changed.append(library.load_voice(rel_path).voice_id)
            except ImportCancelled:
                raise
            except Exception as error:  # noqa: BLE001 - one voice must not stop the rest
                notes.append(f"{rel_path}: {type(error).__name__}: {error}")
        return CompassDone(rid, tuple(notes), tuple(changed))

    def _open(self, request: OpenSource, token: CancelToken):
        spec = request.spec
        self._close_archive_source()
        self._source = self._preview = None
        if spec.kind == "archives":
            return self._open_archives(request, token)
        root = Path(spec.root) if spec.root else None
        if root is None or not root.is_dir():
            return Failed(request.request_id, "source", f"Folder not found: {spec.root}")
        source = SampleSetSource.installed(root)
        if not source.definition_dirs[0].is_dir():
            return Failed(request.request_id, "source",
                          "This folder has no OrganDefinitions folder.")
        entries = scan_installation(source)
        self._source = source
        return SourceOpened(request.request_id, tuple(entries))

    def _open_archives(self, request: OpenSource, token: CancelToken):
        spec = request.spec
        archives = [Path(a) for a in spec.archives]
        missing = [a for a in archives if not a.is_file()]
        if not archives or missing:
            return Failed(request.request_id, "source",
                          f"File not found: {missing[0]}" if missing else "No archive chosen.")
        root = Path(spec.root) if spec.root else None
        installed = root if root is not None and root.is_dir() else None
        self._last_progress = (None, 0.0)
        source = ArchiveSource(archives, installed_root=installed)
        try:
            entries = source.open(self._progress_fn(request.request_id), token)
        except BaseException:
            source.close()
            raise
        self._archive_source = source
        self._source = source.sample_set_source()
        return SourceOpened(request.request_id, tuple(entries))

    def _import(self, request: RunImport, token: CancelToken):
        rid = request.request_id
        if self._preview is None:
            return Failed(rid, "error", "No preview")
        preview = self._preview
        for voice in preview.voices:
            voice.selected = voice.stop_id in request.choices.selected_stop_ids
        preview.recompute_totals()
        library = Library(Path(request.library_root))
        self._last_progress = (None, 0.0)
        progress = self._progress_fn(rid)
        report = run_import(preview, request.choices, library, progress=progress,
                            cancel=token)
        voices = []
        for ref in report.voices:
            stop_id = library.load_voice(ref.rel_path).source.stop_id
            voices.append(ImportedVoice(stop_id, ref.voice_id, ref.rel_path, ref.name,
                                        ref.voice_type, ref.footage, ref.anches))
        summary = ReportSummary(
            report.folder, tuple(voices), report.copied_files, report.copied_bytes,
            tuple(report.skipped), report.measured_layers, report.tuning, report.replaced)
        if request.extend_compass and self._compass_hook is not None:
            summary = self._compass_hook(library, summary, request.extend_compass,
                                         progress, token)
        return ImportDone(rid, summary)
