import multiprocessing
import threading
import time

import pytest

from tests.voicelib.builders import make_mini_set
from voicelib import importer
from voicelib.importer import ImportChoices, InsufficientSpace
from voicelib.library import Library
from voicelib.worker_protocol import (
    BuildPreview, Cancel, Cancelled, CompassDone, CompassJob, Failed, ImportDone, ImportSourceSpec, OpenSource,
    PreviewReady, ProgressReport, Recompute, RunImport, Shutdown, SourceOpened,
    TotalsReady)
from voicelib.worker_session import WorkerSession


@pytest.fixture(autouse=True)
def _no_rename_delay(monkeypatch):
    monkeypatch.setattr(importer, "_RENAME_DELAY", 0)


class Harness:
    def __init__(self, **kwargs):
        # app -> worker
        self.worker_in, self.app_out = multiprocessing.Pipe(duplex=False)
        # worker -> app
        self.app_in, self.worker_out = multiprocessing.Pipe(duplex=False)
        self.session = WorkerSession(self.worker_in, self.worker_out, **kwargs)
        self.thread = threading.Thread(target=self.session.serve, daemon=True)
        self.thread.start()

    def send(self, message):
        self.app_out.send(message)

    def until_final(self, rid, timeout=20.0):
        """All messages up to the final reply of request ``rid``."""
        got = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.app_in.poll(0.05):
                message = self.app_in.recv()
                got.append(message)
                if message.request_id == rid and not isinstance(message, ProgressReport):
                    return got
        raise AssertionError(f"no final reply for {rid}: {got}")

    def stop(self):
        try:
            self.send(Shutdown())
        except OSError:
            pass
        self.thread.join(5)
        assert not self.thread.is_alive()


@pytest.fixture
def harness():
    made = []

    def make(**kwargs):
        h = Harness(**kwargs)
        made.append(h)
        return h

    yield make
    for h in made:
        h.stop()


def open_and_preview(h, mini, tmp_library, rid=1):
    h.send(OpenSource(rid, ImportSourceSpec("installed", str(mini.root))))
    opened = h.until_final(rid)[-1]
    assert isinstance(opened, SourceOpened)
    h.send(BuildPreview(rid + 1, str(mini.definition), None, str(tmp_library.root)))
    return opened, h.until_final(rid + 1)


def test_open_preview_import_round_trip(harness, mini_set, tmp_library):
    h = harness()
    opened, got = open_and_preview(h, mini_set, tmp_library)
    assert opened.entries[0].organ == "Mini"
    ready = got[-1]
    assert isinstance(ready, PreviewReady)
    assert any(isinstance(m, ProgressReport) for m in got)
    summary = ready.summary
    assert summary.perspective == "front"
    blower = next(v for v in summary.voices if v.name.startswith("Blower"))
    assert not blower.selected
    selected = frozenset(v.stop_id for v in summary.voices if v.selected)
    h.send(RunImport(3, ImportChoices(selected), str(tmp_library.root), frozenset()))
    done = h.until_final(3)[-1]
    assert isinstance(done, ImportDone)
    assert {v.stop_id for v in done.report.voices} == selected
    assert tmp_library.find_voice(done.report.voices[0].library_voice_id) is not None


def test_recompute_changes_totals(harness, mini_set, tmp_library):
    h = harness()
    _, got = open_and_preview(h, mini_set, tmp_library)
    summary = got[-1].summary
    principal = next(v for v in summary.voices if v.name.startswith("Principal"))
    kept = frozenset(v.stop_id for v in summary.voices if v.selected) - {principal.stop_id}
    h.send(Recompute(3, kept))
    totals = h.until_final(3)[-1]
    assert isinstance(totals, TotalsReady)
    assert totals.ram_16 < summary.ram_16


