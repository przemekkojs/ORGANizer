import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from organizer.services import import_session
from organizer.services.import_session import ImportSession
from tests.fakes import qt_app, wait_until
from voicelib.importer import ImportChoices
from voicelib.progress import Progress
from voicelib.worker_protocol import (
    BuildPreview, Cancel, Cancelled, ImportDone, ImportSourceSpec, OpenSource,
    PreviewReady, ProgressReport, RunImport, Shutdown, SourceOpened)

ROOT = Path(__file__).resolve().parents[1]


class FakeWorkerHandle:
    def __init__(self):
        self.sent = []
        self.replies = []
        self.alive = True
        self.terminated = False
        self.closed = False

    def send(self, msg):
        self.sent.append(msg)

    def poll(self):
        return bool(self.replies)

    def recv(self):
        return self.replies.pop(0)

    def is_alive(self):
        return self.alive and not self.terminated

    def terminate(self):
        self.terminated = True

    def join(self, timeout=None):
        pass

    def close(self):
        self.closed = True


@pytest.fixture
def app():
    return qt_app()


def make_session(app):
    handles = []

    def factory():
        handles.append(FakeWorkerHandle())
        return handles[-1]

    session = ImportSession(factory)
    return session, handles


def record(session):
    events = []
    session.source_opened.connect(lambda m: events.append(("opened", m)))
    session.progress.connect(lambda m: events.append(("progress", m)))
    session.preview_ready.connect(lambda m: events.append(("preview", m)))
    session.import_done.connect(lambda m: events.append(("done", m)))
    session.cancelled.connect(lambda rid: events.append(("cancelled", rid)))
    session.failed.connect(lambda kind, msg: events.append(("failed", kind, msg)))
    return events


def test_replies_reach_their_signals(app):
    session, handles = make_session(app)
    events = record(session)
    rid = session.open_source(ImportSourceSpec("installed", "x"))
    assert handles[0].sent == [OpenSource(rid, ImportSourceSpec("installed", "x"))]
    handles[0].replies += [ProgressReport(rid, Progress("headers", 1, 2)),
                           SourceOpened(rid, ())]
    assert wait_until(lambda: len(events) == 2)
    assert [e[0] for e in events] == ["progress", "opened"]
    assert not session.busy
    session.shutdown()


def test_stale_preview_reply_is_dropped(app, tmp_path):
    session, handles = make_session(app)
    events = record(session)
    first = session.build_preview("d", None, tmp_path)
    second = session.build_preview("d", "rear", tmp_path)
    assert Cancel(first) in handles[0].sent
    handles[0].replies += [PreviewReady(first, "old"), PreviewReady(second, "new")]
    assert wait_until(lambda: any(e[0] == "preview" for e in events))
    assert [e[1].summary for e in events if e[0] == "preview"] == ["new"]
    assert not session.busy
    session.shutdown()


def test_unresponsive_worker_is_killed_and_library_repaired(app, tmp_path, monkeypatch):
    monkeypatch.setattr(import_session, "CANCEL_GRACE_S", 0.1)
    session, handles = make_session(app)
    events = record(session)
    (tmp_path / ".tmp-old").mkdir()
    rid = session.run_import(ImportChoices(frozenset({1})), tmp_path, frozenset())
    (tmp_path / ".tmp-abc").mkdir()
    session.cancel()
    session.cancel()
    assert handles[0].sent.count(Cancel(rid)) == 1
    assert wait_until(lambda: events, timeout=3)
    assert events == [("cancelled", rid)]
    assert handles[0].terminated and handles[0].closed
    assert not (tmp_path / ".tmp-abc").exists() and (tmp_path / ".tmp-old").exists()
    session.open_source(ImportSourceSpec("installed", "x"))
    assert len(handles) == 2
    session.shutdown()


def test_kill_during_replace_restores_the_old_folder(app, tmp_path, monkeypatch):
    monkeypatch.setattr(import_session, "CANCEL_GRACE_S", 0.05)
    session, handles = make_session(app)
    events = record(session)
    session.run_import(ImportChoices(frozenset({1}), mode="replace",
                                     replace_folder="caen-front"), tmp_path, frozenset())
    (tmp_path / ".trash-q~caen-front").mkdir()
    session.cancel()
    assert wait_until(lambda: events, timeout=3)
    assert (tmp_path / "caen-front").is_dir()
    session.shutdown()


