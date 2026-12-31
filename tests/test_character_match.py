"""Matching a stop to a sample set: the reference fits, run in turn and combined."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from organizer.services.character_match import CharacterMatch, Reference, combine  # noqa: E402
from organizer.services.fit_session import FitSession  # noqa: E402
from sound.fit.protocol import FitFailed, FitProgress, FitRequest, FitResult  # noqa: E402
from tests.fit_fakes import FakeFitProcess  # noqa: E402


def result(db, volume=0.0, noise=0.5, attack=1.0):
    return FitResult(tuple((db,) * 32 for _ in range(6)), volume, noise, attack, (60,), (), 0, ())


def reference(label, offset=0.0, voice_type="principal"):
    return Reference(label, FitRequest("root", f"i/{label}.voice", voice_type, "8", 0), offset)


def test_two_corrections_are_averaged():
    correction, measured = combine([result(6.0, -4.0, 0.2, 2.0), result(0.0, -2.0, 0.4, 1.0)], 100)
    assert correction == tuple((3.0,) * 32 for _ in range(6))
    assert measured == pytest.approx({"volume_db": -3.0, "noise": 0.3, "attack": 1.5})


def test_strength_moves_from_the_defaults():
    correction, measured = combine([result(6.0, -4.0, 0.2, 2.0)], 50)
    assert correction[0][0] == 3.0
    assert measured == pytest.approx({"volume_db": -2.0, "noise": 0.35, "attack": 1.5})
    correction, measured = combine([result(6.0, -4.0, 0.2, 2.0)], 0)
    assert correction == tuple((0.0,) * 32 for _ in range(6))
    assert measured == pytest.approx({"volume_db": 0.0, "noise": 0.5, "attack": 1.0})


def test_the_volume_stays_in_the_slider_range():
    assert combine([result(0.0, 40.0)], 100)[1]["volume_db"] == 6.0


@pytest.fixture
def env():
    QApplication.instance() or QApplication([])
    processes = []

    def factory(request):
        processes.append(FakeFitProcess(request))
        return processes[-1]

    session = FitSession(factory)
    match = CharacterMatch(session=session)
    seen = []
    match.progress.connect(lambda d, t: seen.append(("progress", d, t)))
    match.done.connect(lambda c, m: seen.append(("done", c, m)))
    match.failed.connect(lambda m: seen.append(("failed", m)))
    yield match, processes, seen
    match.cancel()


def reply(match, processes, *messages):
    processes[-1].messages += messages
    match.session.poll()


def test_the_references_are_fitted_one_after_another(env):
    match, processes, seen = env
    match.start([reference("a"), reference("b", voice_type="flute")], 100)
    assert match.busy and len(processes) == 1
    reply(match, processes, FitProgress(1, 2), result(6.0, -4.0))
    assert len(processes) == 2 and processes[1].request.voice_type == "flute"
    assert seen == [("progress", 500, 2000), ("progress", 1000, 2000)]
    reply(match, processes, result(0.0, -2.0))
    kind, correction, measured = seen[-1]
    assert kind == "done" and correction[0][0] == 3.0 and measured["volume_db"] == -3.0
    assert not match.busy


def test_the_references_hand_volume_is_added(env):
    match, processes, seen = env
    match.start([reference("a", offset=-6.0)], 100)
    reply(match, processes, result(0.0, -4.0))
    assert seen[-1][2]["volume_db"] == -10.0


def test_one_failure_stops_the_chain_and_applies_nothing(env):
    match, processes, seen = env
    match.start([reference("a"), reference("b"), reference("c")], 100)
    reply(match, processes, result(1.0))
    reply(match, processes, FitFailed("No tone."))
    assert seen[-1] == ("failed", "b: No tone.")
    assert len(processes) == 2 and not match.busy
    assert not [s for s in seen if s[0] == "done"]


def test_cancel_terminates_the_running_fit(env):
    match, processes, seen = env
    match.start([reference("a"), reference("b")], 100)
    match.cancel()
    assert processes[0].terminated and not match.busy and seen == []
    match.start([reference("c")], 100)  # nothing of the cancelled run is left
    reply(match, processes, result(2.0))
    assert seen[-1][1][0][0] == 2.0


@pytest.mark.parametrize("strength", [100, 50])
def test_a_reference_of_another_footage_is_moved_to_the_stops_pitch(env, strength):
    from fractions import Fraction
    from sound.synth import balance
    match, processes, seen = env
    match.start([reference("a")], strength, target=("principal", "2"))
    reply(match, processes, result(0.0))
    want = balance.rebase(result(0.0).correction, Fraction(8), Fraction(2))[3][0] * strength / 100
    assert want > 0 and seen[-1][1][3][0] == pytest.approx(want, abs=0.01)


def test_a_mixture_is_not_moved(env):
    match, processes, seen = env
    match.start([reference("a")], 100, target=("mixture", "2"))
    reply(match, processes, result(1.0))
    assert seen[-1][1][3][0] == 1.0
