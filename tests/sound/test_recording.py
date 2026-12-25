"""Recording the engine's output: streamed to a 24-bit WAV file."""
import time
import wave

import numpy as np
import pytest

from sound.protocol import RecordStart, RecordStatus, RecordStop, Stats
from sound.recording import WavRecorder
from tests.sound.test_process import harness, recv_non_stats, wait_until  # noqa: F401


def frames_of(path):
    with wave.open(str(path)) as file:
        assert (file.getsampwidth(), file.getframerate()) == (3, 48000)
        raw = np.frombuffer(file.readframes(file.getnframes()), np.uint8)
        channels = file.getnchannels()
    triples = raw.reshape(-1, 3).astype(np.int32)
    values = triples[:, 0] | (triples[:, 1] << 8) | (triples[:, 2] << 16)
    values = np.where(values >= 1 << 23, values - (1 << 24), values)
    return (values / 8388607.0).reshape(-1, channels)


def test_writes_every_block_and_streams_to_disk(tmp_path):
    path = tmp_path / "a.wav"
    recorder = WavRecorder(path, 48000, report=pytest.fail)
    block = np.zeros((256, 2), np.float32)
    block[:, 0], block[:, 1] = 0.5, -1.5  # clipped
    for _ in range(200):
        recorder.push(block)
    block[:] = 0  # the recorder kept its own copy
    assert wait_until(lambda: path.stat().st_size > 200 * 256 * 6)  # before stop
    recorder.stop()
    data = frames_of(path)
    assert len(data) == 200 * 256
    assert data[0] == pytest.approx([0.5, -1.0], abs=1e-6)
    assert data[-1] == pytest.approx([0.5, -1.0], abs=1e-6)


def test_unwritable_path_raises(tmp_path):
    with pytest.raises(OSError):
        WavRecorder(tmp_path / "missing" / "a.wav", 48000, report=pytest.fail)


def test_no_blocks_still_gives_a_valid_file(tmp_path):
    path = tmp_path / "a.wav"
    WavRecorder(path, 48000, report=pytest.fail).stop()
    assert len(frames_of(path)) == 0


def test_a_write_error_stops_and_reports_once(tmp_path):
    errors = []
    recorder = WavRecorder(tmp_path / "a.wav", 48000, report=errors.append)

    def full(data):
        raise OSError(28, "No space left on device")

    recorder._write = full
    for _ in range(10):
        recorder.push(np.zeros((16, 2), np.float32))
    assert wait_until(lambda: errors)
    recorder.push(np.zeros((16, 2), np.float32))
    recorder.stop()
    assert len(errors) == 1 and "No space left" in errors[0]


def test_a_full_queue_drops_blocks_and_reports_once(tmp_path):
    errors = []
    recorder = WavRecorder(tmp_path / "a.wav", 48000, report=errors.append, max_blocks=4)
    slow = recorder._write

    def write(data):
        time.sleep(0.05)
        slow(data)

    recorder._write = write
    for _ in range(40):
        recorder.push(np.zeros((16, 2), np.float32))
    recorder.stop()
    assert len(errors) == 1 and "disk" in errors[0].lower()


# -- in the engine process ----------------------------------------------------


def next_status(h):
    while True:
        message = recv_non_stats(h.from_engine)
        if isinstance(message, RecordStatus):
            return message


def test_recorded_frames_equal_rendered_frames(harness, tmp_path):
    h = harness()
    h.ready()
    path = tmp_path / "take.wav"
    h.send(RecordStart(str(path)))
    assert next_status(h) == RecordStatus(True, None)
    for _ in range(5):
        h.pull()
    h.send(RecordStop())
    assert next_status(h) == RecordStatus(False, None)
    assert len(frames_of(path)) == 5 * 256
    h.stop()


def test_unwritable_path_is_reported(harness, tmp_path):
    h = harness()
    h.ready()
    h.send(RecordStart(str(tmp_path / "missing" / "take.wav")))
    status = next_status(h)
    assert status.active is False and status.error
    assert h.pull() is not None  # the sound goes on
    h.stop()


def test_engine_stop_closes_a_valid_file(harness, tmp_path):
    h = harness()
    h.ready()
    path = tmp_path / "take.wav"
    h.send(RecordStart(str(path)))
    next_status(h)
    h.pull()
    h.stop()
    assert len(frames_of(path)) == 256
