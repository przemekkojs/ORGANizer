"""The frozen-safe entry point and its self-test (used to check the package)."""
import ast
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _self_test(tmp_path, sample_root):
    report = tmp_path / "report.json"
    result = subprocess.run(
        [sys.executable, str(ROOT / "main.py"), "--self-test", str(report),
         str(sample_root), str(tmp_path / "library")],
        cwd=tmp_path, capture_output=True, text=True, timeout=240)
    assert report.is_file(), result.stderr
    return result.returncode, json.loads(report.read_text(encoding="utf-8"))


def _require_engine_and_output(monkeypatch):
    from sound.devices import DISABLE_ENV, list_output_devices
    from sound.native import NATIVE_SITE

    monkeypatch.delenv(DISABLE_ENV, raising=False)
    if not NATIVE_SITE.is_dir():
        pytest.skip("organ_engine is not built")
    if not list_output_devices():
        pytest.skip("no audio output device")


def test_main_calls_freeze_support_before_the_app_is_imported():
    tree = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
    top = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    assert not [n for n in top if "organizer" in ast.dump(n)]
    guard = next(n for n in tree.body if isinstance(n, ast.If))
    lines = [ast.dump(n) for n in guard.body]
    frozen = next(i for i, line in enumerate(lines) if "freeze_support" in line)
    app = next(i for i, line in enumerate(lines) if "organizer" in line)
    assert frozen < app


@pytest.mark.slow
def test_self_test_passes_from_source(tmp_path, monkeypatch):
    _require_engine_and_output(monkeypatch)
    from tests.voicelib.builders import make_mini_set

    make_mini_set(tmp_path / "set")
    code, report = _self_test(tmp_path, tmp_path / "set")
    assert report["sound"]["ok"], report["sound"]["detail"]
    assert report["import"]["ok"], report["import"]["detail"]
    assert code == 0 and report["frozen"] is False


@pytest.mark.slow
def test_self_test_reports_a_bad_sample_root(tmp_path):
    code, report = _self_test(tmp_path, tmp_path / "nothing-here")
    assert code == 1
    assert report["import"]["ok"] is False and report["import"]["detail"]


def test_a_long_import_that_keeps_reporting_is_not_a_timeout(monkeypatch):
    from organizer import selftest

    monkeypatch.setattr(selftest, "TIMEOUT_S", 0.3)

    class BusyWorker:
        """Sends five progress messages, 0.1 s apart, then the reply."""

        def __init__(self):
            self.messages = ["progress"] * 5 + ["done"]

        def poll(self):
            time.sleep(0.1)
            return True

        def recv(self):
            return self.messages.pop(0)

        def send(self, message):
            pass

    assert selftest._reply(BusyWorker(), "request", lambda m: m == "done") == "done"


def _fake_engine(monkeypatch, *messages):
    from organizer.services import sound_service

    class Engine:
        def __init__(self, _settings):
            self.messages = list(messages)

        def poll(self):
            return bool(self.messages)

        def recv(self):
            return self.messages.pop(0)

        def is_alive(self):
            return bool(self.messages)

        def send(self, message):
            pass

        def join(self, timeout):
            pass

        def close(self):
            pass

    monkeypatch.setattr(sound_service, "_SpawnedProcess", Engine)


def _no_device(monkeypatch):
    from sound import protocol

    _fake_engine(monkeypatch, protocol.Ready(),
                 protocol.StreamStatus(open=False, error="no device", driver="shared"))


def test_closed_stream_fails_by_default(monkeypatch):
    from organizer import selftest

    monkeypatch.delenv("ORGANIZER_SELF_TEST_NO_AUDIO", raising=False)
    _no_device(monkeypatch)
    with pytest.raises(RuntimeError, match="no device"):
        selftest._check_sound()


def test_ci_switch_accepts_a_closed_stream(monkeypatch):
    from organizer import selftest

    monkeypatch.setenv(selftest.NO_AUDIO_ENV, "1")
    _no_device(monkeypatch)
    assert "no audio stream (no device)" in selftest._check_sound()


def test_ci_switch_still_fails_on_a_dead_engine(monkeypatch):
    from organizer import selftest
    from sound import protocol

    monkeypatch.setenv("ORGANIZER_SELF_TEST_NO_AUDIO", "1")
    _fake_engine(monkeypatch, protocol.Failed(error="broken"))
    with pytest.raises(RuntimeError, match="broken"):
        selftest._check_sound()


def test_ci_switch_waits_for_the_engine_after_a_closed_stream(monkeypatch):
    from organizer import selftest
    from sound import protocol

    monkeypatch.setenv(selftest.NO_AUDIO_ENV, "1")
    _fake_engine(monkeypatch,
                 protocol.StreamStatus(open=False, error="no device", driver="shared"),
                 protocol.Failed(error="broken"))
    with pytest.raises(RuntimeError, match="broken"):
        selftest._check_sound()


def test_the_app_check_builds_the_window_away_from_the_users_home(monkeypatch):
    import os

    from organizer import selftest
    from organizer.ui.main_window import MainWindow

    homes, build = [], MainWindow.__init__

    def recording(self, *args, **kwargs):
        homes.append(Path.home())
        build(self, *args, **kwargs)

    monkeypatch.setattr(MainWindow, "__init__", recording)
    before = (Path.home(), dict(os.environ))
    assert "main window" in selftest._check_app()
    assert homes and homes[0] != before[0]
    assert (Path.home(), dict(os.environ)) == before


def test_the_app_check_fails_without_the_midi_library(monkeypatch):
    from organizer import selftest

    monkeypatch.setitem(sys.modules, "rtmidi", None)
    with pytest.raises(ImportError):
        selftest._check_app()