def test_cancel_during_copy_replies_cancelled_and_leaves_library_unchanged(
        harness, mini_set, tmp_library):
    h = harness()
    _, got = open_and_preview(h, mini_set, tmp_library)
    selected = frozenset(v.stop_id for v in got[-1].summary.voices if v.selected)
    seen = []

    def hook(progress):
        if progress.phase == "copy":
            seen.append(progress)
            if len(seen) == 2:
                h.send(Cancel(3))
                deadline = time.monotonic() + 3
                while not h.session._current[1].cancelled and time.monotonic() < deadline:
                    time.sleep(0.005)

    h.session.progress_hook = hook
    h.send(RunImport(3, ImportChoices(selected), str(tmp_library.root), frozenset()))
    final = h.until_final(3)[-1]
    assert isinstance(final, Cancelled)
    assert list(tmp_library.root.iterdir()) == []


def test_cancel_for_another_request_is_ignored(harness, mini_set, tmp_library):
    h = harness()
    h.send(Cancel(99))
    _, got = open_and_preview(h, mini_set, tmp_library)
    assert isinstance(got[-1], PreviewReady)


def test_superseded_preview_is_answered_cancelled(harness, mini_set, tmp_library):
    h = harness()
    h.send(OpenSource(1, ImportSourceSpec("installed", str(mini_set.root))))
    h.until_final(1)
    queued = []

    def hook(_progress):  # request 2 is running: queue 3 and 4 behind it
        if not queued:
            queued.append(True)
            for rid in (3, 4):
                h.send(BuildPreview(rid, str(mini_set.definition), None,
                                    str(tmp_library.root)))
            deadline = time.monotonic() + 3
            while len(h.session._queue) < 2 and time.monotonic() < deadline:
                time.sleep(0.005)

    h.session.progress_hook = hook
    h.send(BuildPreview(2, str(mini_set.definition), None, str(tmp_library.root)))
    assert isinstance(h.until_final(2)[-1], PreviewReady)
    assert isinstance(h.until_final(3)[-1], Cancelled)
    assert isinstance(h.until_final(4)[-1], PreviewReady)


def test_insufficient_space_is_a_space_failure(harness, mini_set, tmp_library, monkeypatch):
    h = harness()
    _, got = open_and_preview(h, mini_set, tmp_library)
    selected = frozenset(v.stop_id for v in got[-1].summary.voices if v.selected)

    def full(*_args):
        raise InsufficientSpace(3 * 2 ** 30, 2 ** 30)

    monkeypatch.setattr(importer, "_check_space", full)
    h.send(RunImport(3, ImportChoices(selected), str(tmp_library.root), frozenset()))
    failed = h.until_final(3)[-1]
    assert failed == Failed(3, "space", "Not enough disk space: 3.0 GB needed, 1.0 GB free.")


def test_exception_is_a_failure_with_its_type(harness, mini_set, tmp_library, monkeypatch):
    import voicelib.worker_session as ws

    def boom(*_a, **_k):
        raise KeyError("x")

    monkeypatch.setattr(ws, "build_preview", boom)
    h = harness()
    h.send(OpenSource(1, ImportSourceSpec("installed", str(mini_set.root))))
    h.until_final(1)
    h.send(BuildPreview(2, str(mini_set.definition), None, str(tmp_library.root)))
    failed = h.until_final(2)[-1]
    assert failed.kind == "error" and failed.message.startswith("KeyError")


def test_missing_source_is_a_source_failure(harness, tmp_path):
    h = harness()
    h.send(OpenSource(1, ImportSourceSpec("installed", str(tmp_path / "nope"))))
    assert h.until_final(1)[-1].kind == "source"


def test_eof_ends_the_session(harness):
    h = harness()
    h.app_out.close()
    h.thread.join(2)
    assert not h.thread.is_alive()


def test_import_without_a_preview_fails(harness, tmp_library):
    h = harness()
    h.send(RunImport(1, ImportChoices(frozenset({1})), str(tmp_library.root), frozenset()))
    assert h.until_final(1)[-1] == Failed(1, "error", "No preview")