def test_cancelled_reply_within_grace_does_not_kill(app, tmp_path, monkeypatch):
    monkeypatch.setattr(import_session, "CANCEL_GRACE_S", 0.3)
    session, handles = make_session(app)
    events = record(session)
    rid = session.run_import(ImportChoices(frozenset({1})), tmp_path, frozenset())
    session.cancel()
    handles[0].replies.append(Cancelled(rid))
    assert wait_until(lambda: events)
    wait_until(lambda: False, timeout=0.5)
    assert events == [("cancelled", rid)] and not handles[0].terminated
    session.shutdown()


def test_dead_worker_is_reported_once(app):
    session, handles = make_session(app)
    events = record(session)
    session.open_source(ImportSourceSpec("installed", "x"))
    session.build_preview("d", None, Path("."))
    handles[0].alive = False
    assert wait_until(lambda: events, timeout=3)
    wait_until(lambda: False, timeout=0.3)
    assert len(events) == 1 and events[0][:2] == ("failed", "crash")
    session.open_source(ImportSourceSpec("installed", "x"))
    assert len(handles) == 2  # a new session works
    session.shutdown()


def test_shutdown_is_idempotent(app):
    session, handles = make_session(app)
    session.open_source(ImportSourceSpec("installed", "x"))
    session.shutdown()
    session.shutdown()
    assert Shutdown() in handles[0].sent and handles[0].terminated and handles[0].closed
    ImportSession(lambda: FakeWorkerHandle()).shutdown()


@pytest.mark.slow
def test_app_process_stays_numpy_free_during_a_real_import(tmp_path):
    from tests.voicelib.builders import make_mini_set

    made = make_mini_set(tmp_path / "mini", with_smpl_pitch=False)
    library = tmp_path / "library"
    script = textwrap.dedent(f"""
        import sys
        from pathlib import Path
        from PySide6.QtCore import QCoreApplication, QTimer
        from organizer.services.import_session import ImportSession
        from voicelib.importer import ImportChoices
        from voicelib.worker_protocol import ImportSourceSpec

        app = QCoreApplication([])
        session = ImportSession()
        result = {{}}
        library = Path({str(library)!r})

        def fail(kind, message):
            result["error"] = (kind, message)
            app.quit()

        def opened(msg):
            session.build_preview({str(made.definition)!r}, None, library)

        def previewed(msg):
            selected = frozenset(v.stop_id for v in msg.summary.voices if v.selected)
            session.run_import(ImportChoices(selected), library, frozenset())

        def done(msg):
            result["report"] = msg.report
            app.quit()

        session.source_opened.connect(opened)
        session.preview_ready.connect(previewed)
        session.import_done.connect(done)
        session.failed.connect(fail)
        session.open_source(ImportSourceSpec("installed", {str(made.root)!r}))
        QTimer.singleShot(90000, app.quit)
        app.exec()
        session.shutdown()
        assert "error" not in result, result
        assert result["report"].measured_layers > 0, result
        assert "numpy" not in sys.modules
        print("ok")
    """)
    run = subprocess.run([sys.executable, "-E", "-c", script], cwd=ROOT,
                         capture_output=True, text=True, timeout=180,
                         env={**__import__("os").environ, "QT_QPA_PLATFORM": "offscreen"})
    assert run.stdout.strip().endswith("ok"), run.stdout + run.stderr


def test_reply_that_arrived_before_the_grace_ended_wins(app, tmp_path, monkeypatch):
    monkeypatch.setattr(import_session, "CANCEL_GRACE_S", 0.05)
    session, handles = make_session(app)
    events = record(session)
    rid = session.run_import(ImportChoices(frozenset({1})), tmp_path, frozenset())
    session.cancel()
    handles[0].replies.append(ImportDone(rid, "R"))
    session._grace_expired()  # the timer fires before the next poll
    assert [e[0] for e in events] == ["done"] and not handles[0].terminated
    session.shutdown()


def test_shutdown_repairs_a_running_import(app, tmp_path):
    session, handles = make_session(app)
    session.run_import(ImportChoices(frozenset({1})), tmp_path, frozenset())
    (tmp_path / ".tmp-left").mkdir()
    session.shutdown()
    assert not (tmp_path / ".tmp-left").exists()
