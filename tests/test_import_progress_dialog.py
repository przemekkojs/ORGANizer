import pytest

from PySide6.QtCore import QObject, Signal

from organizer.ui.dialogs.import_progress_dialog import ImportProgressDialog
from organizer.ui.dialogs.import_report_dialog import ImportReportDialog
from tests.fakes import qt_app
from voicelib.pitch import SourceTuning
from voicelib.preview import Problem
from voicelib.progress import Progress
from voicelib.worker_protocol import ImportedVoice, ProgressReport, ReportSummary

GIB = 2 ** 30


class FakeSession(QObject):
    progress = Signal(object)
    import_done = Signal(object)
    compass_done = Signal(object)
    preview_ready = Signal(object)
    cancelled = Signal(int)
    failed = Signal(str, str)

    def __init__(self):
        super().__init__()
        self.cancels = 0

    def cancel(self):
        self.cancels += 1


@pytest.fixture(autouse=True)
def _app():
    qt_app()


def report(skipped=()):
    voices = (ImportedVoice(1, "v1", "o/a.voice", "Principal", "principal", "8", False),)
    return ReportSummary("caen-front", voices, 12, 3 * GIB, tuple(skipped), 5,
                         SourceTuning(440.0, (0.0,) * 12, "measured", None, 3), None,
                         ("Compass extended.",))


def test_progress_texts_per_phase():
    session = FakeSession()
    dialog = ImportProgressDialog(session)
    texts = {"headers": "Reading sample headers", "copy": "Copying samples",
             "pitch": "Measuring pitch", "write": "Writing voice files",
             "extend": "Extending compasses", "list": "Reading archives",
             "extract": "Unpacking archives"}
    for phase, text in texts.items():
        session.progress.emit(ProgressReport(1, Progress(phase, 2, 4)))
        assert dialog.phase_label.text() == text
    session.progress.emit(ProgressReport(1, Progress("copy", 3, 10, GIB, 4 * GIB)))
    assert dialog.detail_label.text() == "3 / 10 files, 1.0 / 4.0 GB"
    assert dialog.progress_bar.maximum() == 1000 and dialog.progress_bar.value() == 250
    dialog.deleteLater()


def test_stop_cancels_once_and_waits():
    session = FakeSession()
    dialog = ImportProgressDialog(session)
    dialog.import_cancel_button.click()
    dialog.import_cancel_button.click()
    dialog.reject()
    assert session.cancels == 1
    assert dialog.phase_label.text() == "Stopping..."
    assert not dialog.import_cancel_button.isEnabled()
    dialog.deleteLater()


def test_outcomes_close_the_dialog():
    for emit, expected in (
            (lambda s: s.import_done.emit(type("M", (), {"report": "R"})()), ("done", "R")),
            (lambda s: s.compass_done.emit("J"), ("done", "J")),
            (lambda s: s.cancelled.emit(1), ("cancelled", None)),
            (lambda s: s.failed.emit("space", "no room"), ("failed", ("space", "no room")))):
        session = FakeSession()
        dialog = ImportProgressDialog(session)
        dialog.show()
        emit(session)
        assert dialog.outcome == expected
        assert not dialog.isVisible()
        dialog.deleteLater()


def test_report_lists_skipped_files_and_notes():
    problems = [Problem("warning", "missing", "Montre/036.wav is missing"),
                Problem("error", "bad", "Flute/040.wav is unreadable")]
    dialog = ImportReportDialog(report(problems), notes=("2 voices are in the library only.",))
    assert dialog.summary_label.text() == "1 voices imported into caen-front: 12 files, 3.0 GB."
    assert [dialog.skipped_list.item(i).text() for i in range(2)] == [
        "Montre/036.wav is missing", "Flute/040.wav is unreadable"]
    assert [l.text() for l in dialog.note_labels] == [
        "Compass extended.", "2 voices are in the library only."]
    assert "A = 440.00 Hz" in dialog.tuning_label.text()
    dialog.deleteLater()


def test_extend_phase_names_the_voice_and_counts_them():
    session = FakeSession()
    dialog = ImportProgressDialog(session)
    session.progress.emit(ProgressReport(
        1, Progress("extend", 3, 12, item=2, items=10, name="Montre 8")))
    assert dialog.phase_label.text() == "Extending Compass (2/10) [Montre 8]"
    assert dialog.detail_label.text() == "3 / 12 pipes"
    dialog.deleteLater()