def test_compass_hook_runs_only_for_a_non_empty_selection(harness, mini_set, tmp_library):
    calls = []

    def hook(library, report, stops, progress, token):
        calls.append(stops)
        return report

    h = harness(compass_hook=hook)
    _, got = open_and_preview(h, mini_set, tmp_library)
    selected = frozenset(v.stop_id for v in got[-1].summary.voices if v.selected)
    h.send(RunImport(3, ImportChoices(selected), str(tmp_library.root), frozenset()))
    assert isinstance(h.until_final(3)[-1], ImportDone)
    assert calls == []
    h.send(RunImport(4, ImportChoices(selected, mode="new"), str(tmp_library.root),
                     frozenset(list(selected)[:1])))
    assert isinstance(h.until_final(4)[-1], ImportDone)
    assert len(calls) == 1


def _principal(summary):
    return next(v for v in summary.voices if v.name.startswith("Principal"))


def test_import_with_extension_adds_keys(harness, mini_set_short, tmp_library):
    from voicelib.compass.extend import worker_hook

    h = harness(compass_hook=worker_hook)
    _, got = open_and_preview(h, mini_set_short, tmp_library)
    summary = got[-1].summary
    principal = _principal(summary)
    assert principal.compass == (36, 89)
    h.send(RunImport(3, ImportChoices(frozenset({principal.stop_id})),
                     str(tmp_library.root), frozenset({principal.stop_id})))
    messages = h.until_final(3)
    done = messages[-1]
    assert isinstance(done, ImportDone)
    voice = tmp_library.load_voice(done.report.voices[0].rel_path)
    assert [k.key for k in voice.keys][-7:] == list(range(90, 97))
    assert any(m.progress.phase == "extend" for m in messages
               if isinstance(m, ProgressReport))


def test_compass_job_extends_and_removes(harness, mini_set_short, tmp_library):
    h = harness()
    _, got = open_and_preview(h, mini_set_short, tmp_library)
    principal = _principal(got[-1].summary)
    h.send(RunImport(3, ImportChoices(frozenset({principal.stop_id})),
                     str(tmp_library.root), frozenset()))
    rel_path = h.until_final(3)[-1].report.voices[0].rel_path
    before = tmp_library.load_voice(rel_path)
    assert before.keys[-1].key == 89
    h.send(CompassJob(4, str(tmp_library.root), ((rel_path, True),)))
    done = h.until_final(4)[-1]
    assert isinstance(done, CompassDone) and done.changed == (before.voice_id,)
    assert tmp_library.load_voice(rel_path).keys[-1].key == 96
    h.send(CompassJob(5, str(tmp_library.root), ((rel_path, False),)))
    done = h.until_final(5)[-1]
    assert done.changed == (before.voice_id,)
    assert tmp_library.load_voice(rel_path).keys[-1].key == 89
    h.send(CompassJob(6, str(tmp_library.root), ((rel_path, False),)))
    assert h.until_final(6)[-1].changed == ()


def test_recompute_reports_extension_ram(harness, mini_set_short, tmp_library):
    h = harness()
    _, got = open_and_preview(h, mini_set_short, tmp_library)
    summary = got[-1].summary
    principal = _principal(summary)
    selected = frozenset(v.stop_id for v in summary.voices if v.selected)
    h.send(Recompute(3, selected))
    assert h.until_final(3)[-1].extension_ram_24 == 0
    h.send(Recompute(4, selected, frozenset({principal.stop_id})))
    totals = h.until_final(4)[-1]
    assert totals.extension_ram_16 > 0 and totals.extension_ram_24 > totals.extension_ram_16


def test_extension_progress_names_the_voice_and_its_place(
        harness, mini_set_short, tmp_library):
    from voicelib.compass.extend import worker_hook

    h = harness(compass_hook=worker_hook)
    _, got = open_and_preview(h, mini_set_short, tmp_library)
    principal = _principal(got[-1].summary)
    stops = frozenset({principal.stop_id})
    h.send(RunImport(3, ImportChoices(stops), str(tmp_library.root), stops))
    messages = h.until_final(3)
    rel_path = messages[-1].report.voices[0].rel_path
    name = tmp_library.load_voice(rel_path).name
    h.send(CompassJob(4, str(tmp_library.root), ((rel_path, True),)))
    for run in (messages, h.until_final(4)):
        steps = [m.progress for m in run
                 if isinstance(m, ProgressReport) and m.progress.phase == "extend"]
        assert steps and {(p.item, p.items, p.name) for p in steps} == {(1, 1, name)}


