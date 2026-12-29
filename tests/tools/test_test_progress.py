"""Reading a pytest -q log for the progress window."""
from tools.dev.test_progress import read_progress


def test_a_running_log():
    log = "..s....  [  2%]\n...F..E  [  4%]\n..F"
    assert read_progress(log) == (4, 3, None)


def test_a_finished_log_gives_its_summary():
    log = "....  [100%]\n=== short test summary info ===\nFAILED a::b - E\n1 failed, 3 passed in 9.81s (0:00:09)\n"
    assert read_progress(log) == (100, 0, "1 failed, 3 passed in 9.81s (0:00:09)")


def test_an_empty_log():
    assert read_progress("") == (0, 0, None)
