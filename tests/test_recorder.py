"""MIDI recorder: .mid files, playback timing and no hanging notes."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

from midi.recorder import Player, Recorder, load  # noqa: E402


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def record(clock, *messages):
    recorder = Recorder(clock)
    recorder.start()
    for delay, message in messages:
        clock.now += delay
        recorder.feed(message)
    return recorder


def test_save_and_load_keep_order_and_times(tmp_path):
    clock = Clock()
    recorder = record(
        clock, (0.0, [0x9D, 3, 127]), (0.5, [0x90, 60, 100]), (0.0014, [0xB0, 7, 9]),
        (2.25, [0x80, 60, 0]), (600.0, [0xC0, 5]))
    path = tmp_path / "a.mid"
    recorder.save(path)
    events = load(path)
    assert [m for _, m in events] == [
        [0x9D, 3, 127], [0x90, 60, 100], [0xB0, 7, 9], [0x80, 60, 0], [0xC0, 5]]
    times = [t for t, _ in events]
    assert times == pytest.approx([0.0, 0.5, 0.5014, 2.7514, 602.7514], abs=0.001)
    assert path.read_bytes()[:4] == b"MThd"


def test_hanging_keyboard_notes_are_closed_but_registers_stay(tmp_path):
    clock = Clock()
    recorder = record(clock, (0.0, [0x9D, 1, 127]), (1.0, [0x91, 62, 80]))
    clock.now += 1.0
    path = tmp_path / "a.mid"
    recorder.save(path)
    events = load(path)
    assert events[-1][1] == [0x81, 62, 0]
    assert events[-1][0] == pytest.approx(2.0, abs=0.001)
    assert len(events) == 3


@pytest.mark.parametrize("data", [b"", b"RIFFxxxx", b"MThd\0\0\0\6\0\0\0\1\x03\xe8MTrk\0\0\0\x09\0\x90"])
def test_a_broken_file_is_refused(tmp_path, data):
    path = tmp_path / "a.mid"
    path.write_bytes(data)
    with pytest.raises(ValueError):
        load(path)


def test_player_sends_on_time():
    clock, sent = Clock(), []
    player = Player(sent.append, clock)
    player.start([(0.0, [0x90, 60, 1]), (1.0, [0x80, 60, 0]), (3.0, [0x90, 62, 1])])
    assert player.tick() == pytest.approx(1.0) and sent == [[0x90, 60, 1]]
    clock.now += 0.999
    player.tick()
    assert len(sent) == 1
    clock.now += 0.002
    player.tick()
    assert sent[-1] == [0x80, 60, 0]
    clock.now += 5
    assert player.tick() is None and sent[-1] == [0x90, 62, 1]


def test_stopping_playback_releases_keyboard_notes():
    clock, sent = Clock(), []
    player = Player(sent.append, clock)
    player.start([(0.0, [0x9D, 4, 1]), (0.0, [0x90, 60, 1]), (9.0, [0x80, 60, 0])])
    player.tick()
    player.stop()
    assert sent[2:] == [[0x80, 60, 0]]
    assert player.tick() is None


# -- in the application ------------------------------------------------------


def make(tmp_path):
    from tests.test_console_tab import make_window

    def populate(organ):
        great = organ.add_keyboard("Great", "Manual", "great")
        organ.add_voice(great.object_id, "Principal 8")

    return make_window(tmp_path, populate)


def test_record_and_play_keys_and_registers(tmp_path):
    from tests.test_console_tab import close

    window, organ, midi = make(tmp_path)
    try:
        organ._request_change = lambda *args: False  # no host to mirror
        clock = Clock()
        session = window.midi_recording
        session.clock = clock
        voice = next(iter(organ.state.voices.values()))
        organ.set_voice_enabled(voice.voice_id, True)
        session.start_recording()
        clock.now += 0.1
        midi.driver._send_keyboard_message([0x90, 60, 90])
        clock.now += 0.1
        organ.set_voice_enabled(voice.voice_id, False)
        session.capture_registers()
        path = tmp_path / "take.mid"
        session.stop_recording(path)

        register = [0x90 | (voice.midi_channel - 1), voice.midi_note, 127]
        messages = [m for _, m in load(path)]
        assert register in messages and [0x90, 60, 90] in messages
        assert [0x80 | (voice.midi_channel - 1), voice.midi_note, 0] in messages
        assert messages[-1] == [0x80, 60, 0]

        heard = []
        midi.driver.add_virtual_note_listener(lambda c, n, on: heard.append((c, n, on)))
        session.play_message(register)
        assert voice.enabled is True
        session.play_message([0x90, 60, 90])
        assert heard == [(1, 60, True)]
    finally:
        close(window, midi)


def test_console_buttons(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QPushButton

    from tests.test_console_tab import close

    window, organ, midi = make(tmp_path)
    try:
        window.tab_widget.setCurrentWidget(window.console_page)
        window._console_build()
        find = lambda name: window._console_scroll.findChild(QPushButton, name)
        path = tmp_path / "take"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(path), ""))
        monkeypatch.setattr(QFileDialog, "getOpenFileName",
                            lambda *a, **k: (str(path) + ".mid", ""))
        clock = Clock()
        window.midi_recording.clock = clock
        find("console-record-midi").click()
        assert window.midi_recording.recording
        midi.driver._send_keyboard_message([0x90, 60, 90])
        clock.now += 60  # the take is a minute long: playback stays busy
        find("console-record-midi").click()
        assert not window.midi_recording.recording
        assert (tmp_path / "take.mid").is_file()
        find("console-play-midi").click()
        assert window.midi_recording.playing and find("console-play-midi").isChecked()
        window._panic_keyboards()
        assert not window.midi_recording.playing
        assert not find("console-play-midi").isChecked()
    finally:
        close(window, midi)


# -- audio -------------------------------------------------------------------


def test_sound_service_records_through_the_engine(tmp_path):
    from sound.protocol import RecordStart, RecordStatus, RecordStop, Ready
    from tests.test_sound_service import Setup, wait_for

    setup = Setup(tmp_path)
    service = setup.service
    changes = []
    service.recording_changed.connect(changes.append)
    try:
        assert service.record_start("a.wav") is False  # no engine running
        assert setup.errors
        service.start()
        process = setup.processes[0]
        process.started()
        service.poll()
        assert service.record_start("a.wav") is True
        assert wait_for(lambda: process.messages(RecordStart))
        process.outbox.append(RecordStatus(True))
        service.poll()
        assert service.recording and changes == [True]
        process.outbox.append(RecordStatus(True, "lost blocks"))
        service.poll()
        assert service.recording and setup.errors[-1] == "lost blocks"
        service.record_stop()
        assert wait_for(lambda: process.messages(RecordStop))
        process.outbox.append(RecordStatus(False))
        service.poll()
        assert not service.recording and changes == [True, False]
        process.outbox.append(RecordStatus(True))
        service.poll()
        service.stop()
        assert not service.recording and changes[-1] is False
    finally:
        service.shutdown()


def test_audio_button(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QPushButton

    from tests.test_console_tab import close

    window, organ, midi = make(tmp_path)
    try:
        window.tab_widget.setCurrentWidget(window.console_page)
        window._console_build()
        button = window._console_scroll.findChild(QPushButton, "console-record-audio")
        calls = []
        service = window.sound_service
        monkeypatch.setattr(QFileDialog, "getSaveFileName",
                            lambda *a, **k: (str(tmp_path / "take"), ""))
        monkeypatch.setattr(service, "record_start",
                            lambda path: calls.append(path) or True)
        monkeypatch.setattr(service, "record_stop", lambda: calls.append("stop"))
        button.click()
        assert calls == [str(tmp_path / "take.wav")]
        assert button.isChecked() is False  # until the engine confirms
        service._record_status(__import__("sound.protocol").protocol.RecordStatus(True))
        assert button.isChecked()
        button.click()
        assert calls[-1] == "stop"
    finally:
        close(window, midi)


def test_played_registers_show_on_the_window_without_a_host(tmp_path):
    from tests.test_console_tab import close

    window, organ, midi = make(tmp_path)
    try:
        organ._request_change = lambda *args: False
        window.tab_widget.setCurrentWidget(window.console_page)
        window._console_build()
        voice = next(iter(organ.state.voices.values()))
        window.midi_recording.play_message(
            [0x90 | (voice.midi_channel - 1), voice.midi_note, 127])
        assert window._console_voice_toggles[voice.voice_id][0].isChecked()
    finally:
        close(window, midi)


def test_a_failed_save_asks_again_and_keeps_the_take(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QPushButton

    from midi.recorder import load
    from tests.test_console_tab import close

    window, organ, midi = make(tmp_path)
    try:
        window.tab_widget.setCurrentWidget(window.console_page)
        window._console_build()
        button = window._console_scroll.findChild(QPushButton, "console-record-midi")
        button.click()
        midi.driver._send_keyboard_message([0x90, 60, 90])
        paths = [str(tmp_path / "missing" / "take.mid"), str(tmp_path / "take.mid")]
        monkeypatch.setattr(QFileDialog, "getSaveFileName",
                            lambda *a, **k: (paths.pop(0), ""))
        errors = []
        monkeypatch.setattr(window, "_show_error", errors.append)
        button.click()
        assert errors and not paths
        assert any(message[:2] == [0x90, 60]
                   for _, message in load(tmp_path / "take.mid"))
        assert not window.midi_recording.recording and not button.isChecked()
    finally:
        close(window, midi)
