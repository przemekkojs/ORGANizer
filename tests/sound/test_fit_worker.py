import pytest

import sound.fit.fitter
import sound.fit.worker
from sound.fit.protocol import FitFailed, FitProgress, FitRequest, FitResult

REQUEST = FitRequest("root", "imp/v.voice", "flute", "8", 0)
RESULT = FitResult(tuple((0.0,) * 32 for _ in range(6)), 0.0, 0.5, 1.0, (36,), (), 0, ())


class Outbox:
    def __init__(self):
        self.sent, self.closed = [], False

    def send(self, message):
        self.sent.append(message)

    def close(self):
        self.closed = True


def _run(monkeypatch, fit):
    monkeypatch.setattr(sound.fit.fitter, "fit", fit)
    outbox = Outbox()
    sound.fit.worker.run(outbox, REQUEST)
    assert outbox.closed
    return outbox.sent


def test_sends_progress_then_the_result(monkeypatch):
    def fit(request, progress):
        assert request == REQUEST
        progress(1, 2)
        return RESULT

    assert _run(monkeypatch, fit) == [FitProgress(1, 2), RESULT]


@pytest.mark.parametrize("error, text", [
    (ValueError("No tone."), "No tone."),
    (RuntimeError("boom"), "Fit failed: boom"),
])
def test_errors_become_a_failed_message(monkeypatch, error, text):
    def fit(request, progress):
        raise error

    assert _run(monkeypatch, fit) == [FitFailed(text)]