# -- zip archives (plan 9) ---------------------------------------------------

def _zips(mini, tmp_path, split=False):
    from tests.voicelib.archive_fixtures import zip_mini_set
    return tuple(str(p) for p in zip_mini_set(mini.root, tmp_path / "zips", split=split))


def _open_archives(h, archives, rid=1):
    h.send(OpenSource(rid, ImportSourceSpec("archives", None, archives)))
    return h.until_final(rid)


def test_worker_start_sweeps_leftovers(harness, tmp_path):
    from voicelib.archives.extract import new_extraction_root, temp_base
    root = new_extraction_root()
    (root / "x.wav").write_bytes(b"1")
    root.with_name(root.name + ".owner").write_text("999999999")
    harness()
    deadline = time.monotonic() + 5
    while root.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not root.exists() and not list(temp_base().glob("*.owner"))


def test_archive_source_round_trip_through_the_worker(harness, mini_set, tmp_library, tmp_path):
    h = harness()
    got = _open_archives(h, _zips(mini_set, tmp_path, split=True))
    assert isinstance(got[-1], SourceOpened) and got[-1].entries[0].organ == "Mini"
    assert any(isinstance(m, ProgressReport) and m.progress.phase == "list" for m in got)
    h.send(BuildPreview(2, str(got[-1].entries[0].path), None, str(tmp_library.root)))
    ready = h.until_final(2)
    assert isinstance(ready[-1], PreviewReady)
    assert any(isinstance(m, ProgressReport) and m.progress.phase == "extract" for m in ready)
    selected = frozenset(v.stop_id for v in ready[-1].summary.voices if v.selected)
    assert selected
    h.send(RunImport(3, ImportChoices(selected), str(tmp_library.root), frozenset()))
    assert isinstance(h.until_final(3)[-1], ImportDone)


def test_opening_another_source_closes_the_archive_source(harness, mini_set, tmp_path):
    from voicelib.archives.extract import temp_base
    h = harness()
    _open_archives(h, _zips(mini_set, tmp_path))
    assert list(temp_base().glob("*.owner"))
    h.send(OpenSource(2, ImportSourceSpec("installed", str(mini_set.root))))
    assert isinstance(h.until_final(2)[-1], SourceOpened)
    assert not list(temp_base().glob("*.owner")) and not [p for p in temp_base().iterdir()]


def test_eof_closes_the_archive_source(harness, mini_set, tmp_path):
    from voicelib.archives.extract import temp_base
    h = harness()
    _open_archives(h, _zips(mini_set, tmp_path))
    assert list(temp_base().glob("*.owner"))
    h.app_out.close()  # the app is gone
    h.thread.join(5)
    assert not h.thread.is_alive()
    assert not [p for p in temp_base().iterdir()]


def test_broken_zip_is_a_source_failure(harness, tmp_path):
    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"not a zip")
    h = harness()
    final = _open_archives(h, (str(bad),))[-1]
    assert isinstance(final, Failed) and final.kind == "source"


def test_missing_archive_file_is_a_source_failure(harness, tmp_path):
    final = _open_archives(harness(), (str(tmp_path / "gone.zip"),))[-1]
    assert isinstance(final, Failed) and final.kind == "source"


def test_recompute_without_multiple_releases(harness, mini_set, tmp_library):
    h = harness()
    _, got = open_and_preview(h, mini_set, tmp_library)
    summary = got[-1].summary
    selected = frozenset(v.stop_id for v in summary.voices if v.selected)
    h.send(Recompute(3, selected, multiple_releases=False))
    totals = h.until_final(3)[-1]
    assert totals.ram_16 < summary.ram_16 and totals.disk_bytes < summary.disk_bytes
    principal = next(v for v in summary.voices if v.name.startswith("Principal"))
    assert 0 < principal.single_bytes_16 < principal.bytes_16
